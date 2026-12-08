using System;
using System.Collections.Generic;
using System.Text.Json;

namespace AnimaNative.Figures;

/// <summary>A clip's bend limits (chainBend.ts <c>BendLimits</c>): the total turn in degrees a chain may take in the
/// raised and in the resting state.</summary>
public readonly record struct BendLimits(double RaisedTotalDeg, double RestingTotalDeg);

/// <summary>A clip's root angle (chainBend.ts <c>RootAngle</c>, Ruling A158).</summary>
public readonly record struct RootAngle(double PitchDeg, double YawDeg);

/// <summary>The body frame the root angle is read in (chainBend.ts <c>BendFrame</c>): the figure's side and up.</summary>
public readonly record struct BendFrame(V3 Side, V3 Up);

/// <summary>One joint's turn of a bend (chainBend.ts <c>BendResult.turns</c>): a WORLD rotation about that joint.</summary>
public readonly record struct BendTurn(int Joint, Quat Q);

/// <summary>chainBend.ts <c>BendResult</c>.</summary>
public sealed record BendResult(V3[] Points, BendTurn[] Turns, double Deg, double WantDeg, double LimitDeg, double MaxDeg, double Gate,
                                double RootDeg, double InnerDeg, bool AtLimit);

/// <summary>pairFit.ts <c>FitSample</c>, the part the bend reads: the chain's points (joints, then the tip), the
/// target's opening and unit axis, the chain's raised fraction and whether the target is a channel.</summary>
public sealed record ContactSample(V3 Tip, V3 Base, V3 O, V3 U, V3[] Chain, double Raised, bool Channel);

/// <summary>What <see cref="ChainBend.FindContact"/> reads of an entering chain (secondaryMotion.ts <c>opChains</c>).</summary>
public interface IOpChain
{
    string Op { get; }
    double Raised { get; }
    /// <summary>Segments of the chain; point i is segment i's start, point <c>Segments</c> the last one's end.</summary>
    int Segments { get; }
    V3 Point(int i);
}

/// <summary>
/// The chain bend of a pair contact — packages/scene-render/src/chainBend.ts (limits, shares, the gate, the solve,
/// the root angle, the body frame) and pairFit.ts <c>findContact</c> / <c>contactSampleOf</c> / <c>bendSample</c>.
/// Godot-free. Vectors: shared/test-vectors/channel_rules.json.
/// </summary>
public static class ChainBend
{
    /// <summary><c>BEND_LIMITS_DEFAULT</c>.</summary>
    public static readonly BendLimits DefaultLimits = new(15, 120);
    /// <summary><c>ROOT_PITCH_MAX_DEG</c> / <c>ROOT_YAW_MAX_DEG</c>.</summary>
    public const double RootPitchMaxDeg = 60;
    public const double RootYawMaxDeg = 30;
    /// <summary><c>BEND_SWEEPS</c> / <c>BEND_NEAR_M</c> / <c>BEND_REACH_M</c>.</summary>
    public const int Sweeps = 24;
    public const double NearM = 0.03;
    public const double ReachM = 0.08;

    private const double Deg = Math.PI / 180;

    private static double Len(V3 p) => Math.Sqrt(p.X * p.X + p.Y * p.Y + p.Z * p.Z);

    /// <summary><c>quatOf</c>: the rotation of a rotation vector (axis · angle).</summary>
    public static Quat QuatOf(V3 w)
    {
        double a = Len(w);
        if (a < 1e-12) return Quat.Identity;
        double s = Math.Sin(a / 2) / a;
        return new Quat(w.X * s, w.Y * s, w.Z * s, Math.Cos(a / 2));
    }

    /// <summary><c>quatMul</c> (a · b, b applied first).</summary>
    public static Quat QuatMul(Quat a, Quat b) => new(
        a.W * b.X + a.X * b.W + a.Y * b.Z - a.Z * b.Y,
        a.W * b.Y - a.X * b.Z + a.Y * b.W + a.Z * b.X,
        a.W * b.Z + a.X * b.Y - a.Y * b.X + a.Z * b.W,
        a.W * b.W - a.X * b.X - a.Y * b.Y - a.Z * b.Z);

