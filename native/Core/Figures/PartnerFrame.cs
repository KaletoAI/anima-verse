using System;
using System.Collections.Generic;

namespace AnimaNative.Figures;

/// <summary>A bounding sphere (partnerContact.ts <c>Sphere</c>).</summary>
public readonly record struct Sphere(V3 C, double R);

/// <summary>
/// One partner as a reader sees it this frame (partnerContact.ts <c>PartnerSnapshot</c>): its capsules and channels
/// in the frame they were taken in and the running pair interaction. The object is reused from frame to frame; after
/// filling <see cref="Capsules"/> its owner calls <see cref="Seal"/>, which makes the per-consumer lists
/// (<c>snapshotPartnerLists</c>).
/// </summary>
public sealed class PartnerSnapshot
{
    public string Name = "";
    /// <summary>Every bound capsule, payload order.</summary>
    public readonly List<PartnerCapsule> Capsules = new();
    /// <summary>What the two consumers take of <see cref="Capsules"/> (<see cref="PartnerContact.Takes"/>), with the
    /// contact keys; valid after <see cref="Seal"/>.</summary>
    public readonly PartnerList Hair = new(), Extension = new();
    private readonly Dictionary<string, string> _keys = new(StringComparer.Ordinal);
    private string _keysOf = "";

    /// <summary><c>snapshotPartnerLists</c>: the per-consumer lists of this frame's capsules. The key strings are kept
    /// while the name stays, so a frame allocates none.</summary>
    public void Seal()
    {
        if (_keysOf != Name) { _keys.Clear(); _keysOf = Name; }
        Hair.Clear();
        Extension.Clear();
        bool outer = false;
        for (int i = 0; i < Capsules.Count && !outer; i++) outer = Capsules[i].Region == "outer_trunk";
        for (int i = 0; i < Capsules.Count; i++)
        {
            var c = Capsules[i];
            if (!_keys.TryGetValue(c.Id, out var key)) _keys[c.Id] = key = Name + ":" + c.Id;
            if (PartnerContact.Takes(true, c.Region, outer)) { Hair.Keys.Add(key); Hair.Nows.Add(c.Now); }
            if (PartnerContact.Takes(false, c.Region, outer)) { Extension.Keys.Add(key); Extension.Nows.Add(c.Now); }
        }
    }
    /// <summary>The channels, copied from the partner's binding once per frame (the binding replaces its entries on
    /// every update, so the copies keep their frame).</summary>
    public readonly List<ChannelNow> Channels = new();
    public PartnerInteraction? Interaction;
}

/// <summary>One figure of the frame plan (partnerFrame.ts <c>FrameFigure</c>): its root, its bind-pose radius about
/// it, whether it reads partners, its longest chain lever, the members of its running interaction, and its body /
/// reach spheres (asked lazily, at most once each).</summary>
public sealed class FrameFigure
{
    public string Name = "";
    public V3 Root;
    public double BindRadius;
    public bool Reader;
    public double Lever;
    public IReadOnlyCollection<string> Members = Array.Empty<string>();
    public Func<Sphere?> Body = () => null;
    public Func<Sphere?> Reach = () => null;
}

/// <summary>
/// Who reads whom this frame — packages/scene-render/src/partnerFrame.ts <c>planPartnerFrame</c> and the spheres and
/// selection of partnerContact.ts. Godot-free. Vectors: shared/test-vectors/channel_rules.json.
/// </summary>
public static class PartnerFrame
{
    /// <summary>partnerContact.ts <c>PARTNER_MAX</c>.</summary>
    public const int PartnerMax = 4;
    /// <summary>partnerContact.ts <c>PARTNER_PREFILTER_SLACK_M</c>.</summary>
    public const double PrefilterSlackM = 1.0;

    private static double Distance(V3 p, V3 q)
    {
        double x = p.X - q.X, y = p.Y - q.Y, z = p.Z - q.Z;
        return Math.Sqrt(x * x + y * y + z * z);
    }

