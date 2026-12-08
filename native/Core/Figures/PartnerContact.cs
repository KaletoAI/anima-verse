using System;
using System.Collections.Generic;

namespace AnimaNative.Figures;

/// <summary>One partner capsule as a snapshot holds it (partnerContact.ts <c>PartnerCapsule</c>): payload id, region
/// and the world capsule of the frame the snapshot was taken in.</summary>
public readonly record struct PartnerCapsule(string Id, string Region, CapsuleNow Now);

/// <summary>One consumer's partner capsules (partnerContact.ts <c>PartnerList</c>), partner order then payload order:
/// the contact keys (<c>"&lt;partner&gt;:&lt;capsule id&gt;"</c>) and the world capsules. Reused from frame to frame.</summary>
public sealed class PartnerList
{
    public readonly List<string> Keys = new();
    public readonly List<CapsuleNow> Nows = new();
    public int N => Keys.Count;
    public void Clear() { Keys.Clear(); Nows.Clear(); }
}

/// <summary>[own, partner] depth of a tip after a turn — the function <see cref="PartnerContact.ContactAnglePair{T}"/>
/// searches (a struct, so the search allocates nothing).</summary>
public interface IPairDepth
{
    (double Own, double Partner) At(double angle);
}

/// <summary>
/// Partner contact, the pure rules — packages/scene-render/src/partnerContact.ts: which of a partner's capsules each
/// consumer takes, the per-chain broad phase, the combined own + partner contact search and the release rate. (The
/// spheres and the selection of that file are <see cref="PartnerFrame"/>.) The shared cull of the TypeScript
/// (<c>cullPartnerList</c>) is an optimisation that by its own contract keeps the capsules <c>chainPartners</c> keeps
/// from the whole pool; here every chain reads the whole pool. Distances use <c>Math.Sqrt</c> where the TypeScript
/// uses <c>Math.hypot</c> (README "Hair chains", accepted deviation). Godot-free. Vectors:
/// shared/test-vectors/channel_rules.json.
/// </summary>
public static class PartnerContact
{
    /// <summary><c>PARTNER_COLLIDE_MAX</c>: partner capsules in the GPU hair push's block and the strand hair's step list.</summary>
    public const int PartnerCollideMax = 8;
    /// <summary><c>PARTNER_PUSH_MAX_M</c>: the GPU hair push fades a partner push deeper than this out (D7).</summary>
    public const double PartnerPushMaxM = 0.04;
    /// <summary><c>PARTNER_HYST_M</c>: a partner capsule that pushed a tip last frame tests with r + this (metres).</summary>
    public const double HystM = 0.0015;
    /// <summary><c>PARTNER_RELEASE_DEG_S</c>: the applied partner contact angle falls by at most this per second.</summary>
    public const double ReleaseDegS = 90;
    /// <summary><c>CONTACT_SLACK</c>: a depth below this counts as outside.</summary>
    public const double ContactSlack = 1e-6;

    /// <summary><c>segmentDistance</c>: from p to the segment a→b (a == b: to the point).</summary>
    public static double SegmentDistance(V3 p, V3 a, V3 b)
    {
        double abx = b.X - a.X, aby = b.Y - a.Y, abz = b.Z - a.Z;
        double apx = p.X - a.X, apy = p.Y - a.Y, apz = p.Z - a.Z;
        double len2 = abx * abx + aby * aby + abz * abz;
        double t = len2 > 1e-12 ? Math.Min(1, Math.Max(0, (apx * abx + apy * aby + apz * abz) / len2)) : 0;
        double dx = apx - abx * t, dy = apy - aby * t, dz = apz - abz * t;
        return Math.Sqrt(dx * dx + dy * dy + dz * dz);
    }