    /// <summary><c>quatRotate</c>: q · (v, 0) · q*.</summary>
    public static V3 QuatRotate(Quat q, V3 v)
    {
        var r = QuatMul(QuatMul(q, new Quat(v.X, v.Y, v.Z, 0)), new Quat(-q.X, -q.Y, -q.Z, q.W));
        return new V3(r.X, r.Y, r.Z);
    }

    /// <summary><c>quatAngle</c>.</summary>
    public static double QuatAngle(Quat q) => 2 * Math.Acos(Math.Min(1, Math.Abs(q.W)));

    private static double Clamp01(double v) => Math.Max(0, Math.Min(1, double.IsFinite(v) ? v : 0));

    /// <summary><c>bendLimitAt</c>: the limit at a raised fraction, linear between resting (0) and raised (1).</summary>
    public static double LimitAt(BendLimits limits, double raised)
    {
        double r = Clamp01(raised);
        double lo = limits.RestingTotalDeg, hi = limits.RaisedTotalDeg;
        return Math.Max(0, lo + (hi - lo) * r);
    }

    /// <summary><c>bendShares</c>: the root's share and n − 1 equal inner shares, (1 − raised) / n each.</summary>
    public static double[] Shares(int n, double raised)
    {
        if (n < 1) return Array.Empty<double>();
        double inner = (1 - Clamp01(raised)) / n;
        var c = new double[n];
        c[0] = 1 - (n - 1) * inner;
        for (int i = 1; i < n; i++) c[i] = inner;
        return c;
    }

    /// <summary><c>bendGate</c>: 0 with the tip <see cref="ReachM"/> before the opening, 1 from <see cref="NearM"/> on.</summary>
    public static double Gate(double sTip)
    {
        if (!double.IsFinite(sTip)) return 0;
        return Math.Max(0, Math.Min(1, (sTip + ReachM) / (ReachM - NearM)));
    }

    /// <summary><c>rotVecOf</c>.</summary>
    private static V3 RotVecOf(Quat q)
    {
        double sh = Math.Sqrt(Math.Max(0, 1 - q.W * q.W));
        if (sh < 1e-12) return V3.Zero;
        return new V3(q.X, q.Y, q.Z) * (((q.W < 0 ? -1 : 1) * QuatAngle(q)) / sh);
    }

