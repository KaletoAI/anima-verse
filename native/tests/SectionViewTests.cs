using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using AnimaNative.Figures;
using AnimaNative.Hud;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// The section view's drawing (<see cref="SectionView"/>, <see cref="SectionArt"/>) and its window placement
/// (<see cref="SectionViewLayout"/>). Every expected number is derived by hand in the comments.
/// </summary>
public sealed class SectionViewTests
{
    private const double Tol = 1e-12;

    private static void Near(double got, double want, double tol = 1e-12)
        => Assert.True(double.IsFinite(got) && Math.Abs(got - want) <= tol, $"got {got}, want {want} (±{tol})");

    // ---- pure rules ----

    [Fact]
    public void StretchIsOpenedOverRestHalfWidth()
    {
        // 15 mm opened over 10 mm at rest = 1.5; at rest 1.
        Near(SectionView.Stretch(0.015, 0.010), 1.5);
        Near(SectionView.Stretch(0.010, 0.010), 1.0);
    }

    [Fact]
    public void WallKeepsItsAreaWhenTheLumenOpens()
    {
        const double rest = 0.010, h = 0.020;
        // Inside the lumen the point scales with the opening: v = 0.5 -> 0.5 * 20 mm = 10 mm; v = 1 -> 20 mm.
        Near(SectionView.WallRadius(0.5, rest, h), 0.010);
        Near(SectionView.WallRadius(1.0, rest, h), 0.020);
        // In the wall: r = sqrt(h^2 + (v^2 - 1) rest^2); v = 2: sqrt(0.0004 + 3 * 0.0001) = sqrt(0.0007) = 0.0264575...
        Near(SectionView.WallRadius(2.0, rest, h), Math.Sqrt(0.0007));
        // At rest (h = rest) the mapping is the identity: v = 2 -> 20 mm.
        Near(SectionView.WallRadius(2.0, rest, rest), 0.020);
        // The ring area between lumen and v = 2 stays pi * 3 * rest^2 (3e-4 * pi m^2), while the wall gets thinner:
        // rest thickness 10 mm, opened 26.4575 - 20 = 6.4575 mm.
        double r = SectionView.WallRadius(2.0, rest, h);
        Near(Math.PI * (r * r - h * h), Math.PI * 3 * rest * rest, 1e-15);
        Assert.True(r - h < 2 * rest - rest);
    }

    [Fact]
    public void KernelIsARaisedCosine()
    {
        // K(d) = (1 + cos(pi d)) / 2 for |d| < 1: K(0) = 1, K(0.5) = 0.5, K(+-1) = 0.
        Near(SectionView.Kernel(0), 1.0);
        Near(SectionView.Kernel(0.5), 0.5);
        Near(SectionView.Kernel(-0.5), 0.5);
        Near(SectionView.Kernel(1.0), 0.0);
        Near(SectionView.Kernel(-3.0), 0.0);
    }

    [Fact]
    public void LumenOpensToThePartAndClosesBehindIt()
    {
        // rest 10 mm; one station at depth 50 mm with half-width 20 mm (excess 10 mm); kernel width
        // L = 1.5 * max(10, 20) mm = 30 mm.
        const double rest = 0.010;
        var st = new List<(double A, double Y, double Hw)> { (0.050, 0.0, 0.020) };
        Near(SectionView.LumenHalfWidth(0.050, rest, st, 1.0), 0.020);            // at the station: rest + 10 mm
        Near(SectionView.LumenHalfWidth(0.065, rest, st, 1.0), 0.015);            // d = 15/30 = 0.5: rest + 10 * 0.5 mm
        Near(SectionView.LumenHalfWidth(0.035, rest, st, 1.0), 0.015);            // the same before it
        Near(SectionView.LumenHalfWidth(0.080, rest, st, 1.0), 0.010);            // d = 1: closed again to rest
        Near(SectionView.LumenHalfWidth(0.050, rest, st, 0.5), 0.015);            // half engaged: half the excess
        Near(SectionView.LumenHalfWidth(0.050, rest, st, 0.0), 0.010);            // not engaged: rest
        // A station more than one rest radius in front of the opening does not open the channel.
        var outside = new List<(double A, double Y, double Hw)> { (-0.020, 0.0, 0.020) };
        Near(SectionView.LumenHalfWidth(0.0, rest, outside, 1.0), 0.010);
        // A part thinner than the rest width opens nothing.
        var thin = new List<(double A, double Y, double Hw)> { (0.050, 0.0, 0.008) };
        Near(SectionView.LumenHalfWidth(0.050, rest, thin, 1.0), 0.010);
        // The channel follows the part fully at the station and not at all one kernel width away.
        Near(SectionView.Follow(0.050, rest, st, 1.0), 1.0);
        Near(SectionView.Follow(0.080, rest, st, 1.0), 0.0);
    }

