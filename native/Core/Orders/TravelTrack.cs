using System;
using System.Collections.Generic;
using AnimaNative.Scatter;

namespace AnimaNative.Orders;

/// <summary>
/// The longitudinal part of a travel order (plan E6 decision 6): the word-for-word port of the server's
/// <c>travel_engine.journey_state</c> on the merged route points. Points are <c>(x, z, t)</c>, <c>t</c> in route seconds
/// from <c>startedAtS</c> (motion clock). Zero-time segments are skipped (walked in no time), before the start the
/// FIRST point holds, from the last <c>t</c> on the LAST point (<c>Arrived</c>); a waypoint's instant belongs to the
/// segment starting there.
/// <para>
/// Windows (decision 4) are cuts of the same piecewise linear function <c>t ↦ (x, z)</c>. <see cref="Merge"/> inserts
/// a window's points sorted by <c>t</c> (equal <c>t</c>: insertion order) and drops every point within
/// <see cref="SameTimeS"/> of a point the track already held. Each window covers <c>[t_first, t_last]</c>; overlapping
/// sections join. A gap between two sections is never bridged: a time inside it holds at the end of the section
/// before it until a window fills the gap. For a window the last point is not necessarily the goal: <c>Arrived</c>
/// then reads "past the known coverage". Hand derivations: native/tests/Derivations/travel_track.md.
/// </para>
/// </summary>
public sealed class TravelTrack
{
    /// <summary>Two points closer in time than this are the same point (decision 6).</summary>
    public const double SameTimeS = 1e-6;

    private readonly List<(double X, double Z, double T)> _pts = new();
    private readonly List<(double Lo, double Hi)> _sections = new();

    /// <summary>
    /// How far a window reaches back behind the read time, seconds (= the server's <c>motion_orders.WINDOW_BACK_S</c>):
    /// what lies further behind the shown time is dropped by <see cref="Trim"/>.
    /// </summary>
    public const double WindowBackS = 5.0;

    /// <summary>
    /// The segment the last <see cref="Locate"/> walked (plan E7 Task 4): the next one starts its scan there when its
    /// time is not earlier than that segment's start, else from the front. Reset by every change of the point list.
    /// </summary>
    private int _cursor;

    public double StartedAtS { get; }

    public TravelTrack(double startedAtS, IReadOnlyList<(double X, double Z, double T)> points)
    {
        if (points.Count == 0) throw new ArgumentException("a travel track needs at least one point", nameof(points));
        StartedAtS = startedAtS;
        _pts.AddRange(points);
        AddSection(points[0].T, points[^1].T);
    }

    /// <summary>The merged points as a metre polyline (x, z), in time order: the travel line's route (Task 4).</summary>
    public IReadOnlyList<(double X, double Z)> Route => _pts.ConvertAll(p => (p.X, p.Z));

    /// <summary>The merged point count.</summary>
    public int PointCount => _pts.Count;

    /// <summary>The motion second the known route ends at (started + the last point's <c>t</c>).</summary>
    public double CoveredUntilS => StartedAtS + _pts[^1].T;

    /// <summary>The polyline length in metres (journey_state's <c>total_m</c>, unrounded).</summary>
    public double TotalM
    {
        get
        {
            double total = 0;
            for (int i = 0; i + 1 < _pts.Count; i++) total += Length(i);
            return total;
        }
    }

    /// <summary>Merges a window (or any cut of the same route) into the track.</summary>
    public void Merge(IReadOnlyList<(double X, double Z, double T)> window)
    {
        if (window.Count == 0) return;
        // Only the points held BEFORE this merge count as known: a window's own seat leg keeps both its t-0 points.
        var held = new List<double>(_pts.Count);
        foreach (var q in _pts) held.Add(q.T);
        foreach (var p in window)
        {
            if (held.Exists(t => Math.Abs(t - p.T) <= SameTimeS)) continue;
            // After every point with t <= p.T: equal times keep their insertion order.
            int at = _pts.Count;
            while (at > 0 && _pts[at - 1].T > p.T) at--;
            _pts.Insert(at, p);
        }
        AddSection(window[0].T, window[^1].T);
        _cursor = 0;
    }

