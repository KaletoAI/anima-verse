using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using Godot;

namespace AnimaNative.Figures;

/// <summary>What the loop sample of one running pair/group interaction found (<see cref="FigureManager.PairHeights"/>).</summary>
public sealed class PairHeightMeasure
{
    /// <summary>The arrangement it was measured for (members, halves, sizes, bodies, the anchor).</summary>
    public string Key = "";
    /// <summary>The solve; null = nothing to apply (see <see cref="Note"/>).</summary>
    public PairHeightSolve? Solve;
    /// <summary>Why there is no solve ("" = there is one).</summary>
    public string Note = "";
    /// <summary>What the sample cost on the main thread: in total, in how many ticks, and the dearest of them (milliseconds).</summary>
    public double Ms, SliceMaxMs;
    public int Slices;
    /// <summary>Member → the half it was measured on.</summary>
    public Dictionary<string, string> Clips = new(StringComparer.Ordinal);
    /// <summary>The sampled loop (the check reads it).</summary>
    public Dictionary<string, PairHeightRole> Roles = new(StringComparer.Ordinal);
    public List<PairHeightRelation> Relations = new();
    internal double RetryAt;
    /// <summary>The sample under way (null = finished or not started): the relations it reads, their frames so far, the next phase.</summary>
    internal List<(string Part, string At, string? Target)>? Jobs;
    internal List<List<PairHeightRelationFrame?>> Frames = new();
    internal int Next;
}

/// <summary>
/// PAIR HEIGHT, the loop sampler (scene-render pairHeight.ts WHAT IS MEASURED; the deleted browser client's
/// <c>measurePairHeights</c> / <c>samplePairLoop</c>): at the end of the manager's tick — every figure placed and posed
/// by the clip, before any skeleton updates — every running pair/group interaction whose arrangement changed (its
/// members, the halves they play, their sizes and bodies, the anchor) is sampled once: each member placed where its half
/// puts it at <see cref="PairHeight.Samples"/> phases of one loop and posed from the clip's own tracks, then its
/// ground, hips and legs, the part's chain AT REST ON THAT POSE — the chain as it is rendered before the bend, the
/// clip's root angle turned in; not its bind axis, which hangs where the rendered part is raised; in a channel turned as
/// the channel's guidance leaves it (<see cref="PairHeight.GuidedAxis"/>, the chain's <see cref="SecondaryMotion.OpChain.GuideRad"/>)
/// — and THIS receiver's opening are read. Everything moved is put back within the same tick (<see cref="Figure.SnapshotPairPose"/>).
///
/// COST: one phase of a pair costs about 0.3 ms, a whole loop 6–10 ms (measured by <c>--check channels-real</c>), so the
/// sample is SPREAD OVER TICKS: all samples together get <see cref="SliceBudgetMs"/> per tick (at least one phase).
/// The solve's offsets reach the figures in the tick after the last phase (<see cref="PairHeightOf"/> →
/// <see cref="Figure.SetPairHeight"/>, which fades them in). On a furniture place a member's ground is the place's
/// surface and its floor the room's (<see cref="PairHeight.SupportM"/>): who stands or kneels takes the gap, who lies or
/// sits stays. An arrangement whose contact cannot be read yet is tried again after a second.
///
/// THE REFERENCE SIZE: a clip is aligned on 1.70 m figures (the Pose library). When every member's pair scale is
/// 1 (to <see cref="ReferenceScaleEps"/>) nothing is measured and nothing applied — the alignment stands as it was made.
/// </summary>
public partial class FigureManager
{
    private readonly List<(Figure Fig, PairPlay It, string Clip)> _pairTicked = new();
    private readonly Dictionary<string, PairHeightMeasure> _pairHeights = new(StringComparer.Ordinal);