    [Fact]
    public void FitFramesTheFocusAreaAndEasesInLogSpace()
    {
        // Area x -0.05..0.15, y -0.04..0.04 (0.2 x 0.08 m) in 420 x 252 px with 18 px margins:
        //   x: (420 - 36) / 0.2 = 1920 px/m, y: (252 - 36) / 0.08 = 2700 px/m -> 1920; centre (0.05, 0).
        var v = SectionView.Fit(-0.05, -0.04, 0.15, 0.04, 420, 252, 18);
        Near(v.Scale, 1920);
        Near(v.CenterX, 0.05);
        Near(v.CenterY, 0.0);
        // (0.15, 0.04) -> x = 210 + 0.1 * 1920 = 402, y = 126 - 0.04 * 1920 = 49.2.
        var (px, py) = SectionView.ToPixels(new S2(0.15, 0.04), v, 420, 252);
        Near(px, 402, 1e-9);
        Near(py, 49.2, 1e-9);
        // A 1 cm area is widened to 4 cm: x 384 / 0.04 = 9600, y 216 / 0.04 = 5400 -> 5400.
        Near(SectionView.Fit(0, 0, 0.01, 0.01, 420, 252, 18).Scale, 5400);
        // Ease half way from (0, 0) at 100 px/m to (1, 2) at 400 px/m: centre (0.5, 1), zoom sqrt(100 * 400) = 200.
        var e = SectionView.EaseView(new SectionViewBox(0, 0, 100), new SectionViewBox(1, 2, 400), 0.5);
        Near(e.CenterX, 0.5);
        Near(e.CenterY, 1.0);
        Near(e.Scale, 200, 1e-9);
        Assert.Equal(new SectionViewBox(1, 2, 400), SectionView.EaseView(new SectionViewBox(0, 0, 100), new SectionViewBox(1, 2, 400), 1.0));
        // 1 - e^(-0.15 / 0.15) = 1 - 1/e
        Near(SectionView.EaseShare(0.15), 1.0 - 1.0 / Math.E);
        Near(SectionView.EaseShare(0.0), 0.0);
    }

    [Fact]
    public void PartStretchesAlongItsChain()
    {
        // Three links along +x: 0..50 mm r 15, 50..100 mm r 17, 100..140 mm r 12. One drawn radius for all: the median
        // of {12, 15, 17} = 15 mm; the cap adds it beyond the last joint: length 140 + 15 = 155 mm.
        var segs = new List<(V3 A, V3 B, double R)>
        {
            (new V3(0, 0, 0), new V3(0.05, 0, 0), 0.015),
            (new V3(0.05, 0, 0), new V3(0.10, 0, 0), 0.017),
            (new V3(0.10, 0, 0), new V3(0.14, 0, 0), 0.012),
        };
        var part = SectionPart.Of(segs, p => new S2(p.X, p.Y))!;
        Near(part.Length, 0.155);
        Near(part.MaxRadius, 0.015);
        Near(part.RadiusAt(0.0), 0.015);
        Near(part.RadiusAt(0.075), 0.015);
        Near(part.RadiusAt(0.150), 0.015);
        // One tip radius back from the tip, one radius up: arc 155 - 15 = 140 mm, (0.140, 0.015).
        var p = part.Map(1.0, 1.0, SectionAlong.Tip);
        Near(p.X, 0.140, 1e-12);
        Near(p.Y, 0.015, 1e-12);
        // The fraction 0.5 lies at arc 77.5 mm on the axis.
        Near(part.Map(0.5, 0.0, SectionAlong.Fraction).X, 0.0775, 1e-12);
        // An even count takes the mean of the middle two: {12, 15, 17, 20} -> (15 + 17) / 2 = 16 mm.
        segs.Add((new V3(0.14, 0, 0), new V3(0.16, 0, 0), 0.020));
        Near(SectionPart.DrawnRadius(segs), 0.016);
    }

    private static SectionInput Channel(IReadOnlyList<(V3 A, V3 B, double R)> segs, bool engaged = true, double w = 1.0)
        // Opening at the origin, axis +x, depth 120 mm, radius 12 mm; the body's front is +y (the drawing's +Y).
        => new("ch", V3.Zero, new V3(1, 0, 0), 0.120, 0.012, "op", segs, w, engaged, BodyUp: new V3(0, 0, 1), BodyFront: new V3(0, 1, 0));

    [Fact]
    public void EngagedPartSetsDepthAndStretch()
    {
        // One link -50..60 mm along the axis, r 18 mm: drawn length 110 + 18 = 128 mm; tip (capsule end) at 78 mm,
        // depth share 78 / 120 = 0.65; the neutral art rests at the declared radius (12 mm), so the part asks
        // 18 / 12 = 1.5 of it, and the lumen opens to about that (the nearest station is within 1 mm of every sample,
        // K(1/27) = 0.9966 -> at least 12 + 6 * 0.9966 = 17.98 mm).
        var segs = new List<(V3 A, V3 B, double R)> { (new V3(-0.05, 0, 0), new V3(0.06, 0, 0), 0.018) };
        var scene = SectionView.Build(Channel(segs), SectionArt.Empty)!;
        Assert.True(scene.Engaged);
        Assert.False(scene.ChannelArt);
        Assert.False(scene.PartArt);
        Near(scene.PartLengthM, 0.128);
        Near(scene.DepthShare, 0.65, 1e-12);
        Near(scene.RestRadiusM, 0.012);
        Near(scene.PartToRest, 1.5, 1e-12);
        Assert.InRange(scene.StretchMax, 17.98 / 12.0, 1.5 + 1e-12);
        Near(scene.Tip.X, 0.078, 1e-12);
        // Groups in order: channel below, part, channel above; the part body is a filled polygon.
        var groups = scene.Shapes.Select(s => (int)s.Group).ToList();
        Assert.Equal(groups.OrderBy(g => g).ToList(), groups);
        Assert.Contains(scene.Shapes, s => s.Group == SectionLayerGroup.Part && s.Filled);
        // The wall's outer edge (v = 2.6) where the part is: sqrt(18^2 + (2.6^2 - 1) 12^2) = sqrt(324 + 829.44) = 33.96 mm,
        // thinner (33.96 - 18 = 15.96 mm) than at rest ((2.6 - 1) * 12 = 19.2 mm). The wall shape reaches it (within the
        // 1.8 % the kernel leaves at a sample next to a station).
        double outer = scene.Shapes.Where(s => s.Group == SectionLayerGroup.ChannelUnder && s.Filled)
            .SelectMany(s => s.Points).Where(q => q.X > 0.01 && q.X < 0.05).Max(q => q.Y);
        Assert.InRange(outer, 0.0336, Math.Sqrt(0.018 * 0.018 + (2.6 * 2.6 - 1) * 0.012 * 0.012) + 1e-9);
    }