    /// <summary>
    /// Drops what lies behind (plan E7 Task 4, [K] in travel_track.md): every point with <c>t</c> before
    /// <c>(motionS − StartedAtS) − WindowBackS</c> except the last of them (it holds the segment the cut runs through), and
    /// the sections with it — a section ending before the kept point goes, one reaching across it starts there. Reads at
    /// or after the cut are unchanged. Only for window tracks: a participant's own full route stays whole.
    /// </summary>
    public void Trim(double motionS)
    {
        double cut = motionS - StartedAtS - WindowBackS;
        int before = 0;
        while (before < _pts.Count && _pts[before].T < cut) before++;
        if (before < 2) return;
        _pts.RemoveRange(0, before - 1);
        _cursor = 0;
        double first = _pts[0].T;
        for (int i = _sections.Count - 1; i >= 0; i--)
        {
            var (lo, hi) = _sections[i];
            if (hi < first - SameTimeS) _sections.RemoveAt(i);
            else if (lo < first) _sections[i] = (first, hi);
        }
    }

    private void AddSection(double lo, double hi)
    {
        _sections.Add((lo, hi));
        _sections.Sort((a, b) => a.Lo.CompareTo(b.Lo));
        for (int i = 0; i + 1 < _sections.Count;)
        {
            var (a, b) = (_sections[i], _sections[i + 1]);
            if (b.Lo <= a.Hi + SameTimeS)
            {
                _sections[i] = (a.Lo, Math.Max(a.Hi, b.Hi));
                _sections.RemoveAt(i + 1);
            }
            else i++;
        }
    }

    private double Length(int seg)
    {
        double dx = _pts[seg + 1].X - _pts[seg].X, dz = _pts[seg + 1].Z - _pts[seg].Z;
        return Math.Sqrt(dx * dx + dz * dz);
    }

    /// <summary>
    /// The end of the section before <paramref name="tau"/> when <paramref name="tau"/> lies in a gap between two sections
    /// (route seconds), else null.
    /// </summary>
    private double? GapHold(double tau)
    {
        double? before = null;
        foreach (var (lo, hi) in _sections)
        {
            if (tau >= lo - SameTimeS && tau <= hi + SameTimeS) return null;
            if (hi < tau) before = hi;
        }
        return before;
    }

    /// <summary>Where the walk stands at route time tau: the point, the segment, the fraction in it, arrived/walking.</summary>
    private (P2 Pos, int Seg, double Frac, bool Arrived, bool Walking) Locate(double tau)
    {
        int n = _pts.Count;
        double totalT = _pts[^1].T;
        if (n == 1 || tau >= totalT)
            return (new P2(_pts[^1].X, _pts[^1].Z), Math.Max(n - 2, 0), 1, true, false);
        if (tau < _pts[0].T || tau < 0)
            return (new P2(_pts[0].X, _pts[0].Z), 0, 0, false, false);
        if (GapHold(tau) is { } hold)
        {
            // The LAST point with t == hold ends the section; the segment ending there is the one walked last.
            int end = 0;
            for (int i = 0; i < n; i++)
                if (_pts[i].T <= hold + SameTimeS) end = i;
            return (new P2(_pts[end].X, _pts[end].Z), Math.Max(end - 1, 0), 1, false, false);
        }
        // The points are in time order, so every segment before the cursor ends at or before the cursor's start: when
        // tau is not earlier than that start, the scan from the cursor finds the same segment as the scan from the front.
        int from = _cursor < n - 1 && tau >= _pts[_cursor].T ? _cursor : 0;
        for (int i = from; i + 1 < n; i++)
        {
            double t0 = _pts[i].T, t1 = _pts[i + 1].T, span = t1 - t0;
            if (span <= 0 || tau >= t1) continue;
            double frac = (tau - t0) / span;
            _cursor = i;
            return (new P2(_pts[i].X + (_pts[i + 1].X - _pts[i].X) * frac, _pts[i].Z + (_pts[i + 1].Z - _pts[i].Z) * frac),
                    i, frac, false, true);
        }
        // Unreachable (tau < totalT means a segment still has time left), as in journey_state.
        return (new P2(_pts[^1].X, _pts[^1].Z), Math.Max(n - 2, 0), 1, true, false);
    }