    /// <summary>
    /// <c>solveChainBend</c>: turn the chain (joints, then the tip) so that its effectors come onto the target's axis
    /// line — the tip always, for a channel also the joints near and past the opening (weight clamp(1 + s / NEAR)).
    /// At raised 1 (or a single link) the root alone turns rigidly; below, joint j turns by share c_j of one rotation
    /// vector ω. The total is cut at <paramref name="limitDeg"/> × the gate.
    /// </summary>
    public static BendResult Solve(IReadOnlyList<V3> points, V3 o, V3 u, double limitDeg, bool channel = false, double? raised = null,
                                   int? sweeps = null)
    {
        var p = new V3[points.Count];
        for (int i = 0; i < p.Length; i++) p[i] = points[i];
        int n = p.Length - 1;
        double maxDeg = Math.Max(0, double.IsFinite(limitDeg) ? limitDeg : 0);
        double S(V3 e) => (e - o).Dot(u);
        double gate = n >= 1 ? Gate(S(p[n])) : 0;
        double limDeg = maxDeg * gate;
        BendResult None() => new(p, Array.Empty<BendTurn>(), 0, 0, limDeg, maxDeg, gate, 0, 0, false);
        if (n < 1 || !(limDeg > 0)) return None();
        var p0 = p[0];
        var effK = new List<int> { n };
        var effW = new List<double> { 1 };
        if (channel)
            for (int k = 1; k < n; k++)
            {
                double w = Math.Max(0, Math.Min(1, 1 + S(p[k]) / NearM));
                if (w > 0) { effK.Add(k); effW.Add(w); }
            }
        double wsum = 0;
        foreach (double w in effW) wsum += w;
        V3 StepOf(V3[] q)
        {
            var w = V3.Zero;
            for (int i = 0; i < effK.Count; i++)
            {
                var e = q[effK[i]];
                V3 a = e - p0, b = (o + u * S(e)) - p0;
                double la = Len(a), lb = Len(b);
                if (la < 1e-9 || lb < 1e-9) continue;
                var c = a.Cross(b);
                double lc = Len(c);
                if (lc < 1e-12) continue;
                double ang = Math.Atan2(lc, a.Dot(b));
                w = w + c * ((ang / lc) * (effW[i] / wsum));
            }
            return w;
        }
        int rounds = sweeps ?? Sweeps;
        double lim = limDeg * Deg;
        double r = raised is { } rv ? Clamp01(rv) : 1;
        if (r >= 1 || n < 2)
        {
            // Every candidate is built from p, so one buffer serves all sweeps (the result keeps it).
            var t = new V3[p.Length];
            V3[] Turned(Quat q)
            {
                for (int k = 0; k < p.Length; k++) t[k] = k == 0 ? p[k] : p0 + QuatRotate(q, p[k] - p0);
                return t;
            }
            var d = Quat.Identity;
            var cur = p;
            for (int it = 0; it < rounds; it++)
            {
                var w = StepOf(cur);
                if (Len(w) < 1e-12) break;
                d = QuatMul(QuatOf(w), d);
                cur = Turned(d);
            }
            double want = QuatAngle(d);
            if (!(want > 1e-12)) return None();
            if (want > lim)
            {
                double sh = Math.Sqrt(Math.Max(0, 1 - d.W * d.W));
                V3 axis = sh > 1e-12 ? new V3(d.X, d.Y, d.Z) * ((d.W < 0 ? -1 : 1) / sh) : V3.Zero;
                d = QuatOf(axis * lim);
                cur = Turned(d);
            }
            double deg = QuatAngle(d) / Deg;
            return new BendResult(cur, new[] { new BendTurn(0, d) }, deg, want / Deg, limDeg, maxDeg, gate, deg, 0, want > lim + 1e-9);
        }
        var sh2 = Shares(n, r);
        // Every pose is built from p, so one buffer serves all sweeps (the result keeps it).
        var q = new V3[p.Length];
        V3[] Pose(V3 om)
        {
            Array.Copy(p, q, p.Length);
            for (int j = 0; j < n; j++)
            {
                var qj = QuatOf(om * sh2[j]);
                for (int k = j + 1; k <= n; k++) q[k] = q[j] + QuatRotate(qj, q[k] - q[j]);
            }
            return q;
        }
        double gain = 0;
        for (int i = 0; i < effK.Count; i++)
        {
            int k = effK[i];
            double rk = Len(p[k] - p0);
            if (rk < 1e-9) continue;
            double g = 0;
            for (int j = 0; j < k; j++) g += sh2[j] * Len(p[k] - p[j]);
            gain += (effW[i] / wsum) * (g / rk);
        }
        if (!(gain > 1e-6)) gain = 1;
        var omega = V3.Zero;
        var now = p;
        for (int it = 0; it < rounds; it++)
        {
            var w = StepOf(now);
            if (Len(w) < 1e-12) break;
            omega = RotVecOf(QuatMul(QuatOf(w * (1 / gain)), QuatOf(omega)));
            now = Pose(omega);
        }
        double wantAll = Len(omega);
        if (!(wantAll > 1e-12)) return None();
        if (wantAll > lim)
        {
            omega = omega * (lim / wantAll);
            now = Pose(omega);
        }
        double total = Len(omega);
        var turns = new List<BendTurn>(n);
        for (int j = 0; j < n; j++) if (sh2[j] > 0) turns.Add(new BendTurn(j, QuatOf(omega * sh2[j])));
        return new BendResult(now, turns.ToArray(), total / Deg, wantAll / Deg, limDeg, maxDeg, gate, (sh2[0] * total) / Deg,
                              ((1 - sh2[0]) * total) / Deg, wantAll > lim + 1e-9);
    }