    [Fact]
    public void FarPartIsDrawnInFrontOfTheOpening()
    {
        // Not engaged, one link -500..-390 mm r 18: the tip (capsule end) is 372 mm in front of the opening. The frame
        // holds at most max(0.5 * 128 mm, 4 * 12 mm) = 64 mm, so the part is drawn with its tip at -64 mm; the real
        // gap is still reported, nothing opens.
        var segs = new List<(V3 A, V3 B, double R)> { (new V3(-0.5, 0, 0), new V3(-0.39, 0, 0), 0.018) };
        var scene = SectionView.Build(Channel(segs, engaged: false, w: 0), SectionArt.Empty)!;
        Assert.False(scene.Engaged);
        Near(scene.GapM, 0.372, 1e-12);
        Assert.True(scene.GapClamped);
        Near(scene.Tip.X, -0.064, 1e-12);
        Near(scene.StretchMax, 1.0);
        Near(scene.DepthShare, 0.0);
        // The focus area holds the drawn tip.
        Assert.True(scene.MinX <= scene.Tip.X && scene.Tip.X <= scene.MaxX);

        // Beside the body: a link from (60, 80, 0) to (60, 30, 0) mm, r 10 — it points at −y and its tip (capsule end)
        // is at (60, 20, 0): gap √(60² + 20²) = 63.25 mm, more than the allowed max(0.5 · (50 + 10), 4 · 12) = 48 mm, so it
        // is drawn 48 mm out. Along the axis in front of the opening: tip at (−0.048, 0), the root 60 mm before it (−0.108, 0).
        var side = new List<(V3 A, V3 B, double R)> { (new V3(0.06, 0.08, 0), new V3(0.06, 0.03, 0), 0.010) };
        var apart = SectionView.Build(Channel(side, engaged: false, w: 0), SectionArt.Empty)!;
        Near(apart.GapM, Math.Sqrt(0.06 * 0.06 + 0.02 * 0.02), 1e-12);
        Assert.True(apart.GapClamped);
        Near(apart.Tip.X, -0.048, 1e-12);
        Near(apart.Tip.Y, 0.0, 1e-12);
        var placed = SectionView.Straighten(side, V3.Zero, new V3(1, 0, 0), -0.048);
        Near(placed[0].A.X, -0.108, 1e-12);
        Near(placed[0].A.Y, 0.0, 1e-12);
        Near(placed[0].B.X, -0.058, 1e-12);
    }

    [Theory]
    [InlineData(0.0)]
    [InlineData(0.5)]
    [InlineData(1.0)]
    public void TipReachesTheDrawnDepth(double share)
    {
        // Channel depth 120 mm (opening at 0, axis +x). A part of one link r 15 mm whose capsule end sits at share × 120 mm:
        // the link runs to share·120 − 15 mm. Drawn tip X = share · 0.120 and the depth share = share, also when the part
        // comes in at 30° and only half engaged (the turn onto the axis keeps the tip's true depth).
        double tipX = share * 0.120;
        var straight = new List<(V3 A, V3 B, double R)> { (new V3(tipX - 0.15, 0, 0), new V3(tipX - 0.015, 0, 0), 0.015) };
        var s = SectionView.Build(Channel(straight), SectionArt.Empty)!;
        Near(s.Tip.X, tipX, 1e-9);
        Near(s.DepthShare, share, 1e-9);
        double c = Math.Cos(Math.PI / 6), sn = Math.Sin(Math.PI / 6);
        var dir = new V3(c, sn, 0);
        var b = new V3(tipX, 0, 0) - dir * 0.015;
        var tilted = new List<(V3 A, V3 B, double R)> { (b - dir * 0.135, b, 0.015) };
        var t = SectionView.Build(Channel(tilted, w: 0.5), SectionArt.Empty)!;
        Near(t.Tip.X, tipX, 1e-9);
        Near(t.DepthShare, share, 1e-9);
        // The tilted part is drawn straight on the axis: its outline spans 0 ± r (the smooth outline may bulge under 3 % of r
        // at the shoulder). (The neutral part has no layers, so every filled part shape is a piece of its body's fill.)
        var tb = t.Shapes.Where(x => x.Group == SectionLayerGroup.Part && x.Filled).SelectMany(x => x.Points).ToList();
        Near(tb.Max(p => p.Y), 0.015, 0.03 * 0.015);
        Near(tb.Min(p => p.Y), -0.015, 0.03 * 0.015);
        // The neutral drawing's lumen ends at the channel's depth: its deepest point is at X = 0.120 (same metres as the part).
        // (the neutral layers are 4-corner sharp polygons, emitted as a grid of quads: the lumen is every filled shape
        // under the part in the lumen colour #3b1f26)
        var lumen = s.Shapes.Where(x => x.Group == SectionLayerGroup.ChannelUnder && x.Filled
                                        && Math.Abs(x.Colors[0].R - 0x3b / 255.0) < 1e-9 && Math.Abs(x.Colors[0].G - 0x1f / 255.0) < 1e-9)
            .SelectMany(x => x.Points).ToList();
        Assert.NotEmpty(lumen);
        Near(lumen.Max(p => p.X), 0.120, 1e-9);
    }

