using System;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Threading;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Scatter;

namespace AnimaNative.Embody;

/// <summary>
/// Plan E4 (spec 5f/8): the embodied avatar's position channel. It reports on events — the decisions of
/// <see cref="ReportRule"/> fed by <see cref="Sample"/> once per frame, and the explicit reports of
/// <see cref="ReportNowAsync"/> (<c>action</c> before a reservation, <c>stop</c> at an order's end, <c>room</c>) — never
/// on a fixed clock. Send rule: at most one flight; a waiting report is replaced by a newer one (newest point, the
/// reason of higher rank <c>location &gt; room &gt; action &gt; stop &gt; tick</c>) and stays due until it is sent, except a
/// waiting <c>location</c> report, which keeps its boundary point (plan decision 8) — what becomes due after it waits
/// for the next send. Two sends are at least <see cref="EventSpacingMs"/> apart. <c>throttled</c>/<c>superseded</c>
/// answers, 401 and transport failures keep the report due (sent again by the next <see cref="Sample"/> once the
/// spacing has passed); <c>stale</c>/<c>server_owned</c> answers drop it. Every send, a retry included, checks
/// <see cref="CanReport"/>; when it is false the waiting reports are dropped. Ownership (driver, answer floor) is the
/// Task 50 one: a late answer below the floor never reclaims a newer server journey, a disposed channel applies nothing.
/// </summary>
public sealed class PositionChannel(Func<PositionReport, CancellationToken, Task<PositionAnswer>> write,
    Func<double> clock, string? session = null) : IDisposable
{
    /// <summary>The least time between two sends (the server's event throttle is 0.2 s, plan decision 2).</summary>
    public const int EventSpacingMs = 250;
    public const int TimeoutMs = 8000, RefusalQuietMs = 4000;
    public const double YawThreshold = ReportRule.YawThreshold;
    /// <summary>Figure yaw already uses atan2(x,z): +z = 0, +x = pi/2. Only wrap it for the wire.</summary>
    public static double ReportYaw(double figureYaw) => Math.Atan2(Math.Sin(figureYaw), Math.Cos(figureYaw));
    public static bool YawChanged(double before, double after) => Math.Abs(ReportYaw(after-before)) > YawThreshold;
    /// <summary>
    /// The walking direction is taken over at least this much movement (metres): the step direction the server's slope
    /// probe needs (closing review E4, Important 1), never the chord between two reports.
    /// </summary>
    public const double DirectionM = .25;
    private P2? _dirAnchor;
    private double? _walkDir;
    /// <summary>
    /// The figure's walking direction over its last <see cref="DirectionM"/> (radians, the yaw convention: unit vector
    /// (sin, cos) in world x/z); null before it walked that far and again after a correction. Sent as <c>dir</c>.
    /// </summary>
    public double? WalkDirection => _walkDir;
    private void TrackDirection(P2 point)
    {
        if (_dirAnchor is not { } a) { _dirAnchor = point; return; }
        double dx = point.X - a.X, dz = point.Z - a.Z;
        if (Math.Sqrt(dx*dx+dz*dz) < DirectionM) return;
        _walkDir = Math.Atan2(dx, dz); _dirAnchor = point;
    }
    private Func<double>? _facingYaw;
    private double? FacingYaw => _facingYaw is { } source ? ReportYaw(source()) : null;
    /// <summary>
    /// Control handoff: sample the rendered facing, never its target; the next sample seeds a quiet base (the server
    /// already knows that point and facing).
    /// </summary>
    public void SetFacingSource(Func<double> facingYaw) { _facingYaw = facingYaw; _rule = null; _unseededSentAt = null; }
    public string Session { get; } = session ?? Convert.ToHexString(RandomNumberGenerator.GetBytes(16)).ToLowerInvariant();
    public DriverState Driver { get; private set; } = new(DriverKind.PLAYER);
    public CancelledJourney Cancelled { get; private set; } = CancelledJourney.None;
    public long Seq { get; private set; }
    public long AnswerFloor { get; private set; }
    public bool InFlight { get; private set; }
    public Func<bool> CanReport { get; set; } = () => true;
    /// <summary>The point of the last report the server accepted (rounded as sent); null before any.</summary>
    public P2? LastAccepted { get; private set; }
    /// <summary>The clock when the answer to the last accepted report ARRIVED (plan decision 5b); -infinity before any.</summary>
    public double LastAcceptedAt { get; private set; } = double.NegativeInfinity;
    /// <summary>The report rule's memory; null until the first allowed sample (and again after control was lost).</summary>
    public ReportRuleState? Rule => _rule;
    /// <summary>Reports waiting to be sent, oldest first (at most one besides frozen <c>location</c> reports).</summary>
    public int Waiting => _queue.Count;
    public event Action<PositionAnswer>? Adopted;
    public event Action<P2, P2?>? Refused;
    public event Action<P2>? Corrected;
    public event Action<string>? Toast;
    public event Action<DriverState, DriverState>? DriverChanged;
    public Task WhenIdle => _idle?.Task ?? Task.CompletedTask;

    /// <summary>A due report: what and where; a reserved sequence number (a takeover's cancel) and who waits for its outcome.</summary>
    private sealed class Due(ReportReason reason, P2 point, double at)
    {
        public ReportReason Reason = reason;
        public P2 Point = point;
        public double At = at;
        public long? Seq;
        public readonly List<TaskCompletionSource> Waiters = new();
    }
    private readonly List<Due> _queue = new();
    private readonly CancellationTokenSource _lifetime = new();
    private TaskCompletionSource? _idle;
    private ReportRuleState? _rule;
    /// <summary>A send while the rule had no base (an explicit report right after a handoff): the seed starts its tick clock there.</summary>
    private double? _unseededSentAt;
    private double _lastSentAt = double.NegativeInfinity, _quietUntil;
    private string _quietReason = "";
    private bool _disposed, _lastFailed;

    private bool Allowed => !_disposed && Driver.Kind != DriverKind.SERVER && CanReport();

    /// <summary>The rank of a reason when two due reports merge: location &gt; room &gt; action &gt; stop &gt; tick.</summary>
    private static int Rank(ReportReason r) => r switch
    {
        ReportReason.Location => 4, ReportReason.Room => 3, ReportReason.Action => 2, ReportReason.Stop => 1, _ => 0,
    };
    private static P2 Wire(P2 p) => new(Math.Floor(p.X*100+.5)/100, Math.Floor(p.Z*100+.5)/100);

    public bool Suppressed(string? journey) => PosEcho.SuppressedJourney(Driver, Cancelled, journey);

    public void ApplyDriver(DriverPayload payload) => Apply(PosEcho.AvatarDriver(Driver, payload, Cancelled));
    private void Apply(DriverResult result)
    {
        var previous = Driver;
        Driver = result.State; Cancelled = result.Cancelled;
        if (previous.Kind != DriverKind.SERVER && Driver.Kind == DriverKind.SERVER)
        { AnswerFloor = Seq + 1; DropWaiting(); }
        if (previous != Driver) DriverChanged?.Invoke(previous, Driver);
    }

    /// <summary>
    /// One frame of the rendered avatar: feeds the report rule (seeded on the first allowed sample — the server already
    /// knows that point) and sends what is due once the spacing allows. While an ordered walk runs
    /// (<paramref name="orderWalk"/>, plan decision 6) only ticks are reported. Not allowed (server-driven, or
    /// <see cref="CanReport"/> false) drops the waiting reports and forgets the rule's base.
    /// </summary>
    public void Sample(P2 point, string location, bool orderWalk)
    {
        if (_disposed) return;
        if (!Allowed) { DropWaiting(); _rule = null; _unseededSentAt = null; _dirAnchor = null; _walkDir = null; return; }
        TrackDirection(point);
        double now = clock();
        double? yaw = FacingYaw;
        if (_rule is not { } s)
        {
            var seed = ReportRuleState.Seed(point, yaw, location, now);
            _rule = _unseededSentAt is { } sentAt ? seed with { LastSentMs = sentAt } : seed;
            _unseededSentAt = null;
        }
        else
        {
            var (next, due) = ReportRule.Next(s, new(point, yaw, location, now, orderWalk));
            _rule = next;
            if (due is { } reason && (!orderWalk || reason == ReportReason.Tick)) Enqueue(reason, point, now, null);
        }
        Flush(point, now);
    }

    /// <summary>
    /// Reports <paramref name="point"/> for <paramref name="reason"/> now, outside the rule (the spacing still applies).
    /// The task ends with the outcome of the send it went out with — an answer of any kind or a failure — or when the
    /// report is dropped; it never faults.
    /// </summary>
    public Task ReportNowAsync(ReportReason reason, P2 point)
    {
        if (!Allowed) return Task.CompletedTask;
        var done = new TaskCompletionSource();
        Enqueue(reason, point, clock(), done);
        Flush(null, clock());
        return done.Task;
    }

    /// <summary>Reserve before notifying takeover (an <c>action</c>); a previous flight must finish before the cancel is sent.</summary>
    public void Input(P2 point)
    {
        if (Driver.Kind != DriverKind.SERVER || _disposed || !CanReport()) return;
        long seq = ++Seq;
        Enqueue(ReportReason.Action, point, clock(), null, seq);
        Apply(PosEcho.AvatarDriver(Driver, new DriverInput(seq), Cancelled));
        Flush(null, clock());
    }

    /// <summary>Task 50: leaving control (or adopting a room) invalidates every older flight and the waiting reports.</summary>
    public void DiscardPendingAnswers() { AnswerFloor = Seq + 1; DropWaiting(); }

    /// <summary>A refusal's point (or a point the server set) becomes the rule's reported base.</summary>
    public void CorrectBaseline(P2 point)
    {
        if (_rule is { } s) _rule = s with { Reported = point };
        _dirAnchor = point; _walkDir = null;
    }

    private void Enqueue(ReportReason reason, P2 point, double at, TaskCompletionSource? waiter, long? seq = null)
    {
        Due entry;
        if (_queue.Count == 0 || _queue[^1].Reason == ReportReason.Location)
            _queue.Add(entry = new(reason, point, at));
        else
        {
            entry = _queue[^1];
            if (Rank(reason) > Rank(entry.Reason)) entry.Reason = reason;
            entry.Point = point; entry.At = at;
        }
        if (seq is not null) entry.Seq = seq;
        if (waiter is not null) entry.Waiters.Add(waiter);
    }

    private void DropWaiting()
    {
        foreach (var d in _queue) foreach (var w in d.Waiters) w.TrySetResult();
        _queue.Clear();
    }

    /// <summary>
    /// Sends the oldest due report when no flight runs and the spacing has passed. Sampled from a frame
    /// (<paramref name="current"/> set), a report other than <c>location</c> carries the newest point and time.
    /// </summary>
    private void Flush(P2? current, double now, bool force = false)
    {
        if (InFlight || _queue.Count == 0) return;
        if (!Allowed) { DropWaiting(); return; }
        if (!force && now - _lastSentAt < EventSpacingMs) return;
        var due = _queue[0];
        _queue.RemoveAt(0);
        if (current is { } c && due.Reason != ReportReason.Location) { due.Point = c; due.At = now; }
        long seq = due.Seq ?? ++Seq;
        due.Seq = null;
        double? yaw = FacingYaw;
        var wire = Wire(due.Point);
        if (_rule is { } s) _rule = ReportRule.Sent(s, due.Point, yaw, now);
        else _unseededSentAt = now;
        _lastSentAt = now;
        InFlight = true;
        _idle ??= new TaskCompletionSource();
        _ = Send(due, wire, seq, yaw, _walkDir);
    }

    private static bool Flag(PositionAnswer answer, string key)
        => answer.Body.ValueKind == System.Text.Json.JsonValueKind.Object && answer.Body.TryGetProperty(key, out var v)
           && v.ValueKind == System.Text.Json.JsonValueKind.True;

    private async Task Send(Due due, P2 point, long seq, double? yaw, double? dir)
    {
        bool again = false;
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(_lifetime.Token);
        deadline.CancelAfter(TimeoutMs);
        try
        {
            _lastFailed = false;
            var answer = await write(new(point.X, point.Z, seq, due.At, Session, ReportRule.Wire(due.Reason), yaw, dir), deadline.Token)
                .WaitAsync(deadline.Token);
            if (_disposed || !PosEcho.AnswerApplies(Driver, seq, AnswerFloor)) return;
            if (answer.Status is >= 200 and < 300)
            {
                if (answer.Ok)
                {
                    LastAccepted = point; LastAcceptedAt = clock();
                    Adopted?.Invoke(answer);
                }
                // throttled/superseded: send again; stale, server_owned and any other "no": dropped, never repeated.
                else again = Flag(answer, "throttled") || Flag(answer, "superseded");
                return;
            }
            if (answer.Status == 401) { again = true; return; }
            Refused?.Invoke(point, answer.Pos);
            if (answer.Pos is { } home) { CorrectBaseline(home); Corrected?.Invoke(home); }
            if (answer.Status == 409) Apply(PosEcho.AvatarDriver(Driver, new DriverRefused(seq), Cancelled));
            double now = clock();
            if (answer.Message.Length > 0 && (answer.Reason != _quietReason || now > _quietUntil))
            { _quietReason = answer.Reason; _quietUntil = now + RefusalQuietMs; Toast?.Invoke(answer.Message); }
        }
        catch (Exception)
        {
            _lastFailed = true;
            if (!_disposed && PosEcho.AnswerApplies(Driver, seq, AnswerFloor)) again = true;
        }
        finally
        {
            InFlight = false;
            foreach (var w in due.Waiters) w.TrySetResult();
            due.Waiters.Clear();
            if (again && !_disposed) Requeue(due);
            var idle = _idle;
            if (!_disposed) Flush(null, clock());
            if (!InFlight) { _idle = null; idle?.TrySetResult(); }
        }
    }

    /// <summary>
    /// A report to send again (it goes out with a new sequence number): a <c>location</c> report, or any report with
    /// nothing waiting, goes before the newer ones. Otherwise the waiting head absorbs it — a non-location head takes the
    /// higher rank; a <c>location</c> head (the highest rank) keeps its reason and boundary point and the retry is
    /// dropped on purpose, because that newer report writes the position anyway.
    /// </summary>
    private void Requeue(Due due)
    {
        if (due.Reason == ReportReason.Location || _queue.Count == 0) { _queue.Insert(0, due); return; }
        var head = _queue[0];
        if (Rank(due.Reason) > Rank(head.Reason)) head.Reason = due.Reason;
    }

    /// <summary>
    /// The last report before the channel is disposed (reason <c>stop</c>): the rendered point when it differs from the
    /// reported one, merged with what is waiting; waits for a running flight and for the spacing since the last send, then sends
    /// without waiting for a frame (also inside an order's walk in its target room, where the server writes it quietly). True when
    /// nothing is left to send and the last send did not fail; false on a failure or after
    /// <paramref name="timeoutMs"/> (the HTTP request is then cancelled).
    /// </summary>
    public async Task<bool> FlushOnShutdownAsync(P2? point, int timeoutMs = 1000)
    {
        if (_disposed) return false;
        if (point is not { } p || !Allowed) DropWaiting();
        else if (_rule is { } s)
        {
            double? yaw = FacingYaw;
            bool moved = s.Reported is not { } r || Math.Sqrt((p.X-r.X)*(p.X-r.X)+(p.Z-r.Z)*(p.Z-r.Z)) >= ReportRule.MinMoveM;
            bool turned = yaw is { } a && s.ReportedYaw is { } b && YawChanged(b, a);
            if (moved || turned) Enqueue(ReportReason.Stop, p, clock(), null);
        }
        try
        {
            await DrainAsync().WaitAsync(TimeSpan.FromMilliseconds(timeoutMs));
            return _queue.Count == 0 && !_lastFailed;
        }
        catch (Exception)
        {
            DropWaiting();
            _lifetime.Cancel();
            return false;
        }
    }

    private async Task DrainAsync()
    {
        while (!_disposed)
        {
            if (InFlight) { await WhenIdle; continue; }
            if (_queue.Count == 0 || _lastFailed) return;
            if (!Allowed) { DropWaiting(); return; }
            double remaining = EventSpacingMs - (clock() - _lastSentAt);
            if (remaining > 0) await Task.Delay(TimeSpan.FromMilliseconds(Math.Ceiling(remaining)), _lifetime.Token);
            Flush(null, clock(), force: true);
        }
    }

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true; DropWaiting(); _lifetime.Cancel(); _lifetime.Dispose();
    }
}