    /// <summary>
    /// <c>partnerCapsules</c>: does a consumer take a capsule of <paramref name="region"/>? <c>hair</c> takes every
    /// region, <c>extension</c> every one except <see cref="Collision.HairOnlyRegions"/>; both drop <c>torso</c> when
    /// the set has <c>outer_trunk</c> (<paramref name="outer"/>).
    /// </summary>
    public static bool Takes(bool hair, string region, bool outer)
    {
        if (outer && region == "torso") return false;
        return hair || Array.IndexOf(Collision.HairOnlyRegions, region) < 0;
    }

    /// <summary><c>partnerCapsules</c> over a list (payload order kept).</summary>
    public static List<T> PartnerCapsules<T>(bool hair, IReadOnlyList<T> bound, Func<T, string> region)
    {
        bool outer = false;
        for (int i = 0; i < bound.Count && !outer; i++) outer = region(bound[i]) == "outer_trunk";
        var kept = new List<T>();
        for (int i = 0; i < bound.Count; i++) if (Takes(hair, region(bound[i]), outer)) kept.Add(bound[i]);
        return kept;
    }

    /// <summary><c>broadPhase</c>: the indices of the capsules whose segment comes within lever + r of the joint.</summary>
    public static List<int> BroadPhase(V3 joint, double lever, IReadOnlyList<CapsuleNow> capsules)
    {
        var kept = new List<int>();
        for (int i = 0; i < capsules.Count; i++)
            if (SegmentDistance(joint, capsules[i].A, capsules[i].B) <= lever + capsules[i].R) kept.Add(i);
        return kept;
    }

    /// <summary><c>nearestCapsules</c>: the <paramref name="max"/> capsules nearest to the sphere's centre (segment
    /// distance − r, ties the input order), nearest first.</summary>
    public static List<int> NearestCapsules(Sphere sphere, IReadOnlyList<CapsuleNow> capsules, int max)
    {
        var order = new List<int>(capsules.Count);
        var dist = new double[capsules.Count];
        for (int i = 0; i < capsules.Count; i++) { order.Add(i); dist[i] = SegmentDistance(sphere.C, capsules[i].A, capsules[i].B) - capsules[i].R; }
        order.Sort((p, q) => dist[p] != dist[q] ? dist[p].CompareTo(dist[q]) : p.CompareTo(q));
        if (order.Count > Math.Max(0, max)) order.RemoveRange(Math.Max(0, max), order.Count - Math.Max(0, max));
        return order;
    }

    /// <summary>
    /// <c>chainPartners</c>: one chain's partner capsules — the indices into <paramref name="list"/> that
    /// <see cref="BroadPhase"/> keeps; beyond <paramref name="max"/> the nearest ones (<see cref="NearestCapsules"/>
    /// order), handed back in list order. Writes <paramref name="into"/> (<paramref name="dist"/> is scratch) and
    /// returns the count. Allocates nothing.
    /// </summary>
    public static int ChainPartners(PartnerList list, V3 joint, double lever, int max, List<int> into, List<double> dist)
    {
        into.Clear();
        dist.Clear();
        for (int i = 0; i < list.N; i++)
        {
            var c = list.Nows[i];
            double d = SegmentDistance(joint, c.A, c.B);
            if (d <= lever + c.R) { into.Add(i); dist.Add(d - c.R); }
        }
        int cap = Math.Max(0, max), n = into.Count;
        if (n <= cap) return n;
        // Nearest first, stable (equal distances keep the list order), then the survivors back in list order.
        for (int k = 1; k < n; k++)
        {
            int i = into[k];
            double d = dist[k];
            int j = k - 1;
            for (; j >= 0 && dist[j] > d; j--) { into[j + 1] = into[j]; dist[j + 1] = dist[j]; }
            into[j + 1] = i; dist[j + 1] = d;
        }
        for (int k = 1; k < cap; k++)
        {
            int i = into[k];
            int j = k - 1;
            for (; j >= 0 && into[j] > i; j--) into[j + 1] = into[j];
            into[j + 1] = i;
        }
        into.RemoveRange(cap, n - cap);
        return cap;
    }