    [Fact]
    public void ATiltedOffsetBentPartIsDrawnStraightOnTheAxis()
    {
        // A part of three links r 10 mm that meets the channel 20 mm off its axis (y = +20 mm at the opening plane), tilted
        // 30° and bent by 20° at each inner joint: root (−40, 43.094) mm, then links of 30 / 30 / 25 mm.
        //   link 1 at −30°: (30 cos 30, −30 sin 30) = (25.981, −15.000) -> joint (−14.019, 28.094)
        //   link 2 at −50°: (30 cos 50, −30 sin 50) = (19.284, −22.981) -> joint (5.265, 5.113)
        //   link 3 at −70°: (25 cos 70, −25 sin 70) = (8.551, −23.492) -> end (13.816, −18.379)
        // The tip (capsule end) is the end plus r along the last link: (13.816 + 3.420, −18.379 − 9.397) = (17.236, −27.776) mm,
        // so its depth along the axis is 17.236 mm. Drawn straight: length 30 + 30 + 25 + 10 = 95 mm, the tip at X = 17.236 mm,
        // the root at 17.236 − 95 = −77.764 mm, every station at Y = 0, the depth share 17.236 / 120 and the lumen's centreline
        // at Y = 0 at every depth (the neutral art has no axis curve).
        double D(double deg) => deg * Math.PI / 180;
        var p0 = new V3(-0.040, 0.043094, 0);
        V3 L(double len, double deg) => new(len * Math.Cos(D(deg)), -len * Math.Sin(D(deg)), 0);
        var p1 = p0 + L(0.030, 30); var p2 = p1 + L(0.030, 50); var p3 = p2 + L(0.025, 70);
        var segs = new List<(V3 A, V3 B, double R)> { (p0, p1, 0.010), (p1, p2, 0.010), (p2, p3, 0.010) };
        double tipDepth = (p3 + L(0.010, 70)).X;
        Near(tipDepth, 0.017236, 2e-6);
        foreach (double w in new[] { 0.05, 0.5, 1.0 })
        {
            var s = SectionView.Build(Channel(segs, w: w), SectionArt.Empty)!;
            Near(s.Tip.X, tipDepth, 1e-12);
            Near(s.Tip.Y, 0.0, 1e-12);
            Near(s.PartLengthM, 0.095, 1e-12);
            Near(s.DepthShare, tipDepth / 0.120, 1e-12);
            Assert.True(s.PartDevM <= 1e-9, $"part centreline {s.PartDevM}");
            Assert.True(s.CentreDevM <= 1e-9, $"lumen centreline {s.CentreDevM}");
            Assert.True(s.CentreDevInPartM <= 1e-9, $"lumen centreline in the part {s.CentreDevInPartM}");
            // The body's outline is symmetric about the axis: max Y = −min Y.
            var body = s.Shapes.Where(x => x.Group == SectionLayerGroup.Part && x.Filled).SelectMany(x => x.Points).ToList();
            Near(body.Max(q => q.Y), -body.Min(q => q.Y), 1e-12);
        }
        var straight = SectionView.Straighten(segs, V3.Zero, new V3(1, 0, 0), tipDepth);
        Near(straight[0].A.X, tipDepth - 0.095, 1e-12);
        Near(straight[1].A.X, tipDepth - 0.065, 1e-12);
        Near(straight[2].A.X, tipDepth - 0.035, 1e-12);
        Near(straight[2].B.X, tipDepth - 0.010, 1e-12);
        foreach (var sg in straight) { Near(sg.A.Y, 0, 1e-15); Near(sg.B.Y, 0, 1e-15); Near(sg.A.Z, 0, 1e-15); }
    }

    [Fact]
    public void OpeningHugsThePart()
    {
        // Engaged fully (w = 1), a part of r 18 mm through the opening of a 12 mm channel: the lumen half-width where a
        // station of the part is equals the part's half-width (the kernel is 1 there and the max over stations wins):
        // h(a_j) = 12 + 1 · (18 − 12) · K(0) = 18 mm. The neutral art's inner surface (v = 1) at the opening therefore lies
        // at Y = ±18 mm, on the part's outline, neither a gap nor an overlap.
        var stations = new List<(double A, double Y, double Hw)> { (-0.02, 0, 0.018), (0.0, 0, 0.018), (0.02, 0, 0.018) };
        Near(SectionView.LumenHalfWidth(0.0, 0.012, stations, 1.0), 0.018, 1e-12);
        var segs = new List<(V3 A, V3 B, double R)> { (new V3(-0.06, 0, 0), new V3(0.04, 0, 0), 0.018) };
        var s = SectionView.Build(Channel(segs), SectionArt.Empty)!;
        var edge = s.Shapes.First(x => x.Group == SectionLayerGroup.ChannelUnder && !x.Filled);
        var atOpening = edge.Points.Where(p => Math.Abs(p.X) < 1e-9).ToList();
        Assert.NotEmpty(atOpening);
        foreach (var p in atOpening) Near(Math.Abs(p.Y), 0.018, 1e-9);
        // A wall point 2 rest radii out keeps its ring area: √(18² + (4 − 1)·12²) = √756 mm.
        Near(SectionView.WallRadius(2.0, 0.012, 0.018), Math.Sqrt(0.018 * 0.018 + 3 * 0.012 * 0.012), 1e-12);
    }

    [Fact]
    public void FoldsFlattenAndTheRootFadesIn()
    {
        // A fold 0.5 rest radii deep (v = 1.5): at stretch 1 it stays, at stretch 2 it keeps 1/4: 1 + 0.5 / 4 = 1.125.
        Near(SectionView.FlattenV(1.5, 1.0), 1.5);
        Near(SectionView.FlattenV(1.5, 2.0), 1.125);
        Near(SectionView.FlattenV(0.8, 3.0), 0.8);
        // The root fade over 0.6 radii (r = 10 mm -> 6 mm): 0 at the root, smoothstep(0.5) = 0.5 at 3 mm, 1 from 6 mm.
        Near(SectionView.RootFade(0.0, 0.010), 0.0);
        Near(SectionView.RootFade(0.003, 0.010), 0.5);
        Near(SectionView.RootFade(0.006, 0.010), 1.0);
        Near(SectionView.RootFade(0.050, 0.010), 1.0);
    }