    /// <summary><c>bodySphere</c>: centre = the mean of every capsule end, radius = the farthest end + its radius;
    /// null without capsules.</summary>
    public static Sphere? BodySphere(IReadOnlyList<CapsuleNow> capsules)
    {
        if (capsules.Count == 0) return null;
        double x = 0, y = 0, z = 0;
        for (int i = 0; i < capsules.Count; i++)
        {
            var cap = capsules[i];
            x += cap.A.X + cap.B.X; y += cap.A.Y + cap.B.Y; z += cap.A.Z + cap.B.Z;
        }
        int n = 2 * capsules.Count;
        var c = new V3(x / n, y / n, z / n);
        double r = 0;
        for (int i = 0; i < capsules.Count; i++)
            r = Math.Max(r, Math.Max(Distance(capsules[i].A, c), Distance(capsules[i].B, c)) + capsules[i].R);
        return new Sphere(c, r);
    }

    /// <summary><c>reachSphere</c>: the body sphere grown by the longest lever, and out to every hair sphere.</summary>
    public static Sphere ReachSphere(Sphere body, double lever, IReadOnlyList<Sphere>? hair = null)
    {
        double r = body.R + Math.Max(0, lever);
        if (hair is not null) for (int i = 0; i < hair.Count; i++) r = Math.Max(r, Distance(hair[i].C, body.C) + hair[i].R);
        return new Sphere(body.C, r);
    }

    /// <summary><c>selectPartners</c>: the candidates whose body sphere touches the reach sphere — members of the
    /// reader's interaction first, then by gap, then in the candidates' order — at most <paramref name="max"/>.</summary>
    public static List<string> SelectPartners(Sphere reach, IReadOnlyCollection<string> members,
        IReadOnlyList<(string Name, Sphere Body)> candidates, int max = PartnerMax)
    {
        var near = new List<(string Name, bool Member, double Gap, int Order)>();
        for (int order = 0; order < candidates.Count; order++)
        {
            var cand = candidates[order];
            double gap = Distance(cand.Body.C, reach.C) - reach.R - cand.Body.R;
            if (gap <= 0) near.Add((cand.Name, Has(members, cand.Name), gap, order));
        }
        near.Sort((p, q) => p.Member != q.Member ? (p.Member ? -1 : 1) : p.Gap != q.Gap ? p.Gap.CompareTo(q.Gap) : p.Order.CompareTo(q.Order));
        var list = new List<string>();
        for (int i = 0; i < near.Count && i < Math.Max(0, max); i++) list.Add(near[i].Name);
        return list;
    }

    private static bool Has(IReadOnlyCollection<string> members, string name)
    {
        foreach (var m in members) if (m == name) return true;
        return false;
    }

    /// <summary>
    /// <c>planPartnerFrame</c>: per reader the names of the partners it reads this frame. A partner must pass the
    /// cheap prefilter on the roots (bind radii + the reader's lever + the slack); only then is the reader's reach
    /// sphere asked for (once) and each such partner's body sphere (once per frame over all readers). A reader with
    /// nobody near, or without a reach sphere, reads nobody; a non-reader has no entry.
    /// </summary>
    public static List<(string Reader, List<string> Partners)> Plan(IReadOnlyList<FrameFigure> figures, int max = PartnerMax)
    {
        var plan = new List<(string, List<string>)>();
        var bodies = new Dictionary<FrameFigure, Sphere?>();
        Sphere? BodyOf(FrameFigure f)
        {
            if (!bodies.TryGetValue(f, out var b)) bodies[f] = b = f.Body();
            return b;
        }
        foreach (var reader in figures)
        {
            if (!reader.Reader) continue;
            var near = new List<FrameFigure>();
            foreach (var p in figures)
                if (!ReferenceEquals(p, reader) && p.Name != reader.Name
                    && Distance(reader.Root, p.Root) <= reader.BindRadius + reader.Lever + p.BindRadius + PrefilterSlackM) near.Add(p);
            Sphere? reach = near.Count > 0 ? reader.Reach() : null;
            var names = new List<string>();
            if (reach is { } rs)
            {
                var candidates = new List<(string, Sphere)>();
                foreach (var p in near) if (BodyOf(p) is { } body) candidates.Add((p.Name, body));
                if (candidates.Count > 0) names = SelectPartners(rs, reader.Members, candidates, max);
            }
            Set(plan, reader.Name, names);
        }
        return plan;
    }

    /// <summary>The TypeScript plan is a Map: a second reader of the same name replaces the first one's entry in place.</summary>
    private static void Set(List<(string Reader, List<string> Partners)> plan, string name, List<string> partners)
    {
        int at = plan.FindIndex(e => e.Reader == name);
        if (at < 0) plan.Add((name, partners)); else plan[at] = (name, partners);
    }
}