    /// <summary><c>rootTurnQuat</c> (Ruling A158): pitch +α is a turn of −α about the side, yaw +β of −β about up;
    /// the yaw is applied after the pitch.</summary>
    public static Quat RootTurnQuat(BendFrame frame, RootAngle angle)
        => QuatMul(QuatOf(frame.Up * (-angle.YawDeg * Deg)), QuatOf(frame.Side * (-angle.PitchDeg * Deg)));

    /// <summary>The clamped angle <c>rootTurnOf</c> applies; null when there is none.</summary>
    public static Quat? RootTurn(int segments, BendFrame frame, RootAngle? angle)
    {
        if (angle is not { } ang || segments < 1) return null;
        static double Clamp(double v, double m) => double.IsFinite(v) ? Math.Max(-m, Math.Min(m, v)) : 0;
        double a = Clamp(ang.PitchDeg, RootPitchMaxDeg), b = Clamp(ang.YawDeg, RootYawMaxDeg);
        if (Math.Abs(a) + Math.Abs(b) < 1e-12) return null;
        return RootTurnQuat(frame, new RootAngle(a, b));
    }

    /// <summary><c>rootTurnOf</c>: the clip's root angle as one rigid world turn of the chain about its root, clamped
    /// to ±60° pitch and ±30° yaw; null without an angle or a chain.</summary>
    public static (Quat Q, V3[] Points)? RootTurnOf(IReadOnlyList<V3> points, BendFrame frame, RootAngle? angle)
    {
        if (RootTurn(points.Count - 1, frame, angle) is not { } q) return null;
        var p0 = points[0];
        var moved = new V3[points.Count];
        for (int k = 0; k < moved.Length; k++) moved[k] = k == 0 ? p0 : p0 + QuatRotate(q, points[k] - p0);
        return (q, moved);
    }

    /// <summary><c>bodyFrameOf</c>: side = right hip → left hip, up = hips → spine with its side share removed; null
    /// for a degenerate body.</summary>
    public static BendFrame? BodyFrameOf(V3 hips, V3 spine, V3 leftUpLeg, V3 rightUpLeg)
    {
        var sd = leftUpLeg - rightUpLeg;
        double ls = Len(sd);
        if (ls < 1e-6) return null;
        var side = sd * (1 / ls);
        var ur = spine - hips;
        var uo = ur - side * ur.Dot(side);
        double lu = Len(uo);
        if (lu < 1e-6) return null;
        return new BendFrame(side, uo * (1 / lu));
    }

    private static double? Num(JsonElement o, string key)
        => o.ValueKind == JsonValueKind.Object && o.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.Number
           && double.IsFinite(v.GetDouble()) ? v.GetDouble() : null;

    /// <summary><c>rootAngleOf</c>: the wire form <c>{pitch_deg, yaw_deg}</c>; anything else is 0.</summary>
    public static RootAngle RootAngleOf(JsonElement v) => new(Num(v, "pitch_deg") ?? 0, Num(v, "yaw_deg") ?? 0);

    /// <summary><c>bendLimitsOf</c>: the wire form <c>{raised: {total_deg}, resting: {total_deg}}</c>, completed from
    /// <paramref name="fallback"/> (default <see cref="DefaultLimits"/>).</summary>
    public static BendLimits LimitsOf(JsonElement v, BendLimits? fallback = null)
    {
        var d = fallback ?? DefaultLimits;
        double One(string state, double dflt)
            => v.ValueKind == JsonValueKind.Object && v.TryGetProperty(state, out var row) ? Num(row, "total_deg") ?? dflt : dflt;
        return new BendLimits(One("raised", d.RaisedTotalDeg), One("resting", d.RestingTotalDeg));
    }

