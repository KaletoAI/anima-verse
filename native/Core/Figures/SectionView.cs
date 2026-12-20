using System;
using System.Collections.Generic;
using AnimaNative.Hud;

namespace AnimaNative.Figures;

/// <summary>A point of the section drawing in metres: X along the channel axis (0 = the opening, + = inwards), Y across it.</summary>
public readonly record struct S2(double X, double Y)
{
    public static S2 operator +(S2 a, S2 b) => new(a.X + b.X, a.Y + b.Y);
    public static S2 operator -(S2 a, S2 b) => new(a.X - b.X, a.Y - b.Y);
    public static S2 operator *(S2 a, double s) => new(a.X * s, a.Y * s);
    public double Length() => Math.Sqrt(X * X + Y * Y);
}

/// <summary>
/// What the section view is drawn from, all read from the running scene this frame (world metres): the receiving
/// figure's channel (opening, unit axis inwards, depth, declared radius, id), the part chain's segments with their
/// core radii r_c (root → tip; the links' capsule fit, which matches the mesh) and its op, the engagement weight (0..1; 0 while not engaged) and the receiving body's
/// directions the art may face (null when the bones are missing).
/// </summary>
public sealed record SectionInput(
    string ChannelId,
    V3 Opening,
    V3 Axis,
    double Depth,
    double Radius,
    string PartOp,
    IReadOnlyList<(V3 A, V3 B, double R)> Segments,
    double Engagement,
    bool Engaged,
    V3? BodyUp = null,
    V3? BodyFront = null,
    V3? HeadUp = null);

/// <summary>Which pass a shape belongs to: the channel below the part, the part, the channel above the part.</summary>
public enum SectionLayerGroup { ChannelUnder = 0, Part = 1, ChannelOver = 2 }

/// <summary>One finished shape of the drawing, in metres of the section plane: a filled polygon (per-point colours) or a line.</summary>
public sealed class SectionShape
{
    public readonly List<S2> Points = new();
    /// <summary>Per point (filled) or one entry (a line).</summary>
    public readonly List<SectionColor> Colors = new();
    public bool Filled;
    public bool Closed;
    public double Width;
    public SectionLayerGroup Group;
}

/// <summary>The finished drawing of one frame plus the numbers the window shows.</summary>
public sealed class SectionScene
{
    public readonly List<SectionShape> Shapes = new();
    public string ChannelId = "", PartOp = "";
    public bool ChannelArt, PartArt, Engaged;
    /// <summary>How deep the part's tip is, as a share of the channel depth (0..1; 0 while not engaged).</summary>
    public double DepthShare;
    /// <summary>The largest opened half-width over the channel / its rest half-width (≥ 1).</summary>
    public double StretchMax = 1.0;
    /// <summary>The part's largest half-width / the channel's rest half-width (what the part asks of the channel).</summary>
    public double PartToRest;
    /// <summary>Not engaged: the real distance of the tip from the opening (metres); 0 engaged.</summary>
    public double GapM;
    /// <summary>Not engaged and too far to show: the part was drawn closer than it is.</summary>
    public bool GapClamped;
    public double PartLengthM, PartRadiusMaxM, RestRadiusM, DepthM;
    /// <summary>The part's tip (capsule end) in the drawing.</summary>
    public S2 Tip;
    /// <summary>The area the view frames (metres): the channel and the part near it.</summary>
    public double MinX, MinY, MaxX, MaxY;
}

/// <summary>The view of the drawing: the metre point shown at the picture's centre and the pixels per metre.</summary>
public readonly record struct SectionViewBox(double CenterX, double CenterY, double Scale);

/// <summary>
/// The part chain stretched along its centreline in the section plane: 3D arc length from the root, the projected 2D
/// position, the radius at each joint (the mean of the two links' radii, the root and the tip link's own), and the
/// capsule cap (the tip link's radius beyond its end). Art coordinates map onto it: x along (fraction of the drawn
/// length, tip radii back from the tip, root radii from the root), v in multiples of the local radius.
/// </summary>
public sealed class SectionPart
{
    private readonly List<double> _arc = new();
    private readonly List<S2> _pos = new();
    private readonly List<double> _r = new();

    public double Length => _arc[^1];
    public double RootRadius => _r[0];
    public double TipRadius => _r[^1];
    public double MaxRadius { get; }
    public int Count => _pos.Count;
    public S2 Point(int i) => _pos[i];

    private SectionPart(List<double> arc, List<S2> pos, List<double> r)
    {
        _arc = arc; _pos = pos; _r = r;
        double m = 0;
        foreach (double x in r) m = Math.Max(m, x);
        MaxRadius = m;
    }

    /// <summary>From segments (root → tip) and a projection into the plane; null when the chain has no length.</summary>
    public static SectionPart? Of(IReadOnlyList<(V3 A, V3 B, double R)> segments, Func<V3, S2> project)
    {
        if (segments is null || segments.Count == 0) return null;
        // One radius for the whole part: the median of the links' radii (a root link that also holds the base around the
        // joint, or a thinner last link, does not make the drawn part a cone).
        double rDrawn = DrawnRadius(segments);
        var pts3 = new List<V3>();
        var radii = new List<double>();
        for (int i = 0; i < segments.Count; i++)
        {
            pts3.Add(segments[i].A);
            radii.Add(rDrawn);
        }
        pts3.Add(segments[^1].B);
        double rTip = rDrawn;
        radii.Add(rTip);
        V3 last = segments[^1].B - segments[^1].A;
        double lastLen = last.Length();
        if (!(lastLen > 1e-9)) return null;
        pts3.Add(segments[^1].B + last * (rTip / lastLen));
        radii.Add(rTip);
        var arc = new List<double> { 0 };
        for (int i = 1; i < pts3.Count; i++) arc.Add(arc[^1] + (pts3[i] - pts3[i - 1]).Length());
        if (!(arc[^1] > 1e-6) || !double.IsFinite(arc[^1])) return null;
        var pos = new List<S2>(pts3.Count);
        foreach (var p in pts3) pos.Add(project(p));
        return new SectionPart(arc, pos, radii);
    }

    /// <summary>The drawn radius of the part: the median of the segments' radii (the mean of the middle two for an even count).</summary>
    public static double DrawnRadius(IReadOnlyList<(V3 A, V3 B, double R)> segments)
    {
        var r = new List<double>(segments.Count);
        foreach (var s in segments) r.Add(Math.Max(0, s.R));
        if (r.Count == 0) return 0;
        r.Sort();
        int n = r.Count;
        return n % 2 == 1 ? r[n / 2] : 0.5 * (r[n / 2 - 1] + r[n / 2]);
    }

    /// <summary>Move the whole drawn part by <paramref name="d"/>.</summary>
    public void Shift(S2 d)
    {
        for (int i = 0; i < _pos.Count; i++) _pos[i] += d;
    }