    /// <summary>A pair scale this close to 1 is the reference size (1.70 m to a micrometre: heights arrive as centimetres / 100).</summary>
    public const double ReferenceScaleEps = 1e-6;
    /// <summary>Apply the vertical size compensation (false = measure nothing, apply nothing: the check's "none").</summary>
    public bool PairHeightOn { get; set; } = true;
    /// <summary>What all loop samples together may take of one tick (milliseconds; one phase always runs).</summary>
    public const double SliceBudgetMs = 1.5;
    /// <summary>Interaction id → its loop sample.</summary>
    public IReadOnlyDictionary<string, PairHeightMeasure> PairHeights => _pairHeights;

    /// <summary>
    /// npcs.ts <c>pairHeightOf</c>: the hips offset of <paramref name="fig"/> while it plays pair half <paramref name="clip"/>
    /// — what the loop sample of its interaction solved; 0 until it is measured, and for a half it was not measured on.
    /// </summary>
    private (double Offset, bool[] Planted) PairHeightOf(Figure fig, PairPlay it, string clip)
    {
        _pairTicked.Add((fig, it, clip));
        if (!PairHeightOn || !_pairHeights.TryGetValue(it.Id, out var m) || m.Solve is not { } solve
            || !m.Clips.TryGetValue(fig.CharacterName, out var measured) || measured != clip) return (0.0, Array.Empty<bool>());
        return (solve.Offsets.TryGetValue(it.Role, out double o) ? o : 0.0,
                solve.Planted.TryGetValue(it.Role, out var planted) ? planted : Array.Empty<bool>());
    }

    private void MeasurePairHeights()
    {
        if (!PairHeightOn) { _pairHeights.Clear(); _pairTicked.Clear(); return; }
        var groups = new Dictionary<string, List<(Figure Fig, PairPlay It, string Clip)>>(StringComparer.Ordinal);
        foreach (var row in _pairTicked)
        {
            if (!groups.TryGetValue(row.It.Id, out var list)) groups[row.It.Id] = list = new();
            list.Add(row);
        }
        _pairTicked.Clear();
        foreach (string id in _pairHeights.Keys.ToList()) if (!groups.ContainsKey(id)) _pairHeights.Remove(id);
        long tick0 = Stopwatch.GetTimestamp();
        bool ran = false;
        foreach (var (id, list) in groups)
        {
            if (list.Count < 2) continue;
            var a = list[0].It.Anchor;
            string key = string.Join("|", list.Select(m => $"{m.Fig.CharacterName}:{m.Clip}:{m.Fig.BodyHeight:R}:{m.Fig.Skeleton?.GetInstanceId() ?? 0}:{m.Fig.Secondary?.Rev}")
                                              .OrderBy(x => x, StringComparer.Ordinal))
                         + FormattableString.Invariant($"@{a.X:0.###},{a.Z:0.###},{a.Yaw:0.####},{a.PlaceId}");
            if (!_pairHeights.TryGetValue(id, out var m) || m.Key != key || (m.Jobs is null && m.Solve is null && m.Note != ReferenceSize && _clock >= m.RetryAt))
            {
                m = new PairHeightMeasure { Key = key, RetryAt = _clock + 1 };
                foreach (var row in list) m.Clips[row.Fig.CharacterName] = row.Clip;
                _pairHeights[id] = m;
                if (list.All(row => Math.Abs(PairScale.FigureScale(row.Fig.BodyHeight) - 1) < ReferenceScaleEps)) { m.Note = ReferenceSize; continue; }
                if (list.Any(row => row.It.Role.Length == 0 || row.Fig.ClipPending(row.Clip) || !(row.Fig.PairClipDuration(row.Clip) > 0))) { m.Note = "a half is not bound yet"; continue; }
                if (!BeginPairLoop(list, m)) { m.Note = m.Note.Length > 0 ? m.Note : "a member cannot be posed"; continue; }
            }
            if (m.Jobs is null) continue;
            if (ran && Stopwatch.GetElapsedTime(tick0).TotalMilliseconds >= SliceBudgetMs) continue;
            ran = true;
            long t0 = Stopwatch.GetTimestamp();
            bool ok = SamplePairSlice(list, m, tick0);
            double ms = Stopwatch.GetElapsedTime(t0).TotalMilliseconds;
            m.Ms += ms; m.Slices++; m.SliceMaxMs = Math.Max(m.SliceMaxMs, ms);
            if (!ok) { m.Jobs = null; m.Note = m.Note.Length > 0 ? m.Note : "a member cannot be posed"; continue; }
            if (m.Next < PairHeight.Samples) continue;
            for (int j = 0; j < m.Jobs.Count; j++)
                m.Relations.Add(new PairHeightRelation($"{m.Jobs[j].Part}>{m.Jobs[j].At}:{m.Jobs[j].Target ?? "auto"}", m.Jobs[j].Part, m.Jobs[j].At, m.Frames[j]));
            m.Jobs = null;
            if (!m.Relations.Any(r => r.Frames.Any(f => f is not null))) { m.Note = "no contact could be read"; continue; }
            m.Solve = PairHeight.Offsets(m.Roles, m.Relations);
        }
    }