    [Fact]
    public void BiggerPartDrawsBiggerAndStretchesMore()
    {
        // Two characters: a part 120 mm long r 15 mm and one 160 mm long r 20 mm, both 60 mm deep in the same channel.
        // Drawn: the body spans (length + cap) along X and 2 r across: 135 x 30 mm against 180 x 40 mm; the part asks
        // 15/12 = 1.25 and 20/12 = 1.667 of the rest width.
        static (double L, double H, SectionScene S) Body(double len, double r)
        {
            var segs = new List<(V3 A, V3 B, double R)> { (new V3(0.06 - len, 0, 0), new V3(0.06 - r, 0, 0), r) };
            var s = SectionView.Build(Channel(segs), SectionArt.Empty)!;
            // The body's fill is a row of quads (outline to centreline); the neutral part has nothing else filled.
            var body = s.Shapes.Where(x => x.Group == SectionLayerGroup.Part && x.Filled).SelectMany(x => x.Points).ToList();
            return (body.Max(p => p.X) - body.Min(p => p.X), body.Max(p => p.Y) - body.Min(p => p.Y), s);
        }
        var small = Body(0.120, 0.015);
        var big = Body(0.160, 0.020);
        // The link runs from 60 - len to 60 - r, so the capsule end sits at 60 mm in both: length = len - r + r = len.
        Near(small.L, 0.120, 1e-9);
        // Across: 2 r; the smooth outline may bulge a little at the capsule's shoulder (under 3 % of r each side).
        Near(small.H, 0.030, 0.03 * 0.030);
        Near(big.L, 0.160, 1e-9);
        Near(big.H, 0.040, 0.03 * 0.040);
        Near(small.S.PartToRest, 1.25, 1e-12);
        Near(big.S.PartToRest, 0.020 / 0.012, 1e-12);
        Assert.True(big.S.StretchMax > small.S.StretchMax + 0.3);
        Near(small.S.DepthShare, 0.5, 1e-12);
        Near(big.S.DepthShare, 0.5, 1e-12);
    }

    [Fact]
    public void UpFollowsTheArtsBodyDirection()
    {
        // Axis +y with the front also +y: the front lies along the axis, so the next candidate (the body's up, +z) is used.
        var input = new SectionInput("ch", V3.Zero, new V3(0, 1, 0), 0.1, 0.01, "op", Array.Empty<(V3, V3, double)>(), 1, true,
            BodyUp: new V3(0, 0, 2), BodyFront: new V3(0, 3, 0));
        var up = SectionView.UpOf(input, "body_front")!.Value;
        Near(up.X, 0); Near(up.Y, 0); Near(up.Z, 1);
        // A front tilted 60 deg off the axis keeps its perpendicular part: (0, 0.5, 0.866) -> (0, 0, 1).
        var tilted = input with { BodyFront = new V3(0, 0.5, Math.Sqrt(0.75)) };
        var t = SectionView.UpOf(tilted, "body_front")!.Value;
        Near(t.Z, 1.0, 1e-12);
    }

    // ---- the art schema ----

    private const string ArtJson = """
    {
      "version": 1,
      "channels": [
        { "ids": ["ch", "other"], "up": "head_up", "rest_lumen": 0.5, "stretch_full": 3, "backdrop": "receiver",
          "axis_curve": [[0, 0], [1, 0.4]],
          "layers": [
            { "shape": "polygon", "points": [[0, 1], [1, 1], [1, 2], [0, 2]], "fill": "#806040", "stretch_fill": "#ff0000", "mirror": true },
            { "shape": "ellipse", "center": [0.5, 0], "radii": [0.1, 0.3], "fill": "#102030", "z": "over" },
            { "shape": "polyline", "points": [[-1, 1, "open"], [0, 1]], "stroke": "#ffffff", "width": 2, "repeat": {"count": 3, "step": 0.1} },
            { "shape": "triangle", "points": [[0, 0], [1, 0], [0, 1]], "fill": "#000000" },
            { "shape": "polygon", "points": [[0, 0], [1, 0]], "fill": "#000000" },
            { "shape": "polyline", "points": [[0, 0], [1, 0]] }
          ] }
      ],
      "parts": [
        { "ops": ["op"], "profile": [[0, 1], [1, 1, "tip"], [0, 0, "tip"]], "fill": "#e0c0a0", "stroke": "#ffffff", "capture": true,
          "layers": [ { "shape": "polyline", "points": [[0, 0], [0.5, 0, "tip"]], "stroke": "#a04040", "when": "engaged" } ] },
        { "ops": [] }
      ]
    }
    """;