    /// <summary>The arc length (metres from the root) of an art x in unit <paramref name="along"/>.</summary>
    public double ArcOf(double x, SectionAlong along) => along switch
    {
        SectionAlong.Tip => Length - x * TipRadius,
        SectionAlong.Root => x * RootRadius,
        _ => x * Length,
    };

    /// <summary>The radius at arc length <paramref name="arc"/> (linear between joints, held beyond the ends).</summary>
    public double RadiusAt(double arc)
    {
        if (arc <= 0) return _r[0];
        for (int i = 1; i < _arc.Count; i++)
            if (arc <= _arc[i])
            {
                double span = _arc[i] - _arc[i - 1];
                return span > 0 ? _r[i - 1] + (_r[i] - _r[i - 1]) * (arc - _arc[i - 1]) / span : _r[i];
            }
        return _r[^1];
    }

    /// <summary>The centreline point at arc length <paramref name="arc"/> (straight on beyond either end).</summary>
    public S2 PositionAt(double arc)
    {
        int n = _arc.Count;
        if (arc <= 0) return _pos[0] + Dir(0, 1) * arc;
        for (int i = 1; i < n; i++)
            if (arc <= _arc[i])
            {
                double span = _arc[i] - _arc[i - 1];
                double t = span > 0 ? (arc - _arc[i - 1]) / span : 1;
                return _pos[i - 1] + (_pos[i] - _pos[i - 1]) * t;
            }
        return _pos[n - 1] + Dir(n - 2, n - 1) * (arc - _arc[n - 1]);
    }

    private S2 Dir(int a, int b)
    {
        var d = _pos[b] - _pos[a];
        double l = d.Length();
        double span = _arc[b] - _arc[a];
        // Projected direction scaled by the share of the 3D length the plane holds (so going on beyond an end keeps
        // the same foreshortening as the link).
        return l > 1e-12 && span > 1e-12 ? d * (1.0 / span) : new S2(1, 0);
    }

    /// <summary>The unit tangent at arc length <paramref name="arc"/>, smoothed over half the local radius each way.</summary>
    public S2 TangentAt(double arc)
    {
        double h = Math.Max(1e-4, 0.5 * RadiusAt(arc));
        var d = PositionAt(arc + h) - PositionAt(arc - h);
        double l = d.Length();
        return l > 1e-12 ? d * (1.0 / l) : new S2(1, 0);
    }

    /// <summary>An art point (x in <paramref name="along"/>, v in local radii) in the drawing.</summary>
    public S2 Map(double x, double v, SectionAlong along) => MapArc(ArcOf(x, along), v);

    /// <summary>The point <paramref name="v"/> local radii across the centreline at arc length <paramref name="arc"/>.</summary>
    public S2 MapArc(double arc, double v)
    {
        var t = TangentAt(arc);
        return PositionAt(arc) + new S2(-t.Y, t.X) * (v * RadiusAt(arc));
    }
}

/// <summary>
/// The section view's drawing, pure geometry (Godot-free): a schematic lengthwise section through a channel and the part
/// in it, in a 2D frame on the channel axis — X = depth along the axis (0 at the opening), Y across it toward the body
/// direction the art faces. Every measure comes from <see cref="SectionInput"/>: the part's length, bend and radii from
/// its segments (so a bigger part draws bigger), the channel's depth and rest half-width from its declaration. The
/// channel opens where the part is: <see cref="LumenHalfWidth"/> widens the lumen to the part's outline with a soft
/// rise before and after the tip and closes back to rest behind it; <see cref="WallRadius"/> keeps the wall's
/// cross-section area, so a stretched wall gets thinner.
/// </summary>
public static class SectionView
{
    /// <summary>How fast an engaged part turns onto the channel axis: the share of the turn is min(1, gain · engagement).</summary>
    public const double AlignGain = 3.0;
    /// <summary>The time constant (seconds) of the eased pan and zoom.</summary>
    public const double EaseTimeS = 0.15;
    /// <summary>The kernel half-width of the opening, in multiples of max(rest half-width, part half-width).</summary>
    public const double KernelWidth = 1.5;
    /// <summary>Not engaged: a tip farther from the opening than max(this share of the part length, 4 rest radii) is drawn there.</summary>
    public const double MaxGapShare = 0.5;
    /// <summary>Stations the part is sampled at for the opening.</summary>
    public const int Stations = 64;
    /// <summary>The smallest framed extent (metres), so a tiny scene is not blown up.</summary>
    public const double MinFocusM = 0.04;
    private const double MinUpShare = 0.25;

    /// <summary>The share of the way <see cref="EaseView"/> goes in <paramref name="dtS"/> seconds: 1 − e^(−dt / <see cref="EaseTimeS"/>).</summary>
    public static double EaseShare(double dtS)
        => double.IsFinite(dtS) && dtS > 0.0 ? 1.0 - Math.Exp(-dtS / EaseTimeS) : 0.0;

    /// <summary>The stretch of the wall: opened half-width / rest half-width.</summary>
    public static double Stretch(double halfWidth, double rest) => rest > 0 ? halfWidth / rest : 1.0;

    /// <summary>
    /// The radius a wall point at <paramref name="v"/> rest radii ends at when the lumen is opened to
    /// <paramref name="halfWidth"/>: inside the lumen (v ≤ 1) it scales with the opening, v·h; in the wall (v &gt; 1) the
    /// ring between the lumen and the point keeps its area, π(r² − h²) = π(v² − 1)·rest², so r = √(h² + (v² − 1)·rest²).
    /// </summary>
    public static double WallRadius(double v, double rest, double halfWidth)
    {
        if (v <= 1.0) return v * halfWidth;
        return Math.Sqrt(halfWidth * halfWidth + (v * v - 1.0) * rest * rest);
    }

    /// <summary>
    /// A fold of the wall smoothed out by the stretch: its distance from the lumen (|v| − 1) shrinks by 1 / stretch²
    /// (a wall stretched to twice its rest width keeps a quarter of its folds); points inside the lumen stay.
    /// </summary>
    public static double FlattenV(double v, double stretch)
        => v <= 1.0 ? v : 1.0 + (v - 1.0) / Math.Max(1.0, stretch * stretch);

    /// <summary>The raised-cosine kernel: 1 at 0, 0 from |d| ≥ 1.</summary>
    public static double Kernel(double d)
    {
        double a = Math.Abs(d);
        return a >= 1.0 ? 0.0 : 0.5 * (1.0 + Math.Cos(Math.PI * a));
    }

