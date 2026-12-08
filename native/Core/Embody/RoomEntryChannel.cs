using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using AnimaNative.Api;
using AnimaNative.Scatter;
using AnimaNative.Scene;

namespace AnimaNative.Embody;

/// <summary>
/// Task 51 / E7-T6: main.ts' ONE room request machine shared by walking, stairs and lift. Durations use
/// the caller's monotonic milliseconds: hold 1.5 s, rejection 4 s from answer, confirmation 10 s from send.
/// Reset cancels the owned deadline and invalidates late continuations; transport must honor cancellation.
/// Plan E4 Task 5: the request never holds the figure. A walking switch (<see cref="Walk"/>) reports its outcome
/// through <see cref="Entered"/> and <see cref="Refused"/>; a ride gets it from the task of <see cref="EnterAsync"/>.
/// </summary>
public sealed class RoomEntryChannel(Func<string,CancellationToken,Task<PositionAnswer>> send, Func<double> clock) : IDisposable
{
    public const double HoldSeconds=1.5, RejectMs=4000, ConfirmMs=10000;
    public const int TimeoutMs=10000;
    private RoomWalkState _walk=RoomWalk.IdleRoomWalk();
    private readonly Dictionary<string,double> _rejected=new();
    private CancellationTokenSource? _flight;
    private double _requestedAt;
    private int _generation;
    private string _location="";
    private string? _blockedLocation;
    public bool BlockedAtLocation => _blockedLocation is not null && _blockedLocation==_location;
    public string? RequestedRoom { get; private set; }
    public bool InFlight => _flight is not null;
    public Task<bool>? Pending { get; private set; }
    public Action<string>? Toast { get; set; }
    public bool Rejected(string room) => _rejected.GetValueOrDefault(room)>clock();
    public void Idle() => _walk=RoomWalk.IdleRoomWalk();
    /// <summary>The room the walking hysteresis holds as the next one (its hold is running), else null.</summary>
    public string? WalkCandidate => _walk.Candidate;
    /// <summary>A walking switch the server accepted: the room it entered.</summary>
    public event Action<string>? Entered;
    /// <summary>
    /// A walking switch the server refused with an answer: the room and that answer. Not raised for a 409
    /// <c>not_in_location</c> (a block of the location, <see cref="SetLocation"/>), a 401 or a failed or timed-out request.
    /// </summary>
    public event Action<string, PositionAnswer>? Refused;

    /// <summary>Track the server-confirmed location; a new location clears a 409 not_in_location block.</summary>
    public void SetLocation(string confirmedLocationId)
    {
        string loc = confirmedLocationId ?? "";
        if (_location==loc) return;
        _location=loc;
        if (_blockedLocation is not null && _blockedLocation!=loc) _blockedLocation=null;
    }

    /// <summary>The last room candidate must survive quitting during the normal 1.5 s walking hold.</summary>
    public async Task FlushOnShutdownAsync()
    {
        if (Pending is { } pending) await pending;
        if (_walk.Candidate is { } room && room != RequestedRoom && !BlockedAtLocation && !Rejected(room))
            await EnterAsync(room);
    }

    /// <summary>Keep the old due clock while gated, so a freed line does not add a second hold.</summary>
    public void Walk(string? current, P2 pos, IReadOnlyList<ElevatorRoom> rooms, int level)
    {
        if (RequestedRoom is { } requested && (requested==current || clock()-_requestedAt>ConfirmMs)) RequestedRoom=null;
        var before=_walk;
        var result=RoomWalk.NearestRoomSwitch(current,pos,rooms,level,before,clock(),HoldSeconds);
        if (result.Next is not { } next || next==current) { _walk=result.State; return; }
        bool gated=InFlight || BlockedAtLocation || next==RequestedRoom || Rejected(next);
        _walk=gated ? before : result.State;
        if (!gated) Pending=WalkEnterAsync(next);
    }

    /// <summary>The request of a walking switch: its outcome goes out through <see cref="Entered"/>/<see cref="Refused"/>.</summary>
    private async Task<bool> WalkEnterAsync(string room)
    {
        var (ok, refusal, _) = await RequestAsync(room, false);
        if (ok) Entered?.Invoke(room);
        else if (refusal is { } answer) Refused?.Invoke(room, answer);
        return ok;
    }

    /// <summary>Only rides announce player-authored refusal text; walking stays silent (its refusal goes to <see cref="Refused"/>).</summary>
    public async Task<bool> EnterAsync(string room, bool announce=false) => (await RequestAsync(room, announce)).Ok;

    /// <summary>
    /// <see cref="EnterAsync"/> that also says whether the server answered at all (false for a timeout, a transport
    /// failure, a gated, stale or cancelled request) — a ride rolls back either way but explains only the silent case.
    /// </summary>
    public async Task<(bool Ok, bool Answered)> EnterAnsweredAsync(string room, bool announce=false)
    { var r=await RequestAsync(room, announce); return (r.Ok, r.Answered); }

    /// <summary>
    /// One request: Ok on a 2xx answer of the current generation; Refusal is the answer of a current refusal other than a
    /// 409 <c>not_in_location</c> or a 401, null otherwise (a failure, a timeout, a stale or cancelled request).
    /// </summary>
    private async Task<(bool Ok, PositionAnswer? Refusal, bool Answered)> RequestAsync(string room, bool announce)
    {
        if (InFlight || BlockedAtLocation || Rejected(room)) return (false, null, false);
        var deadline=new CancellationTokenSource(TimeoutMs);
        _flight=deadline; int generation=_generation;
        RequestedRoom=room; _requestedAt=clock();
        bool notInLocation=false, answered=false;
        PositionAnswer? refusal=null;
        try
        {
            var answer=await send(room,deadline.Token).WaitAsync(deadline.Token);
            if (generation!=_generation) return (false, null, false);
            answered=true;
            if (answer.Status is >=200 and <300) return (true, null, true);
            if (answer.Status==409 && answer.Reason=="not_in_location")
            {
                notInLocation=true;
                _blockedLocation=_location;
            }
            else if (answer.Status!=401) refusal=answer;
            if (announce && answer.Reason.Length>0 && answer.Message.Length>0) Toast?.Invoke(answer.Message);
        }
        catch (Exception) when (generation==_generation) { /* Timeout/network refusal shares the cooldown. */ }
        catch (OperationCanceledException) { return (false, null, false); }
        finally
        {
            if (_flight==deadline) _flight=null;
            deadline.Dispose();
        }
        if (generation==_generation)
        {
            if (!notInLocation) _rejected[room]=clock()+RejectMs;
            RequestedRoom=null;
            return (false, refusal, answered);
        }
        return (false, null, false);
    }

    public void Reset()
    {
        _generation++; _flight?.Cancel(); _flight=null;
        Idle(); RequestedRoom=null; _rejected.Clear(); _blockedLocation=null;
    }
    public void Dispose() => Reset();
}