    [Fact]
    public void ArtParsesTheSchemaAndDropsWhatBreaksIt()
    {
        using var doc = JsonDocument.Parse(ArtJson);
        var art = SectionArt.Parse(doc.RootElement);
        Assert.Single(art.Channels);
        Assert.Single(art.Parts);
        var ch = art.ChannelFor("other");
        Assert.Equal("head_up", ch.Up);
        Near(ch.RestLumen, 0.5);
        Near(ch.StretchFull, 3);
        // The backdrop word is kept on a channel; the neutral channel and a part have none.
        Assert.Equal("receiver", ch.Backdrop);
        Assert.Null(SectionArt.FallbackChannel.Backdrop);
        Assert.Null(art.PartFor("op").Backdrop);
        using var odd = JsonDocument.Parse("""{"channels": [{"ids": ["x"], "backdrop": "face", "layers": []}]}""");
        Assert.Null(SectionArt.Parse(odd.RootElement).ChannelFor("x").Backdrop);
        // "capture": true is kept on a part only; a channel, the neutral part and a non-true value have none.
        Assert.True(art.PartFor("op").Capture);
        Assert.False(ch.Capture);
        Assert.False(SectionArt.FallbackPart.Capture);
        using var oddPart = JsonDocument.Parse("""{"parts": [{"ops": ["y"], "capture": "yes", "layers": []}], "channels": [{"ids": ["z"], "capture": true, "layers": []}]}""");
        Assert.False(SectionArt.Parse(oddPart.RootElement).PartFor("y").Capture);
        Assert.False(SectionArt.Parse(oddPart.RootElement).ChannelFor("z").Capture);
        // Three layers survive: an unknown shape, a polygon of two points and a line without a stroke are dropped.
        Assert.Equal(3, ch.Layers.Count);
        Assert.True(ch.Layers[0].Mirror);
        Assert.True(ch.Layers[1].Over);
        Assert.Equal(SectionShapeKind.Ellipse, ch.Layers[1].Shape);
        Assert.Equal(3, ch.Layers[2].RepeatCount);
        Assert.Equal(SectionAlong.Open, ch.Layers[2].Points[0].Along);
        Assert.Equal(new SectionColor(0x80 / 255.0, 0x60 / 255.0, 0x40 / 255.0), ch.Layers[0].Fill);
        Assert.True(art.HasChannel("ch"));
        Assert.False(art.HasChannel("nope"));
        Assert.Same(SectionArt.FallbackChannel, art.ChannelFor("nope"));
        Assert.Same(SectionArt.FallbackPart, art.PartFor("nope"));
        Assert.Equal(SectionWhen.Engaged, art.PartFor("op").Layers[0].When);
        Assert.Equal(SectionAlong.Tip, art.PartFor("op").Profile[1].Along);
        // Colours: #rrggbbaa carries alpha, anything else is no colour.
        Assert.Equal(new SectionColor(1, 0, 0, 0x80 / 255.0), SectionColor.Parse("#ff000080"));
        Assert.Null(SectionColor.Parse("red"));
        Assert.Null(SectionColor.Parse("#ggg000"));
        // Not an object: nothing.
        using var bad = JsonDocument.Parse("[1, 2]");
        Assert.Empty(SectionArt.Parse(bad.RootElement).Channels);
    }

    [Fact]
    public void ArtRestShareAndStretchColourApply()
    {
        // The art rests at half the declared 12 mm (6 mm); a part of r 9 mm asks 1.5 of it. With stretch_full 3 the
        // wall colour at the part (stretch ~1.5) lies about a quarter of the way to its stretch colour:
        // (1.5 - 1) / (3 - 1) = 0.25 -> red channel 0.502 + (1 - 0.502) * 0.25 = 0.627 (the sample next to a station
        // opens 99.7 % of the excess, so a little less).
        using var doc = JsonDocument.Parse(ArtJson);
        var art = SectionArt.Parse(doc.RootElement);
        var segs = new List<(V3 A, V3 B, double R)> { (new V3(-0.05, 0, 0), new V3(0.06, 0, 0), 0.009) };
        var input = Channel(segs) with { HeadUp = new V3(0, 1, 0) };
        var scene = SectionView.Build(input, art)!;
        Assert.True(scene.ChannelArt);
        Assert.True(scene.PartArt);
        Near(scene.RestRadiusM, 0.006);
        Near(scene.PartToRest, 1.5, 1e-12);
        var wall = scene.Shapes.First(s => s.Group == SectionLayerGroup.ChannelUnder && s.Filled);
        int at = Enumerable.Range(0, wall.Points.Count).Where(i => wall.Points[i].X > 0.02 && wall.Points[i].X < 0.04).First();
        Assert.InRange(wall.Colors[at].R, 0.62, 0.6275);
        // The engaged-only part layer is drawn now, and not when apart.
        Assert.Contains(scene.Shapes, s => s.Group == SectionLayerGroup.Part && !s.Filled && s.Colors[0].R > 0.6 && s.Colors[0].G < 0.3);
        var apart = SectionView.Build(input with { Engaged = false, Engagement = 0 }, art)!;
        Assert.DoesNotContain(apart.Shapes, s => s.Group == SectionLayerGroup.Part && !s.Filled && s.Colors[0].R > 0.6 && s.Colors[0].G < 0.3);
        // The ellipse layer lies above the part.
        Assert.Contains(scene.Shapes, s => s.Group == SectionLayerGroup.ChannelOver);
    }