    private const string ReferenceSize = "reference size";

    /// <summary>Where pair half <paramref name="clip"/> puts <paramref name="fig"/> at clip time <paramref name="t"/>: the
    /// root (the scaled root path at the anchor, on its ground) and its rotation (the anchor's yaw under the role turn) —
    /// <see cref="TickPair"/>'s placement without the entry blend; FloorM = the floor there when the ground is a place's
    /// surface; null when the half has no root path.</summary>
    private (Vector3 Position, Quaternion Rotation, double GroundM, double? FloorM)? PairTargetAt(Figure fig, PairPlay it, string clip, double t)
    {
        if (Clips.PairRootAt(clip, t, fig.Sets) is not { } unscaled) return null;
        var root = PairScale.ScaleRoot((unscaled.X, unscaled.Z), unscaled.Pivot, PairScale.FigureScale(fig.BodyHeight));
        var room = _rowByName.TryGetValue(fig.CharacterName, out var row) ? row.RoomId : "";
        double Floor(double x, double z) => RoomStandAt?.Invoke(room, x, z) ?? GroundYAt?.Invoke(x, z) ?? _height.GroundAt(x, z);
        var at = it.Place(root, (id, x, z) => SeatYAt?.Invoke(room, id, x, z), (_, _) => null, Floor);
        double? floor = string.IsNullOrEmpty(it.Anchor.PlaceId) ? null : Floor(at.X, at.Z);
        double yaw = it.Anchor.Yaw;
        var position = new Vector3((float)at.X, (float)at.Y, (float)at.Z);
        var rotation = Quaternion.FromEuler(new Vector3(0, (float)yaw, 0));
        var turn = Clips.RoleTurnFor(clip, fig.Sets);
        if (!turn.IsZero)
        {
            var frame = RoleTurn.YawFrame(yaw);
            var fix = RoleTurn.Fix(turn, frame);
            if (!fix.IsIdentity)
            {
                var (moved, q) = RoleTurn.FixRoot(fix, RoleTurn.FixPivot(at, frame, fig.PairHipsAt(clip, t) ?? new V3(0, fig.PairHipsBindY, 0)), at);
                position = new Vector3((float)moved.X, (float)moved.Y, (float)moved.Z);
                rotation = (new Quaternion((float)q.X, (float)q.Y, (float)q.Z, (float)q.W) * rotation).Normalized();
            }
        }
        return (position, rotation, at.Y, floor);
    }

    /// <summary>Start the loop sample of one interaction: its roles and the relations it reads; false when the roles are not distinct.</summary>
    private bool BeginPairLoop(List<(Figure Fig, PairPlay It, string Clip)> list, PairHeightMeasure m)
    {
        foreach (var row in list)
            m.Roles[row.It.Role] = new PairHeightRole(new List<PairHeightRoleFrame>());
        if (m.Roles.Count != list.Count) return false;
        var declared = list.Select(row => Clips.ContactFor(row.Clip, row.Fig.Sets)).FirstOrDefault(c => c is { Relations.Count: > 0 })?.Relations;
        var jobs = new List<(string Part, string At, string? Target)>();
        if (declared is not null) { foreach (var r in declared) if (r.Target != "none") jobs.Add((r.Part, r.At, r.Target)); }
        else if (list.Count == 2)
        {
            // No declared relation: a pair is read in both directions, whichever finds a contact counts.
            jobs.Add((list[0].It.Role, list[1].It.Role, null));
            jobs.Add((list[1].It.Role, list[0].It.Role, null));
        }
        m.Jobs = jobs;
        m.Frames = jobs.Select(_ => new List<PairHeightRelationFrame?>()).ToList();
        m.Next = 0;
        return true;
    }