    /// <summary>
    /// The lumen half-width at depth <paramref name="a"/>: rest + w · max over the part stations j of
    /// max(0, hw_j − rest) · K((a − a_j) / L), L = <see cref="KernelWidth"/> · max(rest, the largest hw). Only stations
    /// at or past one rest radius in front of the opening count; between two neighbouring stations the part's outline
    /// (linear between them) counts with the kernel's full weight.
    /// </summary>
    public static double LumenHalfWidth(double a, double rest, IReadOnlyList<(double A, double Y, double Hw)> stations, double engagement)
    {
        if (!(engagement > 0) || stations.Count == 0) return rest;
        double kernel = KernelOf(rest, stations);
        double best = 0;
        foreach (var s in stations)
        {
            if (s.A < -rest) continue;
            double e = s.Hw - rest;
            if (e > 0) best = Math.Max(best, e * Kernel((a - s.A) / kernel));
        }
        // Between two stations the part's outline itself (linear): where the part is, the lumen is exactly as wide as it,
        // not a sampling step narrower.
        for (int i = 0; i + 1 < stations.Count; i++)
        {
            var p = stations[i];
            var q = stations[i + 1];
            if (p.A < -rest && q.A < -rest) continue;
            double lo = Math.Min(p.A, q.A), hi = Math.Max(p.A, q.A);
            if (a < lo || a > hi || !(hi - lo > 1e-12)) continue;
            double hw = p.Hw + (q.Hw - p.Hw) * (a - p.A) / (q.A - p.A);
            best = Math.Max(best, hw - rest);
        }
        return rest + Math.Min(1.0, engagement) * best;
    }

    /// <summary>How strongly the part straightens the channel at depth <paramref name="a"/> (0..1): only its stations inside
    /// the channel (a ≥ 0) bend the centreline; the part outside never drags the opening along.</summary>
    public static double Follow(double a, double rest, IReadOnlyList<(double A, double Y, double Hw)> stations, double engagement)
    {
        if (!(engagement > 0) || stations.Count == 0) return 0;
        double kernel = KernelOf(rest, stations);
        double best = 0;
        foreach (var s in stations)
            if (s.A >= 0) best = Math.Max(best, Kernel((a - s.A) / kernel));
        return Math.Min(1.0, engagement) * best;
    }

    private static double KernelOf(double rest, IReadOnlyList<(double A, double Y, double Hw)> stations)
    {
        double hw = rest;
        foreach (var s in stations) hw = Math.Max(hw, s.Hw);
        return KernelWidth * hw;
    }

    /// <summary>The part centreline's Y at depth <paramref name="a"/> (linear over the stations sorted by depth, held at the ends).</summary>
    public static double PartY(double a, IReadOnlyList<(double A, double Y, double Hw)> sorted)
    {
        if (sorted.Count == 0) return 0;
        if (a <= sorted[0].A) return sorted[0].Y;
        for (int i = 1; i < sorted.Count; i++)
            if (a <= sorted[i].A)
            {
                double span = sorted[i].A - sorted[i - 1].A;
                return span > 1e-12 ? sorted[i - 1].Y + (sorted[i].Y - sorted[i - 1].Y) * (a - sorted[i - 1].A) / span : sorted[i].Y;
            }
        return sorted[^1].Y;
    }

    /// <summary>
    /// The drawing's Y axis: the body direction the art names (<c>body_up</c>, <c>body_front</c>, <c>head_up</c>), then
    /// the others, then the world's up and X — the first that keeps at least a quarter of its length across the axis,
    /// made perpendicular to it. Null for a degenerate axis.
    /// </summary>
    public static V3? UpOf(SectionInput input, string want)
    {
        var u = input.Axis;
        double ul = u.Length();
        if (!(ul > 1e-9) || !double.IsFinite(ul)) return null;
        u = u * (1.0 / ul);
        V3? Named(string n) => n switch { "body_up" => input.BodyUp, "body_front" => input.BodyFront, "head_up" => input.HeadUp, _ => null };
        foreach (var cand in new[] { Named(want), input.BodyFront, input.BodyUp, input.HeadUp, new V3(0, 1, 0), new V3(1, 0, 0), new V3(0, 0, 1) })
        {
            if (cand is not { } c) continue;
            double cl = c.Length();
            if (!(cl > 1e-9) || !double.IsFinite(cl)) continue;
            var n = c * (1.0 / cl);
            var perp = n - u * n.Dot(u);
            double pl = perp.Length();
            if (pl >= MinUpShare) return perp * (1.0 / pl);
        }
        return null;
    }