    /// <summary>
    /// pairFit.ts <c>findContact</c>: which entering chain meets which target of the receiving figure. A point target
    /// (a hand) takes the first chain with segments whose op is a point-target op; <c>mouth</c> only the mouth
    /// channel, <c>channel</c> a declared one and never the mouth — the first chain (in order) a wanted channel
    /// accepts. Null for <c>none</c> or no match.
    /// </summary>
    public static (int Chain, string Channel)? FindContact<T>(IReadOnlyList<T> chains, IReadOnlyList<ChannelNow> channels,
        IReadOnlyList<TargetFrame> targets, string target = "channel") where T : IOpChain
    {
        if (target == "none") return null;
        if (ContactTarget.IsPointTarget(target))
        {
            bool has = false;
            for (int i = 0; i < targets.Count; i++) if (targets[i].Id == target) has = true;
            if (!has) return null;
            for (int ci = 0; ci < chains.Count; ci++)
                if (chains[ci].Segments > 0 && Has(ContactTarget.PointTargetOps, chains[ci].Op)) return (ci, target);
            return null;
        }
        bool mouth = target == "mouth";
        for (int ci = 0; ci < chains.Count; ci++)
        {
            ChannelNow? found = null;
            for (int i = 0; i < channels.Count && found is null; i++)
            {
                var x = channels[i];
                if ((x.Id == ContactTarget.MouthChannelId) == mouth && Has(x.Accepts, chains[ci].Op)) found = x;
            }
            if (found is not null && chains[ci].Segments > 0) return (ci, found.Id);
        }
        return null;
    }

    private static bool Has(IReadOnlyList<string> list, string value)
    {
        for (int i = 0; i < list.Count; i++) if (list[i] == value) return true;
        return false;
    }

    /// <summary>pairFit.ts <c>contactSampleOf</c> (pivot left out): the chain's points, the target's opening and its
    /// axis normalised — a hand's flipped to run along the shaft (<see cref="ContactTarget.OrientAlong"/>).</summary>
    public static ContactSample? SampleOf<T>(IReadOnlyList<T> chains, IReadOnlyList<ChannelNow> channels,
        IReadOnlyList<TargetFrame> targets, (int Chain, string Channel) hit) where T : IOpChain
    {
        if (hit.Chain < 0 || hit.Chain >= chains.Count) return null;
        var chain = chains[hit.Chain];
        bool point = ContactTarget.IsPointTarget(hit.Channel);
        V3 o = default, u = default;
        bool found = false;
        if (point)
        {
            for (int i = 0; i < targets.Count && !found; i++) if (targets[i].Id == hit.Channel) { o = targets[i].O; u = targets[i].U; found = true; }
        }
        else
        {
            for (int i = 0; i < channels.Count && !found; i++) if (channels[i].Id == hit.Channel) { o = channels[i].O; u = channels[i].U; found = true; }
        }
        if (chain.Segments <= 0 || !found) return null;
        double l = Len(u);
        if (l == 0) l = 1;
        var pts = new V3[chain.Segments + 1];
        for (int i = 0; i < pts.Length; i++) pts[i] = chain.Point(i);
        V3 tip = pts[^1], root = pts[0];
        return new ContactSample(tip, root, o, ContactTarget.OrientAlong(hit.Channel, u * (1 / l), tip, root), pts, chain.Raised, !point);
    }

    /// <summary>pairFit.ts <c>bendSample</c>: the bend of a sampled chain under the clip's limits at its raised
    /// fraction; null without a chain.</summary>
    public static BendResult? BendOf(ContactSample s, BendLimits limits)
    {
        if (s.Chain.Length < 2) return null;
        return Solve(s.Chain, s.O, s.U, LimitAt(limits, s.Raised), s.Channel, s.Raised);
    }
}