    /// <summary>The position at a motion second (journey_state's <c>pos</c>, <c>seg</c> and <c>arrived</c>, unrounded).</summary>
    public (P2 Pos, int Seg, bool Arrived) At(double motionS)
    {
        var l = Locate(motionS - StartedAtS);
        return (l.Pos, l.Seg, l.Arrived);
    }

    /// <summary>Real seconds until the last point (a delayed start included), 0 once there (journey_state's <c>remaining_s</c>).</summary>
    public double RemainingS(double motionS) => Math.Max(0, _pts[^1].T - (motionS - StartedAtS));

    /// <summary>Metres walked at a motion second (journey_state's <c>progress_m</c>, unrounded).</summary>
    public double ProgressM(double motionS)
    {
        var l = Locate(motionS - StartedAtS);
        if (l.Arrived) return TotalM;
        double walked = 0;
        for (int i = 0; i < l.Seg; i++) walked += Length(i);
        return walked + Length(l.Seg) * l.Frac;
    }

    /// <summary>
    /// The unit direction of the segment at a motion second; a segment without length takes the next one with length,
    /// else the one before; none at all = +x.
    /// </summary>
    public P2 TangentAt(double motionS)
    {
        int seg = Locate(motionS - StartedAtS).Seg;
        int n = _pts.Count;
        for (int i = seg; i + 1 < n; i++)
            if (Length(i) > 1e-9) return Direction(i);
        for (int i = Math.Min(seg, n - 2) - 1; i >= 0; i--)
            if (Length(i) > 1e-9) return Direction(i);
        return new P2(1, 0);
    }

    private P2 Direction(int seg)
    {
        double len = Length(seg);
        return new P2((_pts[seg + 1].X - _pts[seg].X) / len, (_pts[seg + 1].Z - _pts[seg].Z) / len);
    }

    /// <summary>
    /// The raw left normal of the running segment, <c>(−dz, dx) / |d|</c> (as the server's
    /// <c>travel_orders.slot_point</c>) — pure; the drawn normal turns toward it in <see cref="TravelRefine.Turn"/>.
    /// </summary>
    public P2 SegmentNormalAt(double motionS)
    {
        var d = TangentAt(motionS);
        return new P2(-d.Z, d.X);
    }

    /// <summary>The route speed in m/s at a motion second; 0 before the start, in a gap and after the last point.</summary>
    public double SpeedAt(double motionS)
    {
        var l = Locate(motionS - StartedAtS);
        if (!l.Walking) return 0;
        double span = _pts[l.Seg + 1].T - _pts[l.Seg].T;
        return Length(l.Seg) / span;
    }
}

/// <summary>
/// The shown travel time a <see cref="TravelTrack"/> is read at (plan E6 decision 6, clock; review R1 #3): anchored to
/// the motion clock the polls deliver (<c>FigureManager.MotionNow</c>), never to the order player's once-set clock. Per
/// frame <c>e = motionNow − (Shown + dt)</c>; within <see cref="SnapS"/> the clock runs at most <see cref="RateMax"/>
/// (20 %) fast or slow toward it, beyond it jumps (<see cref="Snapped"/> for that frame; the caller blends the position
/// over <c>PairBlend.BlendS</c>); while the world is frozen it stands. Derivation [C] in travel_track.md.
/// </summary>
public sealed class TravelClock
{
    public const double SnapS = 2.0, RateMax = 0.2;

    /// <summary>The shown travel time in motion seconds.</summary>
    public double Shown { get; set; }

    /// <summary>The last <see cref="Step"/> jumped to the motion clock.</summary>
    public bool Snapped { get; private set; }

    public void Step(double motionNow, double dt, bool frozen)
    {
        Snapped = false;
        if (frozen) return;
        double predicted = Shown + dt;
        double e = motionNow - predicted;
        if (Math.Abs(e) > SnapS)
        {
            Shown = motionNow;
            Snapped = true;
            return;
        }
        double limit = RateMax * dt;
        Shown = predicted + Math.Clamp(e, -limit, limit);
    }
}