    /// <summary>Build the drawing of one frame; null when the channel or the part chain is degenerate.</summary>
    public static SectionScene? Build(SectionInput input, SectionArt art)
    {
        if (!(input.Depth > 0) || !(input.Radius > 0) || !double.IsFinite(input.Depth) || !double.IsFinite(input.Radius)) return null;
        var chArt = art.ChannelFor(input.ChannelId);
        var partArt = art.PartFor(input.PartOp);
        if (UpOf(input, chArt.Up) is not { } yAxis) return null;
        var u = input.Axis.Normalized();
        var o = input.Opening;
        S2 Project(V3 p) { var d = p - o; return new S2(d.Dot(u), d.Dot(yAxis)); }
        if (input.Segments.Count == 0) return null;
        double w = input.Engaged ? Math.Clamp(input.Engagement, 0.0, 1.0) : 0.0;
        // One drawn radius for the whole part (SectionPart.DrawnRadius): its cap, its tip depth and its gap all use it.
        double rDrawn = SectionPart.DrawnRadius(input.Segments);
        var drawnSegs = new List<(V3 A, V3 B, double R)>(input.Segments.Count);
        foreach (var sg in input.Segments) drawnSegs.Add((sg.A, sg.B, rDrawn));
        input = input with { Segments = drawnSegs };
        var lastSeg = input.Segments[^1];
        var lastDir = (lastSeg.B - lastSeg.A).Normalized();
        double tipDepth = (lastSeg.B + lastDir * Math.Max(0, lastSeg.R) - o).Dot(u);
        double rest = input.Radius * chArt.RestLumen;
        // Not engaged: the part is drawn along the axis in front of the opening, its tip at the real distance, but no
        // farther than max(MaxGapShare · its length, 4 rest radii) so it stays in the frame.
        double gapM = (lastSeg.B + lastDir * rDrawn - o).Length(), gapClamped = 0;
        IReadOnlyList<(V3 A, V3 B, double R)> segments;
        if (input.Engaged) segments = w > 0 ? AlignToAxis(input.Segments, o, u, w) : input.Segments;
        else
        {
            double len = rDrawn;
            foreach (var sg in input.Segments) len += (sg.B - sg.A).Length();
            double allowed = Math.Max(MaxGapShare * len, 4.0 * rest);
            if (gapM > allowed) gapClamped = 1;
            segments = PlaceApart(input.Segments, o, u, Math.Min(gapM, allowed));
        }
        if (SectionPart.Of(segments, Project) is not { } part) return null;

        double depth = input.Depth;
        var scene = new SectionScene
        {
            ChannelId = input.ChannelId, PartOp = input.PartOp, Engaged = input.Engaged,
            ChannelArt = art.HasChannel(input.ChannelId), PartArt = art.HasPart(input.PartOp),
            PartLengthM = part.Length, PartRadiusMaxM = part.MaxRadius, RestRadiusM = rest, DepthM = depth,
        };

        // Not engaged: the real gap is reported; the part was placed in front of the opening (PlaceApart above).
        var tip = part.PositionAt(part.Length);
        if (!input.Engaged)
        {
            scene.GapM = gapM;
            scene.GapClamped = gapClamped > 0;
        }
        scene.Tip = tip;

        // The part's outline at its stations: what the channel opens to.
        var profile = SortedProfile(part, partArt.Profile);
        var stations = new List<(double A, double Y, double Hw)>(Stations + 1);
        double hwMax = 0;
        for (int i = 0; i <= Stations; i++)
        {
            double arc = part.Length * i / Stations;
            var p = part.PositionAt(arc);
            double hw = part.RadiusAt(arc) * ProfileAt(profile, arc);
            hwMax = Math.Max(hwMax, hw);
            stations.Add((p.X, p.Y, hw));
        }
        scene.PartToRest = Stretch(hwMax, rest);
        var sorted = new List<(double A, double Y, double Hw)>(stations);
        sorted.Sort((p, q) => p.A.CompareTo(q.A));
        if (input.Engaged) scene.DepthShare = Math.Clamp(tipDepth / depth, 0.0, 1.0);
        double stretchMax = 1.0;
        for (int i = 0; i <= 64; i++)
            stretchMax = Math.Max(stretchMax, Stretch(LumenHalfWidth(depth * i / 64.0, rest, stations, w), rest));
        scene.StretchMax = stretchMax;

        var restCurve = SortedCurve(chArt.AxisCurve, depth, rest);
        double Centre(double a)
        {
            double f = Follow(a, rest, stations, w);
            double r = CurveAt(restCurve, a) * rest;
            return f > 0 ? r + (PartY(a, sorted) - r) * f : r;
        }
        double ChannelA(double x, SectionAlong along) => along switch
        {
            SectionAlong.Open => x * rest,
            SectionAlong.End => depth - x * rest,
            _ => x * depth,
        };
        S2 MapChannel(double a, double v, bool flatten, out double stretch)
        {
            double h = LumenHalfWidth(a, rest, stations, w);
            stretch = Stretch(h, rest);
            double av = Math.Abs(v);
            if (flatten) av = FlattenV(av, stretch);
            double r = WallRadius(av, rest, h);
            return new S2(a, Centre(a) + (v < 0 ? -r : r));
        }

        // Channel layers below the part, the part body and its layers, channel layers above.
        foreach (var layer in chArt.Layers)
            if (Shown(layer.When, input.Engaged) && !layer.Over)
                EmitChannel(scene, layer, chArt, SectionLayerGroup.ChannelUnder, ChannelA, MapChannel, rest);
        EmitPartBody(scene, part, partArt, profile);
        foreach (var layer in partArt.Layers)
            if (Shown(layer.When, input.Engaged))
                EmitPart(scene, layer, part);
        foreach (var layer in chArt.Layers)
            if (Shown(layer.When, input.Engaged) && layer.Over)
                EmitChannel(scene, layer, chArt, SectionLayerGroup.ChannelOver, ChannelA, MapChannel, rest);

        // The frame: everything the channel draws, and the part from half a channel length in front of it on.
        double minX = double.PositiveInfinity, minY = double.PositiveInfinity, maxX = double.NegativeInfinity, maxY = double.NegativeInfinity;
        foreach (var s in scene.Shapes)
            if (s.Group != SectionLayerGroup.Part)
                foreach (var p in s.Points) { minX = Math.Min(minX, p.X); maxX = Math.Max(maxX, p.X); minY = Math.Min(minY, p.Y); maxY = Math.Max(maxY, p.Y); }
        if (!double.IsFinite(minX)) { minX = 0; maxX = depth; minY = -rest; maxY = rest; }
        // The whole part, root to tip, so nothing of it is cut off at the window's edge.
        for (int i = 0; i <= Stations; i++)
        {
            double arc = part.Length * i / Stations;
            double hw = part.RadiusAt(arc) * Math.Max(1.0, ProfileAt(profile, arc));
            foreach (var p in new[] { part.MapArc(arc, hw / Math.Max(1e-9, part.RadiusAt(arc))), part.MapArc(arc, -hw / Math.Max(1e-9, part.RadiusAt(arc))) })
            {
                minX = Math.Min(minX, p.X); maxX = Math.Max(maxX, p.X); minY = Math.Min(minY, p.Y); maxY = Math.Max(maxY, p.Y);
            }
        }
        minX = Math.Min(minX, tip.X); maxX = Math.Max(maxX, tip.X); minY = Math.Min(minY, tip.Y); maxY = Math.Max(maxY, tip.Y);
        scene.MinX = minX; scene.MaxX = maxX; scene.MinY = minY; scene.MaxY = maxY;
        return scene;
    }

    /// <summary>
    /// An engaged part drawn along the channel: the chain turned about the point where it crosses the opening plane (its
    /// root when it starts inside) so that the line from there to the tip lies along the axis, by the share
    /// min(1, <see cref="AlignGain"/> · <paramref name="w"/>) of the turn, then moved along the axis so the tip keeps its true
    /// depth (always all the way). While the tip is still in front of the opening the part turns about its tip. What stays is the
    /// part's own bend and where it enters the opening — the picture shows the channel lengthwise even when the part
    /// comes in at an angle or out of the plane. A part whose tip is still in front of the opening is left as it is.
    /// </summary>
    public static IReadOnlyList<(V3 A, V3 B, double R)> AlignToAxis(IReadOnlyList<(V3 A, V3 B, double R)> segments, V3 o, V3 u, double w)
    {
        var last = segments[^1];
        var dir = (last.B - last.A).Normalized();
        V3 tip = last.B + dir * Math.Max(0, last.R);
        double S(V3 p) => (p - o).Dot(u);
        double sTip = S(tip);
        // The pivot: where the chain crosses the opening plane (root -> tip), its root when it starts inside, or the tip
        // itself while the tip is still in front of the opening (the part then turns onto the axis about its tip).
        V3 c = segments[0].A;
        if (!(sTip > 0)) c = tip;
        else if (S(c) < 0)
        {
            V3 prev = c;
            bool found = false;
            for (int i = 0; i <= segments.Count && !found; i++)
            {
                V3 next = i < segments.Count ? segments[i].B : tip;
                double sp = S(prev), sn = S(next);
                if (sp < 0 && sn >= 0)
                {
                    c = prev + (next - prev) * (-sp / (sn - sp));
                    found = true;
                }
                prev = next;
            }
            if (!found) return segments;
        }
        var d = c.Equals(tip) ? dir : tip - c;
        double dl = d.Length();
        if (!(dl > 1e-6)) return segments;
        d = d * (1.0 / dl);
        double cos = Math.Clamp(d.Dot(u), -1.0, 1.0);
        var k = d.Cross(u);
        double kl = k.Length();
        // The turn is done by a third of the engagement: a part that has just engaged already lies along the channel.
        double angle = Math.Acos(cos) * Math.Min(1.0, AlignGain * w);
        V3 Turn(V3 p)
        {
            if (!(kl > 1e-12) || angle == 0) return p;
            var axis = k * (1.0 / kl);
            var v = p - c;
            double ca = Math.Cos(angle), sa = Math.Sin(angle);
            return c + v * ca + axis.Cross(v) * sa + axis * (axis.Dot(v) * (1 - ca));
        }
        double shift = sTip - S(Turn(tip));
        var res = new List<(V3 A, V3 B, double R)>(segments.Count);
        foreach (var s in segments) res.Add((Turn(s.A) + u * shift, Turn(s.B) + u * shift, s.R));
        return res;
    }