    /// <summary>
    /// The next phases of one interaction's loop sample, until the tick's budget (counted from <paramref name="tick0"/>)
    /// is used — at least one. Every member's root and bones are put back before it returns. False when a member
    /// cannot be posed.
    /// </summary>
    private bool SamplePairSlice(List<(Figure Fig, PairPlay It, string Clip)> list, PairHeightMeasure m, long tick0)
    {
        var jobs = m.Jobs!;
        var restores = new List<Action>();
        var rested = new HashSet<Figure>();
        try
        {
            foreach (var row in list)
            {
                if (row.Fig.SnapshotPairPose() is not { } restore) return false;
                restores.Add(restore);
            }
            var byRole = list.ToDictionary(row => row.It.Role, StringComparer.Ordinal);
            var contacts = list.ToDictionary(row => row.It.Role, row => Clips.ContactFor(row.Clip, row.Fig.Sets), StringComparer.Ordinal);
            double duration = list.Min(row => row.Fig.PairClipDuration(row.Clip));
            var restedNow = new HashSet<string>(StringComparer.Ordinal);
            var taken = new HashSet<string>(StringComparer.Ordinal);
            do
            {
                double t = (double)m.Next / PairHeight.Samples * duration;
                foreach (var row in list)
                {
                    if (PairTargetAt(row.Fig, row.It, row.Clip, t) is not { } placed || !row.Fig.PosePairSample(row.Clip, t)) return false;
                    row.Fig.Position = placed.Position;
                    row.Fig.Quaternion = placed.Rotation;
                    if (row.Fig.PairBodyNow() is not { } body) { m.Note = "a member has no hips or legs"; return false; }
                    ((List<PairHeightRoleFrame>)m.Roles[row.It.Role].Frames).Add(new PairHeightRoleFrame(placed.GroundM, body.HipsM, body.Legs, placed.FloorM));
                }
                restedNow.Clear();
                taken.Clear();
                for (int j = 0; j < jobs.Count; j++)
                {
                    PairHeightRelationFrame? frame = null;
                    if (byRole.TryGetValue(jobs[j].Part, out var e) && byRole.TryGetValue(jobs[j].At, out var r)
                        && e.Fig.Secondary is { Motion.HasOpChains: true } secondary && r.Fig.PairEntry?.Channels is { } channels)
                    {
                        if (restedNow.Add(jobs[j].Part)) { secondary.SampleRest(contacts[jobs[j].Part]?.RootFor(jobs[j].Part)); rested.Add(e.Fig); }
                        if (taken.Add(jobs[j].At)) channels.Take(r.Fig.CharacterName, new PartnerInteraction(r.It.Id, r.It.Kind));
                        var chains = secondary.Motion.OpChains();
                        if (ChainBend.FindContact(chains, channels.Snapshot.Channels, channels.Targets, jobs[j].Target ?? "channel") is { } hit
                            && ChainBend.SampleOf(chains, channels.Snapshot.Channels, channels.Targets, hit) is { } sample)
                            frame = PairHeight.RelationFrame(new[] { sample.Base, sample.Tip }, sample.O,
                                                             sample.Channel ? sample.U : null, sample.Channel ? chains[hit.Chain].GuideRad : 0);
                    }
                    m.Frames[j].Add(frame);
                }
                m.Next++;
            }
            while (m.Next < PairHeight.Samples && Stopwatch.GetElapsedTime(tick0).TotalMilliseconds < SliceBudgetMs);
            return true;
        }
        finally
        {
            foreach (var restore in restores) restore();
            foreach (var fig in rested) fig.Secondary?.EndSampleRest();
        }
    }
}