    [Fact]
    public void LayoutTakesTheFirstCornerNoHudPanelCovers()
    {
        // View 1600 x 900, window 420 x 320, margin 16:
        //   BR (1600 - 420 - 16, 900 - 320 - 16) = (1164, 564); TR (1164, 16); BL (16, 564); TL (16, 16).
        const double vw = 1600, vh = 900, w = 420, h = 320, m = 16;
        Assert.Equal((1164.0, 564.0), SectionViewLayout.CornerAt(SectionCorner.BottomRight, vw, vh, w, h, m));
        Assert.Equal((1164.0, 16.0), SectionViewLayout.CornerAt(SectionCorner.TopRight, vw, vh, w, h, m));
        Assert.Equal((16.0, 564.0), SectionViewLayout.CornerAt(SectionCorner.BottomLeft, vw, vh, w, h, m));
        Assert.Equal((16.0, 16.0), SectionViewLayout.CornerAt(SectionCorner.TopLeft, vw, vh, w, h, m));
        var none = Array.Empty<AnimaNative.Hud.HudRect>();
        Assert.Equal(SectionCorner.BottomRight, SectionViewLayout.FreeCorner(none, vw, vh, w, h, m, null));
        // A panel in the bottom-right (x 1200..1600, y 500..900) covers BR (1164..1584, 564..884), not TR (y 16..336).
        var people = new[] { new AnimaNative.Hud.HudRect(1200, 500, 400, 400) };
        Assert.Equal(SectionCorner.TopRight, SectionViewLayout.FreeCorner(people, vw, vh, w, h, m, null));
        // A right column (x 1100..1600) covers BR and TR => BL.
        var column = new[] { new AnimaNative.Hud.HudRect(1100, 0, 500, 900) };
        Assert.Equal(SectionCorner.BottomLeft, SectionViewLayout.FreeCorner(column, vw, vh, w, h, m, null));
        // A panel that only touches the window's right edge (x = 1584) does not cover it.
        var edge = new[] { new AnimaNative.Hud.HudRect(1584, 0, 16, 900) };
        Assert.Equal(SectionCorner.BottomRight, SectionViewLayout.FreeCorner(edge, vw, vh, w, h, m, null));
        // The current corner stays while it is free (no hop back to BR once the panel is gone).
        Assert.Equal(SectionCorner.TopRight, SectionViewLayout.FreeCorner(none, vw, vh, w, h, m, SectionCorner.TopRight));
        // Every corner covered: none (the window stays where it is).
        Assert.Null(SectionViewLayout.FreeCorner(new[] { new AnimaNative.Hud.HudRect(0, 0, 1600, 900) }, vw, vh, w, h, m, SectionCorner.TopRight));
    }

    [Fact]
    public void LayoutClampsADraggedWindowAndFindsItsTitleBar()
    {
        // (1500, -20) in a 1600 x 900 view: x <= 1600 - 420 = 1180, y >= 0.
        Assert.Equal((1180.0, 0.0), SectionViewLayout.Clamp(1500, -20, 1600, 900, 420, 320));
        Assert.Equal((300.0, 200.0), SectionViewLayout.Clamp(300, 200, 1600, 900, 420, 320));
        // Window at (1164, 564), title bar 24 px: y 564..588 (bottom edge outside), x 1164..1584.
        Assert.True(SectionViewLayout.OnTitleBar(1170, 570, 1164, 564, 420, 24));
        Assert.False(SectionViewLayout.OnTitleBar(1170, 588, 1164, 564, 420, 24));
        Assert.False(SectionViewLayout.OnTitleBar(1163, 570, 1164, 564, 420, 24));
        Assert.False(SectionViewLayout.OnTitleBar(1584, 570, 1164, 564, 420, 24));
    }

    [Fact]
    public void APartPictureIsPlannedSideOnAlongItsChainAndCutAroundIt()
    {
        // Two links of 30 mm along +X from the origin, drawn radius 10 mm, up (0.6, 0.8, 0) -> square to X: (0, 1, 0).
        var segs = new List<(V3 A, V3 B, double R)> { (new V3(0, 0, 0), new V3(0.03, 0, 0), 0.01), (new V3(0.03, 0, 0), new V3(0.06, 0, 0), 0.01) };
        var plan = SectionBackdrop.PlanPart(segs, new V3(0.6, 0.8, 0), 0.01);
        Assert.NotNull(plan);
        var (shot, cut) = plan!.Value;
        // Length = 60 + 10 mm; cut radius 1.6 x 10 = 16 mm; fade 0.6 x 10 = 6 mm.
        Assert.Equal(0.07, cut.LengthM, 9);
        Assert.Equal(0.016, cut.RadiusM, 9);
        Assert.Equal(0.006, cut.FadeM, 9);
        Assert.Equal(new V3(1, 0, 0), shot.Right);
        Assert.Equal(0, (shot.Up - new V3(0, 1, 0)).Length(), 9);
        Assert.Equal(0, (shot.Back - new V3(0, 0, 1)).Length(), 9);
        // X -5 .. 70 + 1.5 x 10 = 85 mm = 90 mm, height 2 x 1.2 x 16 = 38.4 mm; 1024 / 0.09 = 11378 > 4000 px/m -> 4000:
        // 360 x ceil(153.6) = 154 px; the width follows the aspect: half width 19.2 x 360 / 154 mm around 40 mm.
        Assert.Equal(360, shot.WidthPx);
        Assert.Equal(154, shot.HeightPx);
        Assert.Equal(0.04 - 0.0192 * 360 / 154.0, shot.MinX, 9);
        // The slab: near 3 - 0.016, far 3 + 0.016; the camera on the picture's centre, 3 m along Back.
        Assert.Equal(2.984, shot.NearM, 9);
        Assert.Equal(3.016, shot.FarM, 9);
        Assert.Equal(0, (shot.CameraPosition - new V3(0.04, 0, 3)).Length(), 9);
        // Root and tip end on one picture row (77 = half of 154), 70 mm apart in pixels.
        var r = SectionBackdrop.PixelOfWorld(shot, new V3(0, 0, 0));
        var t = SectionBackdrop.PixelOfWorld(shot, new V3(0.07, 0, 0));
        Assert.Equal(77, r.Y, 9);
        Assert.Equal(77, t.Y, 9);
        Assert.Equal(0.07 * shot.PxPerM, t.X - r.X, 9);

        // The cut: opaque everywhere before; nothing left of the root, a partial fade just after it, full beyond the
        // 6 mm fade (24 px), nothing beyond 16 mm (64 px) from the axis.
        var px = new byte[shot.WidthPx * shot.HeightPx * 4];
        for (int i = 3; i < px.Length; i += 4) px[i] = 255;
        SectionBackdrop.CutPart(px, shot.WidthPx, shot.HeightPx, shot, cut);
        byte A(int x, int y) => px[(y * shot.WidthPx + x) * 4 + 3];
        Assert.Equal(0, A(10, 77));
        Assert.InRange(A(30, 77), 1, 254);
        Assert.Equal(255, A(100, 77));
        Assert.Equal(255, A(100, 77 + 60));
        Assert.Equal(0, A(100, 77 + 70));
        Assert.Equal(0, A(100, 77 - 70));
    }