    /// <summary>
    /// A part that has not engaged, placed in front of the opening: turned about its tip (capsule end) so that root → tip
    /// runs along the axis, then moved so its tip lies <paramref name="gap"/> in front of the opening on the axis.
    /// </summary>
    public static IReadOnlyList<(V3 A, V3 B, double R)> PlaceApart(IReadOnlyList<(V3 A, V3 B, double R)> segments, V3 o, V3 u, double gap)
    {
        var last = segments[^1];
        var dir = (last.B - last.A).Normalized();
        V3 tip = last.B + dir * Math.Max(0, last.R);
        var d = tip - segments[0].A;
        double dl = d.Length();
        d = dl > 1e-9 ? d * (1.0 / dl) : dir;
        double cos = Math.Clamp(d.Dot(u), -1.0, 1.0);
        var k = d.Cross(u);
        double kl = k.Length();
        if (!(kl > 1e-9) && cos < 0)
        {
            // Pointing straight out of the channel: turn half a circle about any axis across it.
            k = Math.Abs(u.X) < 0.9 ? u.Cross(new V3(1, 0, 0)) : u.Cross(new V3(0, 1, 0));
            kl = k.Length();
        }
        double angle = Math.Acos(cos);
        V3 target = o - u * gap;
        V3 Move(V3 p)
        {
            var v = p - tip;
            if (kl > 1e-9 && angle != 0)
            {
                var axis = k * (1.0 / kl);
                double ca = Math.Cos(angle), sa = Math.Sin(angle);
                v = v * ca + axis.Cross(v) * sa + axis * (axis.Dot(v) * (1 - ca));
            }
            return target + v;
        }
        var res = new List<(V3 A, V3 B, double R)>(segments.Count);
        foreach (var s in segments) res.Add((Move(s.A), Move(s.B), s.R));
        return res;
    }

    private static bool Shown(SectionWhen when, bool engaged)
        => when == SectionWhen.Always || (when == SectionWhen.Engaged) == engaged;

    /// <summary>
    /// The view that frames the scene's focus area in a picture of <paramref name="widthPx"/> × <paramref name="heightPx"/>
    /// with <paramref name="marginPx"/> on every side: the scale is the smaller of the two fits, the centre the area's
    /// centre; an area under <see cref="MinFocusM"/> is widened to it about its centre.
    /// </summary>
    public static SectionViewBox Fit(double minX, double minY, double maxX, double maxY, double widthPx, double heightPx, double marginPx)
    {
        double bw = Math.Max(MinFocusM, maxX - minX), bh = Math.Max(MinFocusM, maxY - minY);
        double sx = Math.Max(1.0, widthPx - 2 * marginPx) / bw, sy = Math.Max(1.0, heightPx - 2 * marginPx) / bh;
        return new SectionViewBox(0.5 * (minX + maxX), 0.5 * (minY + maxY), Math.Min(sx, sy));
    }

    /// <summary>One eased step of the view: the centre moves linearly, the zoom in log space (k = 0 stay, 1 arrive).</summary>
    public static SectionViewBox EaseView(SectionViewBox from, SectionViewBox to, double k)
    {
        double t = double.IsFinite(k) ? Math.Clamp(k, 0.0, 1.0) : 1.0;
        if (t >= 1.0 || !(from.Scale > 0)) return to;
        return new SectionViewBox(from.CenterX + (to.CenterX - from.CenterX) * t, from.CenterY + (to.CenterY - from.CenterY) * t,
            Math.Exp(Math.Log(from.Scale) + (Math.Log(to.Scale) - Math.Log(from.Scale)) * t));
    }

    /// <summary>A drawing point in picture pixels (Y down) for <paramref name="view"/> centred in a W × H picture.</summary>
    public static (double X, double Y) ToPixels(S2 p, SectionViewBox view, double widthPx, double heightPx)
        => (0.5 * widthPx + (p.X - view.CenterX) * view.Scale, 0.5 * heightPx - (p.Y - view.CenterY) * view.Scale);

    // ---- profiles and curves ----

    /// <summary>The part's outline as (arc metres, v) sorted along the part.</summary>
    private static List<(double Arc, double V)> SortedProfile(SectionPart part, IReadOnlyList<SectionArtPoint> profile)
    {
        var list = new List<(double, double)>(profile.Count);
        foreach (var p in profile) list.Add((part.ArcOf(p.X, p.Along), Math.Abs(p.V)));
        list.Sort((p, q) => p.Item1.CompareTo(q.Item1));
        return list;
    }

    /// <summary>The outline's v at <paramref name="arc"/> (linear; 0 outside it).</summary>
    public static double ProfileAt(IReadOnlyList<(double Arc, double V)> profile, double arc)
    {
        if (profile.Count == 0) return 1.0;
        if (arc < profile[0].Arc - 1e-12 || arc > profile[^1].Arc + 1e-12) return 0.0;
        for (int i = 1; i < profile.Count; i++)
            if (arc <= profile[i].Arc)
            {
                double span = profile[i].Arc - profile[i - 1].Arc;
                return span > 1e-12 ? profile[i - 1].V + (profile[i].V - profile[i - 1].V) * (arc - profile[i - 1].Arc) / span : profile[i].V;
            }
        return profile[^1].V;
    }