    /// <summary><c>fillPartnerList</c>: a reader's pool for a consumer — every partner's list in partner order.</summary>
    public static void Fill(PartnerList into, bool hair, IReadOnlyList<PartnerSnapshot>? partners)
    {
        into.Clear();
        if (partners is null) return;
        for (int p = 0; p < partners.Count; p++)
        {
            var list = hair ? partners[p].Hair : partners[p].Extension;
            for (int i = 0; i < list.N; i++) { into.Keys.Add(list.Keys[i]); into.Nows.Add(list.Nows[i]); }
        }
    }

    /// <summary><c>better</c>: is p strictly better than q — less own depth, then less partner depth.</summary>
    private static bool Better((double Own, double Partner) p, (double Own, double Partner) q)
    {
        double po = p.Own < ContactSlack ? 0 : p.Own, qo = q.Own < ContactSlack ? 0 : q.Own;
        if (po != qo) return po < qo;
        double pp = p.Partner < ContactSlack ? 0 : p.Partner, qp = q.Partner < ContactSlack ? 0 : q.Partner;
        return pp < qp;
    }

    private static bool OutsideBoth((double Own, double Partner) d) => d.Own < ContactSlack && d.Partner < ContactSlack;

    /// <summary>
    /// <c>contactAnglePair</c>: the turn in (0, limit] for a tip against its own AND its partners' capsules in ONE
    /// search — the smallest angle outside both (a 12-step scan refined by 14 bisections); otherwise the angle with
    /// the smallest own depth, ties broken by the partner depth (a ternary search around the best scan sample); null
    /// when that is no better than 0, and when the tip is outside both at 0.
    /// </summary>
    public static double? ContactAnglePair<T>(ref T depthAt, (double Own, double Partner) depth0, double limit) where T : IPairDepth
    {
        if (!(limit > 0) || OutsideBoth(depth0)) return null;
        double step = limit / Collision.ContactScan;
        double inside = 0, outside = -1, best = 0;
        var bestDepth = depth0;
        for (int k = 1; k <= Collision.ContactScan; k++)
        {
            var depth = depthAt.At(k * step);
            if (OutsideBoth(depth)) { outside = k * step; break; }
            inside = k * step;
            if (Better(depth, bestDepth)) { best = k * step; bestDepth = depth; }
        }
        if (outside > 0)
        {
            for (int i = 0; i < Collision.ContactRefine; i++)
            {
                double mid = (inside + outside) / 2;
                if (OutsideBoth(depthAt.At(mid))) outside = mid; else inside = mid;
            }
            return outside;
        }
        double lo = Math.Max(0, best - step), hi = Math.Min(limit, best + step);
        for (int i = 0; i < Collision.ContactRefine; i++)
        {
            double m1 = lo + (hi - lo) / 3, m2 = hi - (hi - lo) / 3;
            var d2 = depthAt.At(m2);
            var d1 = depthAt.At(m1);
            if (!Better(d2, d1)) hi = m2; else lo = m1;
        }
        double angle = (lo + hi) / 2;
        var at = depthAt.At(angle);
        if (!Better(at, depth0)) return null;
        if (OutsideBoth(at))
        {
            // An outside window the scan stepped over: its near edge, by bisection from below.
            double below = Math.Max(0, best - step);
            for (int i = 0; i < Collision.ContactRefine; i++)
            {
                double mid = (below + angle) / 2;
                if (OutsideBoth(depthAt.At(mid))) angle = mid; else below = mid;
            }
        }
        return angle;
    }

    /// <summary><c>releasedAngle</c>: engaging is immediate, releasing falls by at most
    /// <see cref="ReleaseDegS"/> per second — max(want, prev − rate · dt, 0). Degrees.</summary>
    public static double ReleasedAngle(double prevDeg, double wantDeg, double dt)
        => Math.Max(wantDeg, Math.Max(prevDeg - ReleaseDegS * Math.Max(0, dt), 0));
}