    [Fact]
    public void APartPicturesOutlineIsMeasuredAboveAndBelowFromItsPixels()
    {
        // The shot of the planning test (360 x 154 px, root at row 77; PxPerM = 154 / 38.4 mm = 4010.4 because the height
        // was rounded up, root column rx = 4.883 mm x 4010.4 = 19.58): rows 60 .. 100 opaque from the root's column to
        // column 289. Length = (289 + 1 - rx) / PxPerM.
        // Above: the top row's centre 77 - 60.5 = 16.5 px off the axis row, + 0.5 = 17 px; below: 100.5 - 77 + 0.5 = 24 px.
        var segs = new List<(V3 A, V3 B, double R)> { (new V3(0, 0, 0), new V3(0.03, 0, 0), 0.01), (new V3(0.03, 0, 0), new V3(0.06, 0, 0), 0.01) };
        var (shot, cut) = SectionBackdrop.PlanPart(segs, new V3(0, 1, 0), 0.01)!.Value;
        var px = new byte[shot.WidthPx * shot.HeightPx * 4];
        var (rx, _) = SectionBackdrop.PixelOf(shot, new S2(0, 0));
        Assert.Equal(19.58, rx, 2);
        for (int y = 60; y <= 100; y++)
            for (int x = (int)Math.Ceiling(rx); x < 290; x++) px[(y * shot.WidthPx + x) * 4 + 3] = 255;
        var outline = SectionBackdrop.MeasureProfile(px, shot.WidthPx, shot.HeightPx, shot, cut, 10)!;
        Assert.Equal((290 - rx) / shot.PxPerM, outline.LengthM, 9);
        Assert.False(outline.Clipped);
        var prof = outline.Stations;
        Assert.Equal(11, prof.Count);
        Assert.Equal(17 / shot.PxPerM, prof[5].UpM, 9);
        Assert.Equal(24 / shot.PxPerM, prof[5].DownM, 9);
        // The root station lies inside the 6 mm (24 px) fade; share 0.1 = 27 px is past it, the root copies it.
        Assert.Equal(17 / shot.PxPerM, prof[0].UpM, 9);
        // The last station reads the last opaque column (289): the block's full height.
        Assert.Equal(24 / shot.PxPerM, prof[10].DownM, 9);
        // A mesh that runs out of the picture: clipped.
        for (int y = 60; y <= 100; y++)
            for (int x = 290; x < shot.WidthPx; x++) px[(y * shot.WidthPx + x) * 4 + 3] = 255;
        Assert.True(SectionBackdrop.MeasureProfile(px, shot.WidthPx, shot.HeightPx, shot, cut, 10)!.Clipped);
        // Nothing opaque: no outline.
        Assert.Null(SectionBackdrop.MeasureProfile(new byte[px.Length], shot.WidthPx, shot.HeightPx, shot, cut, 10));
    }

    [Fact]
    public void AMeasuredPartIsDrawnToItsOutlineAndTheWallLiesOnIt()
    {
        // Axis +X from the opening, depth 120 mm, radius 8 mm (rest lumen 1 -> rest 8 mm); a straight part of links
        // 40 + 40 mm (r 10 mm). Measured: the mesh is 95 mm long (its end 15 mm past the last joint, at x = 55 mm, not
        // the capsule end at 50 mm); 12 mm above, 8 mm below the axis at every share -> centre +2 mm off the axis,
        // half-width 10 mm, i.e. the stations at Y = +2 mm with hw 10 mm.
        var segs = new List<(V3, V3, double)> { (new V3(-0.04, 0, 0), new V3(0, 0, 0), 0.01), (new V3(0, 0, 0), new V3(0.04, 0, 0), 0.01) };
        var prof = Enumerable.Range(0, 25).Select(i => (i / 24.0, 0.012, 0.008)).ToList();
        var input = new SectionInput("ch", V3.Zero, new V3(1, 0, 0), 0.12, 0.008, "op", segs, 1, true,
            BodyFront: new V3(0, 1, 0), PartOutline: new SectionPartOutline(0.095, prof));
        var scene = SectionView.Build(input, SectionArt.Empty)!;
        Assert.True(scene.Measured);
        Near(scene.Tip.X, 0.055, 1e-9);
        Near(scene.Tip.X - scene.Root.X, 0.095, 1e-9);
        // The drawn outline crosses every measured station at +12 / -8 mm (the tip end left out).
        Assert.InRange(scene.OutlineDevM, 0, 1e-6);
        // Engaged with weight 1: the lumen is the part's half-width (10 mm) around its centre (+2 mm) from the opening to
        // the widest station near the tip; the centre follows the stations up to the kernel's rounding between them
        // (under 0.1 mm here).
        Assert.True(scene.LumenStations > 5);
        Assert.InRange(scene.LumenGapM, 0, 1e-4);
        // The frame holds the measured edges: +12 mm above, -8 mm below.
        Assert.True(scene.MaxY >= 0.012 - 1e-9 && scene.MinY <= -0.008 + 1e-9);
        // Without the measurement: the rig radius (10 mm both sides of the axis).
        var plain = SectionView.Build(input with { PartOutline = null }, SectionArt.Empty)!;
        Assert.False(plain.Measured);
        Near(plain.Tip.X, 0.05, 1e-9);
        Assert.Equal(0, plain.OutlineDevM);
    }
}