    private static List<(double A, double V)> SortedCurve(IReadOnlyList<SectionArtPoint> curve, double depth, double rest)
    {
        var list = new List<(double, double)>(curve.Count);
        foreach (var p in curve)
            list.Add((p.Along switch { SectionAlong.Open => p.X * rest, SectionAlong.End => depth - p.X * rest, _ => p.X * depth }, p.V));
        list.Sort((p, q) => p.Item1.CompareTo(q.Item1));
        return list;
    }

    private static double CurveAt(List<(double A, double V)> curve, double a)
    {
        if (curve.Count == 0) return 0;
        if (a <= curve[0].A) return curve[0].V;
        for (int i = 1; i < curve.Count; i++)
            if (a <= curve[i].A)
            {
                double span = curve[i].A - curve[i - 1].A;
                return span > 1e-12 ? curve[i - 1].V + (curve[i].V - curve[i - 1].V) * (a - curve[i - 1].A) / span : curve[i].V;
            }
        return curve[^1].V;
    }

    // ---- emitting shapes ----

    private delegate double ChannelAxial(double x, SectionAlong along);
    private delegate S2 ChannelMap(double a, double v, bool flatten, out double stretch);

    /// <summary>The layer's outlines in art coordinates: its points (or an ellipse), repeated and mirrored.</summary>
    private static IEnumerable<List<SectionArtPoint>> Outlines(SectionArtLayer layer)
    {
        var baseline = new List<SectionArtPoint>();
        if (layer.Shape == SectionShapeKind.Ellipse)
        {
            const int n = 40;
            for (int i = 0; i < n; i++)
            {
                double t = 2 * Math.PI * i / n;
                baseline.Add(new SectionArtPoint(layer.Center.X + layer.RadiusX * Math.Cos(t), layer.Center.V + layer.RadiusV * Math.Sin(t), layer.Center.Along));
            }
        }
        else baseline.AddRange(layer.Points);
        for (int k = 0; k < Math.Max(1, layer.RepeatCount); k++)
        {
            double dx = k * layer.RepeatStep;
            var shifted = new List<SectionArtPoint>(baseline.Count);
            foreach (var p in baseline) shifted.Add(p with { X = p.X + dx });
            yield return shifted;
            if (layer.Mirror)
            {
                var m = new List<SectionArtPoint>(shifted.Count);
                foreach (var p in shifted) m.Add(p with { V = -p.V });
                yield return m;
            }
        }
    }

    /// <summary>The part fades in over this many part radii from its root, so the drawing has no cut edge there.</summary>
    public const double RootFadeRadii = 0.6;
    /// <summary>Points a smoothed edge is split into (centripetal Catmull-Rom).</summary>
    public const int SmoothSteps = 6;

    /// <summary>A point of an outline in common units: axial metres, v in radius multiples, the art x (for gradients).</summary>
    private readonly record struct AV(double A, double V, double X);

    /// <summary>
    /// An art outline in common units, smoothed and subdivided: each point's axial position from <paramref name="axial"/>,
    /// then (unless <paramref name="sharp"/>) a centripetal Catmull-Rom curve through the points in the space of
    /// (axial / <paramref name="norm"/>, v), then steps of at most <paramref name="maxStepM"/> along the axis and 0.25 across
    /// it, so the deformation bends every edge smoothly.
    /// </summary>
    private static List<AV> Prepare(List<SectionArtPoint> outline, bool closed, Func<SectionArtPoint, double> axial, double norm,
        bool sharp, double maxStepM)
    {
        var pts = new List<AV>(outline.Count);
        foreach (var p in outline) pts.Add(new AV(axial(p), p.V, p.X));
        if (!sharp && pts.Count >= 3) pts = CatmullRom(pts, closed, Math.Max(1e-6, norm), SmoothSteps);
        return Subdivide(pts, closed, maxStepM);
    }

    /// <summary>
    /// A centripetal Catmull-Rom curve (alpha 0.5, Barry-Goldman) through <paramref name="pts"/>: every edge split into
    /// <paramref name="steps"/>; it passes through every point and does not overshoot at uneven spacing. An open line gets
    /// mirrored end tangents. X is carried linearly along each edge.
    /// </summary>
    private static List<AV> CatmullRom(List<AV> pts, bool closed, double norm, int steps)
    {
        int n = pts.Count;
        (double X, double Y) P(int i)
        {
            if (closed) { var q = pts[((i % n) + n) % n]; return (q.A / norm, q.V); }
            if (i < 0) { var a = pts[0]; var b = pts[1]; return (2 * a.A / norm - b.A / norm, 2 * a.V - b.V); }
            if (i >= n) { var a = pts[n - 1]; var b = pts[n - 2]; return (2 * a.A / norm - b.A / norm, 2 * a.V - b.V); }
            return (pts[i].A / norm, pts[i].V);
        }
        static double Knot(double t, (double X, double Y) a, (double X, double Y) b)
        {
            double d = Math.Sqrt(Math.Sqrt((b.X - a.X) * (b.X - a.X) + (b.Y - a.Y) * (b.Y - a.Y)));
            return t + Math.Max(d, 1e-6);
        }
        static (double X, double Y) L((double X, double Y) a, (double X, double Y) b, double ta, double tb, double t)
        {
            double s = tb - ta > 1e-12 ? (t - ta) / (tb - ta) : 0;
            return (a.X + (b.X - a.X) * s, a.Y + (b.Y - a.Y) * s);
        }
        var res = new List<AV>(n * steps + 1);
        int edges = closed ? n : n - 1;
        for (int i = 0; i < edges; i++)
        {
            var p0 = P(i - 1); var p1 = P(i); var p2 = P(i + 1); var p3 = P(i + 2);
            double t0 = 0, t1 = Knot(t0, p0, p1), t2 = Knot(t1, p1, p2), t3 = Knot(t2, p2, p3);
            var x1 = pts[i].X; var x2 = pts[(i + 1) % n].X;
            for (int j = 0; j < steps; j++)
            {
                double s = (double)j / steps;
                double t = t1 + (t2 - t1) * s;
                var a1 = L(p0, p1, t0, t1, t); var a2 = L(p1, p2, t1, t2, t); var a3 = L(p2, p3, t2, t3, t);
                var b1 = L(a1, a2, t0, t2, t); var b2 = L(a2, a3, t1, t3, t);
                var c = L(b1, b2, t1, t2, t);
                res.Add(new AV(c.X * norm, c.Y, x1 + (x2 - x1) * s));
            }
        }
        if (!closed) res.Add(pts[n - 1]);
        return res;
    }

    private static List<AV> Subdivide(List<AV> pts, bool closed, double maxStepM)
    {
        var res = new List<AV>();
        int n = pts.Count;
        int edges = closed ? n : n - 1;
        double step = Math.Max(1e-5, maxStepM);
        for (int i = 0; i < edges; i++)
        {
            var p = pts[i];
            var q = pts[(i + 1) % n];
            int k = (int)Math.Clamp(Math.Ceiling(Math.Max(Math.Abs(q.A - p.A) / step, Math.Abs(q.V - p.V) / 0.25)), 1, 48);
            for (int j = 0; j < k; j++)
            {
                double t = (double)j / k;
                res.Add(new AV(p.A + (q.A - p.A) * t, p.V + (q.V - p.V) * t, p.X + (q.X - p.X) * t));
            }
        }
        if (!closed && n > 0) res.Add(pts[n - 1]);
        return res;
    }

    private static SectionColor Colour(SectionArtLayer layer, AV p)
        => layer.Gradient is { } g ? g.At(g.AlongX ? p.X : (g.Signed ? p.V : Math.Abs(p.V))) : layer.Fill ?? layer.Stroke ?? SectionColor.White;

    private static SectionColor WithAlpha(SectionColor c, double k) => c with { A = c.A * Math.Clamp(k, 0.0, 1.0) };

    private static void EmitChannel(SectionScene scene, SectionArtLayer layer, SectionArtEntry entry, SectionLayerGroup group,
        ChannelAxial axial, ChannelMap map, double rest)
    {
        bool closed = layer.Shape != SectionShapeKind.Polyline;
        foreach (var outline in Outlines(layer))
        {
            var dense = Prepare(outline, closed, p => axial(p.X, p.Along), rest, layer.Sharp, rest * 0.2);
            if (closed && (layer.Fill is not null || layer.Gradient is not null))
            {
                if (layer.Shape == SectionShapeKind.Polygon && layer.Sharp && outline.Count == 4)
                {
                    EmitChannelQuad(scene, layer, entry, group, axial, map, rest, outline);
                }
                else
                {
                    var shape = new SectionShape { Filled = true, Closed = true, Group = group };
                    foreach (var p in dense)
                    {
                        shape.Points.Add(map(p.A, p.V, layer.Flatten, out double stretch));
                        var c = Colour(layer, p);
                        if (layer.StretchFill is { } sf) c = SectionColor.Lerp(c, sf, (stretch - 1.0) / (entry.StretchFull - 1.0));
                        shape.Colors.Add(c);
                    }
                    scene.Shapes.Add(shape);
                }
            }
            if (layer.Stroke is { } stroke)
            {
                var line = new SectionShape { Filled = false, Closed = closed, Width = layer.Width, Group = group };
                foreach (var p in dense)
                {
                    line.Points.Add(map(p.A, p.V, layer.Flatten, out double stretch));
                    line.Colors.Add(layer.StretchStroke is { } ss ? SectionColor.Lerp(stroke, ss, (stretch - 1.0) / (entry.StretchFull - 1.0)) : stroke);
                }
                scene.Shapes.Add(line);
            }
        }
    }

    private static void EmitChannelQuad(SectionScene scene, SectionArtLayer layer, SectionArtEntry entry, SectionLayerGroup group,
        ChannelAxial axial, ChannelMap map, double rest, List<SectionArtPoint> outline)
    {
        // Bilinearly subdivide a 4-corner channel wall polygon so curved bends and stretch_fill
        // shade smoothly without long diagonal Gouraud colour wedges.
        AV p0 = new(axial(outline[0].X, outline[0].Along), outline[0].V, outline[0].X);
        AV p1 = new(axial(outline[1].X, outline[1].Along), outline[1].V, outline[1].X);
        AV p2 = new(axial(outline[2].X, outline[2].Along), outline[2].V, outline[2].X);
        AV p3 = new(axial(outline[3].X, outline[3].Along), outline[3].V, outline[3].X);
        double stepA = Math.Max(1e-5, rest * 0.2);
        double spanU = Math.Max(Math.Abs(p1.A - p0.A), Math.Abs(p2.A - p3.A));
        double spanV = Math.Max(Math.Abs(p3.V - p0.V), Math.Abs(p2.V - p1.V));
        int nu = (int)Math.Clamp(Math.Ceiling(spanU / stepA), 1, 48);
        int nv = (int)Math.Clamp(Math.Ceiling(spanV / 0.25), 1, 16);

        AV Bilerp(double u, double v)
        {
            double w00 = (1 - u) * (1 - v), w10 = u * (1 - v), w11 = u * v, w01 = (1 - u) * v;
            return new AV(
                w00 * p0.A + w10 * p1.A + w11 * p2.A + w01 * p3.A,
                w00 * p0.V + w10 * p1.V + w11 * p2.V + w01 * p3.V,
                w00 * p0.X + w10 * p1.X + w11 * p2.X + w01 * p3.X);
        }

        SectionColor Shade(AV p, double stretch)
        {
            var c = Colour(layer, p);
            if (layer.StretchFill is { } sf) c = SectionColor.Lerp(c, sf, (stretch - 1.0) / (entry.StretchFull - 1.0));
            return c;
        }

        for (int iu = 0; iu < nu; iu++)
        {
            double u0 = (double)iu / nu, u1 = (double)(iu + 1) / nu;
            for (int iv = 0; iv < nv; iv++)
            {
                double v0 = (double)iv / nv, v1 = (double)(iv + 1) / nv;
                var q = new SectionShape { Filled = true, Closed = true, Group = group };
                foreach (var av in new[] { Bilerp(u0, v0), Bilerp(u1, v0), Bilerp(u1, v1), Bilerp(u0, v1) })
                {
                    q.Points.Add(map(av.A, av.V, layer.Flatten, out double st));
                    q.Colors.Add(Shade(av, st));
                }
                scene.Shapes.Add(q);
            }
        }
    }

    /// <summary>The fade-in of the part from its root (0 at the root, 1 from <see cref="RootFadeRadii"/> part radii on; smoothstep).</summary>
    public static double RootFade(double arc, double radius)
    {
        double t = Math.Clamp(arc / Math.Max(1e-6, RootFadeRadii * radius), 0.0, 1.0);
        return t * t * (3 - 2 * t);
    }

    private static void EmitPartBody(SectionScene scene, SectionPart part, SectionArtEntry entry, List<(double Arc, double V)> profile)
    {
        if (profile.Count < 2) return;
        var upper = new List<SectionArtPoint>(profile.Count);
        foreach (var (arc, v) in profile) upper.Add(new SectionArtPoint(arc / part.Length, v, SectionAlong.Fraction));
        // The upper outline smoothed as an open line, then mirrored: the root stays a straight (faded) edge, the tip a curve.
        var half = Prepare(upper, false, p => part.ArcOf(p.X, p.Along), part.MaxRadius, false, 0.15 * Math.Max(1e-4, part.MaxRadius));
        var dense = new List<AV>(half);
        for (int i = half.Count - 1; i >= 0; i--)
            if (!(i == half.Count - 1 && Math.Abs(half[i].V) < 1e-12)) dense.Add(half[i] with { V = -half[i].V });
        var bodyLayer = new SectionArtLayer(SectionShapeKind.Polygon, Array.Empty<SectionArtPoint>(), default, 0, 0, false, false,
            entry.BodyFill, entry.BodyStroke, entry.BodyWidth, null, null, entry.BodyGradient, 1, 0, SectionWhen.Always);
        if (entry.BodyFill is not null || entry.BodyGradient is not null)
        {
            // The fill as quads between the outline and the centreline, upper and lower: per-point colours on ONE
            // polygon are interpolated over whatever triangles the triangulation picks, which shows as diagonal wedges
            // in a gradient across the width or in the root's fade.
            for (int i = 0; i + 1 < half.Count; i++)
            {
                var a = half[i];
                var b = half[i + 1];
                if (Math.Abs(a.V) < 1e-12 && Math.Abs(b.V) < 1e-12) continue;
                foreach (double sign in stackalloc[] { 1.0, -1.0 })
                {
                    var quad = new SectionShape { Filled = true, Closed = true, Group = SectionLayerGroup.Part };
                    foreach (var p in stackalloc[] { a with { V = sign * a.V }, b with { V = sign * b.V }, b with { V = 0 }, a with { V = 0 } })
                    {
                        // A corner on the centreline that coincides with its outline corner (the tip) is not repeated.
                        var at = part.MapArc(p.A, p.V);
                        if (quad.Points.Count > 0 && quad.Points[^1] == at) continue;
                        quad.Points.Add(at);
                        quad.Colors.Add(WithAlpha(Colour(bodyLayer, p), RootFade(p.A, part.MaxRadius)));
                    }
                    if (quad.Points.Count >= 3) scene.Shapes.Add(quad);
                }
            }
        }
        if (entry.BodyStroke is { } stroke)
        {
            var line = new SectionShape { Filled = false, Closed = true, Width = entry.BodyWidth, Group = SectionLayerGroup.Part };
            foreach (var p in dense)
            {
                line.Points.Add(part.MapArc(p.A, p.V));
                line.Colors.Add(WithAlpha(stroke, RootFade(p.A, part.MaxRadius)));
            }
            scene.Shapes.Add(line);
        }
    }

    private static void EmitPart(SectionScene scene, SectionArtLayer layer, SectionPart part)
    {
        bool closed = layer.Shape != SectionShapeKind.Polyline;
        foreach (var outline in Outlines(layer))
        {
            var dense = Prepare(outline, closed, p => part.ArcOf(p.X, p.Along), part.MaxRadius, layer.Sharp, 0.15 * Math.Max(1e-4, part.MaxRadius));
            if (closed && (layer.Fill is not null || layer.Gradient is not null))
            {
                var shape = new SectionShape { Filled = true, Closed = true, Group = SectionLayerGroup.Part };
                foreach (var p in dense)
                {
                    shape.Points.Add(part.MapArc(p.A, p.V));
                    shape.Colors.Add(WithAlpha(Colour(layer, p), RootFade(p.A, part.MaxRadius)));
                }
                scene.Shapes.Add(shape);
            }
            if (layer.Stroke is { } stroke)
            {
                var line = new SectionShape { Filled = false, Closed = closed, Width = layer.Width, Group = SectionLayerGroup.Part };
                foreach (var p in dense)
                {
                    line.Points.Add(part.MapArc(p.A, p.V));
                    line.Colors.Add(WithAlpha(stroke, RootFade(p.A, part.MaxRadius)));
                }
                scene.Shapes.Add(line);
            }
        }
    }
}

/// <summary>The corners the section view window can sit in, in the order they are tried.</summary>
public enum SectionCorner { BottomRight, TopRight, BottomLeft, TopLeft }

/// <summary>
/// Where the section view window sits on the screen (viewport px): the first corner no HUD panel covers, or where the
/// player dragged it. Pure geometry; rectangles are <see cref="HudRect"/>s in viewport px, right/bottom edges outside.
/// </summary>
public static class SectionViewLayout
{
    public static readonly SectionCorner[] Order =
        { SectionCorner.BottomRight, SectionCorner.TopRight, SectionCorner.BottomLeft, SectionCorner.TopLeft };

    /// <summary>The window's top-left corner in <paramref name="corner"/>, <paramref name="margin"/> from both screen edges.</summary>
    public static (double X, double Y) CornerAt(SectionCorner corner, double viewW, double viewH, double w, double h, double margin)
        => corner switch
        {
            SectionCorner.BottomRight => (viewW - w - margin, viewH - h - margin),
            SectionCorner.TopRight => (viewW - w - margin, margin),
            SectionCorner.BottomLeft => (margin, viewH - h - margin),
            _ => (margin, margin),
        };

    /// <summary>Two rectangles share an area (touching edges do not).</summary>
    public static bool Overlaps(HudRect a, HudRect b)
        => a.X < b.X + b.W && b.X < a.X + a.W && a.Y < b.Y + b.H && b.Y < a.Y + a.H;

    /// <summary>Whether the window in <paramref name="corner"/> covers none of <paramref name="panels"/>.</summary>
    public static bool IsFree(SectionCorner corner, IReadOnlyList<HudRect> panels, double viewW, double viewH, double w, double h, double margin)
    {
        var (x, y) = CornerAt(corner, viewW, viewH, w, h, margin);
        var window = new HudRect(x, y, w, h);
        foreach (var p in panels)
            if (p.W > 0 && p.H > 0 && Overlaps(window, p)) return false;
        return true;
    }

    /// <summary>
    /// The corner for the window: <paramref name="current"/> while it is still free (the window never hops while it can
    /// stay), else the first free one of <see cref="Order"/>; null when every corner is covered (the caller stays put).
    /// </summary>
    public static SectionCorner? FreeCorner(IReadOnlyList<HudRect> panels, double viewW, double viewH, double w, double h, double margin,
                                           SectionCorner? current)
    {
        if (current is { } c && IsFree(c, panels, viewW, viewH, w, h, margin)) return c;
        foreach (var corner in Order)
            if (IsFree(corner, panels, viewW, viewH, w, h, margin)) return corner;
        return null;
    }

    /// <summary>A top-left position moved the least so that the whole window stays on the screen.</summary>
    public static (double X, double Y) Clamp(double x, double y, double viewW, double viewH, double w, double h)
        => (Math.Clamp(x, 0.0, Math.Max(0.0, viewW - w)), Math.Clamp(y, 0.0, Math.Max(0.0, viewH - h)));

    /// <summary>Whether a pointer at (<paramref name="px"/>, <paramref name="py"/>) is on the title bar of a window at (x, y).</summary>
    public static bool OnTitleBar(double px, double py, double x, double y, double w, double titleH)
        => px >= x && px < x + w && py >= y && py < y + titleH;
}
