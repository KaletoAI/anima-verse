using System;
using System.Collections.Generic;

namespace AnimaNative.Figures;

/// <summary>
/// One still picture behind a section drawing, planned in the drawing's own frame (metres; X along the channel axis from
/// its opening, Y the drawing's up): the rectangle it covers and its pixel size, plus the orthographic camera that takes
/// it — centred on the rectangle, looking at the section plane along −<see cref="Back"/> with <see cref="Right"/> = the
/// axis and <see cref="Up"/> = the drawing's up, so one metre of the picture is one metre of the drawing.
/// </summary>
public readonly record struct SectionBackdropShot(
    V3 Opening, V3 Right, V3 Up, V3 Back, V3 CameraPosition,
    double MinX, double MinY, double MaxX, double MaxY, int WidthPx, int HeightPx,
    double NearM = SectionBackdrop.NearM, double FarM = SectionBackdrop.FarM)
{
    /// <summary>Picture pixels per metre (the same along both sides).</summary>
    public double PxPerM => WidthPx / (MaxX - MinX);
    public double HalfWidthM => 0.5 * (MaxX - MinX);
    public double HalfHeightM => 0.5 * (MaxY - MinY);
}

/// <summary>The cut-out of a part picture (<see cref="SectionBackdrop.PlanPart"/>): root → tip end length, the radius kept
/// around the axis, the fade-in at the root (metres).</summary>
/// <summary>A part's outline measured from its picture (<see cref="SectionBackdrop.MeasureProfile"/>): the length from the
/// root to the mesh's end, the half-widths above and below the axis at shares of it, and whether the mesh ran out of the
/// picture (then the length is a lower bound).</summary>
public sealed record SectionPartOutline(double LengthM, IReadOnlyList<(double Share, double UpM, double DownM)> Stations, bool Clipped = false);

public readonly record struct SectionPartCut(double LengthM, double RadiusM, double FadeM);

/// <summary>
/// The geometry of the section view's backdrop (Godot-free): where the picture goes and where a point lands in it, and
/// the comic finish (<see cref="Ink"/>) applied to the read-back pixels. The picture is planned once, when the drawing of
/// a channel that asks for a backdrop starts; it is anchored in the drawing's frame, which is the channel's own frame, so
/// it moves with the drawing while the figures move.
/// </summary>
public static class SectionBackdrop
{
    /// <summary>The picture covers the framed view grown by this factor about its centre (room for the view to ease).</summary>
    public const double Grow = 2.2;
    /// <summary>The largest side of the picture in pixels.</summary>
    public const int MaxPx = 1024;
    /// <summary>How far in front of the section plane the camera stands (metres); near and far planes follow from it.</summary>
    public const double CameraDistanceM = 3.0;
    public const double NearM = 0.05;
    public const double FarM = 6.0;

    /// <summary>
    /// The shot for a drawing of <paramref name="input"/> framed by <paramref name="view"/> in a picture of
    /// <paramref name="widthPx"/> × <paramref name="heightPx"/> (the section window's picture): the view's metre rectangle
    /// grown by <see cref="Grow"/>, at the view's pixel density (at most <see cref="MaxPx"/> on the longer side). Null for
    /// a degenerate axis or view.
    /// </summary>
    public static SectionBackdropShot? Plan(SectionInput input, string up, SectionViewBox view, double widthPx, double heightPx)
    {
        if (!(view.Scale > 0) || !double.IsFinite(view.Scale) || !(widthPx > 0) || !(heightPx > 0)) return null;
        if (SectionView.UpOf(input, up) is not { } y) return null;
        var u = input.Axis.Normalized();
        var back = u.Cross(y);
        double halfW = 0.5 * widthPx / view.Scale * Grow, halfH = 0.5 * heightPx / view.Scale * Grow;
        double longer = Math.Max(widthPx, heightPx) * Grow;
        double k = longer > MaxPx ? MaxPx / longer : 1.0;
        int w = Math.Max(16, (int)Math.Round(widthPx * Grow * k));
        int h = Math.Max(16, (int)Math.Round(heightPx * Grow * k));
        // The vertical extent is the camera's size; the horizontal one follows the picture's aspect exactly.
        halfW = halfH * w / h;
        var centre = input.Opening + u * view.CenterX + y * view.CenterY;
        return new SectionBackdropShot(input.Opening, u, y, back, centre + back * CameraDistanceM,
            view.CenterX - halfW, view.CenterY - halfH, view.CenterX + halfW, view.CenterY + halfH, w, h);
    }

    /// <summary>The cut-out radius of a part picture in drawn radii (across the part and in depth, around its axis).</summary>
    public const double PartCutRadius = 1.6;
    /// <summary>The part picture fades in over this many drawn radii from its root, like the drawn part.</summary>
    public const double PartFadeRadius = 0.6;
    /// <summary>Room beyond the part's tip, in drawn radii.</summary>
    public const double PartTipRoom = 1.5;
    /// <summary>The densest part picture (pixels per metre).</summary>
    public const double PartMaxPxPerM = 4000;

    /// <summary>
    /// The shot of a part picture (§ A1.10 part <c>capture</c>): the owner's own mesh, side-on to the part's chain, in the
    /// part's frame — <see cref="SectionBackdropShot.Opening"/> is the chain's root, X runs root → tip end (the last link's
    /// end plus <paramref name="radius"/>, the capsule end), Y is <paramref name="up"/> made square to it. The camera only
    /// sees a slab of ±<see cref="PartCutRadius"/> radii around the chain (its near and far planes), the picture spans the
    /// same across it, so what is left of the body is the part and what touches its root. The drawing lays the picture on
    /// the straight drawn part root on root: the drawn length is the links' lengths plus the radius, which is
    /// <see cref="SectionPartCut.LengthM"/>. Null for an empty or degenerate chain.
    /// </summary>
    public static (SectionBackdropShot Shot, SectionPartCut Cut)? PlanPart(IReadOnlyList<(V3 A, V3 B, double R)> segments, V3 up, double radius)
    {
        if (segments.Count == 0 || !(radius > 0) || !double.IsFinite(radius)) return null;
        var root = segments[0].A;
        var last = segments[^1];
        var lastDir = last.B - last.A;
        if (!(lastDir.Length() > 1e-9)) return null;
        lastDir = lastDir.Normalized();
        double len = radius;
        foreach (var sg in segments) len += (sg.B - sg.A).Length();
        var dir = last.B + lastDir * radius - root;
        if (!(dir.Length() > 1e-6)) return null;
        dir = dir.Normalized();
        var y = up - dir * up.Dot(dir);
        if (!(y.Length() > 1e-6))
        {
            var any = Math.Abs(dir.Y) < 0.9 ? new V3(0, 1, 0) : new V3(1, 0, 0);
            y = any - dir * any.Dot(dir);
        }
        y = y.Normalized();
        var back = dir.Cross(y);
        double cut = PartCutRadius * radius;
        double minX = -0.5 * radius, maxX = len + PartTipRoom * radius, halfH = 1.2 * cut;
        double ppm = Math.Min(PartMaxPxPerM, MaxPx / Math.Max(maxX - minX, 2 * halfH));
        // (A hair under a whole pixel rounds down: 0.08 m × 4000 px/m is 320 px, not 321.)
        int w = Math.Max(16, (int)Math.Ceiling((maxX - minX) * ppm - 1e-6));
        int h = Math.Max(16, (int)Math.Ceiling(2 * halfH * ppm - 1e-6));
        // The height is the camera's size; the width follows the picture's aspect exactly (as in Plan).
        double cx = 0.5 * (minX + maxX), halfW = halfH * w / h;
        var shot = new SectionBackdropShot(root, dir, y, back, root + dir * cx + back * CameraDistanceM,
            cx - halfW, -halfH, cx + halfW, halfH, w, h, CameraDistanceM - cut, CameraDistanceM + cut);
        return (shot, new SectionPartCut(len, cut, PartFadeRadius * radius));
    }

    /// <summary>
    /// Cut a part picture out (in place, RGBA8 row-major as <see cref="Ink"/> returns it): nothing in front of the root
    /// (X &lt; 0), a smooth fade-in over <see cref="SectionPartCut.FadeM"/> from it, nothing farther than
    /// <see cref="SectionPartCut.RadiusM"/> from the axis (a 2 px soft edge). Alpha is multiplied, colours stay.
    /// </summary>
    public static void CutPart(byte[] rgba, int w, int h, SectionBackdropShot shot, SectionPartCut cut)
    {
        var (rx, ry) = PixelOf(shot, new S2(0, 0));
        double ppm = shot.PxPerM, fade = Math.Max(1e-9, cut.FadeM * ppm), rad = cut.RadiusM * ppm;
        for (int y = 0; y < h; y++)
        {
            double dy = Math.Abs(y + 0.5 - ry);
            double ay = dy >= rad ? 0 : dy > rad - 2 ? (rad - dy) / 2 : 1;
            for (int x = 0; x < w; x++)
            {
                int o = (y * w + x) * 4 + 3;
                if (rgba[o] == 0) continue;
                double dx = x + 0.5 - rx;
                double t = dx <= 0 ? 0 : dx >= fade ? 1 : dx / fade;
                double a = ay * t * t * (3 - 2 * t);
                rgba[o] = (byte)Math.Round(rgba[o] * a);
            }
        }
    }

    /// <summary>
    /// The outline of a cut part picture: its length, from the root to the last column holding an opaque pixel (alpha ≥
    /// 0.5; the mesh's real end, which the chain's capsule end only estimates — the shot leaves
    /// <see cref="PartTipRoom"/> radii beyond that), and at <paramref name="stations"/> + 1 even shares of that length the
    /// farthest opaque pixel above the axis row and the one below it, each plus half a pixel, in metres (above = towards the
    /// shot's up). The last station reads the last opaque column, the others the column their share falls in; stations
    /// inside the root fade take the first station after it. Null when no column right of the root is opaque. The drawing
    /// takes this as the part's outline (<see cref="SectionInput.PartOutline"/>).
    /// </summary>
    public static SectionPartOutline? MeasureProfile(byte[] rgba, int w, int h, SectionBackdropShot shot, SectionPartCut cut, int stations = 24)
    {
        var (rx, ry) = PixelOf(shot, new S2(0, 0));
        double ppm = shot.PxPerM, fade = cut.FadeM * ppm;
        bool Opaque(int x, int y) => rgba[(y * w + x) * 4 + 3] >= 128;
        int end = -1;
        for (int x = w - 1; x >= 0 && end < 0 && x + 1 > rx; x--)
            for (int y = 0; y < h; y++)
                if (Opaque(x, y)) { end = x; break; }
        if (end < 0) return null;
        double lengthPx = end + 1 - rx;
        var res = new List<(double, double, double)>(stations + 1);
        int firstAfterFade = -1;
        for (int i = 0; i <= stations; i++)
        {
            double share = (double)i / stations;
            double dx = share * lengthPx;
            int x = i == stations ? end : Math.Min(end, (int)Math.Floor(rx + dx));
            double up = 0, down = 0;
            if (x >= 0 && x < w)
                for (int y = 0; y < h; y++)
                {
                    if (!Opaque(x, y)) continue;
                    double d = y + 0.5 - ry;
                    if (d < 0) up = Math.Max(up, -d + 0.5);
                    else down = Math.Max(down, d + 0.5);
                }
            if (dx >= fade && firstAfterFade < 0) firstAfterFade = i;
            res.Add((share, up / ppm, down / ppm));
        }
        if (firstAfterFade > 0)
            for (int i = 0; i < firstAfterFade; i++) res[i] = (res[i].Item1, res[firstAfterFade].Item2, res[firstAfterFade].Item3);
        return new SectionPartOutline(lengthPx / ppm, res, end >= w - 1);
    }

    /// <summary>A drawing point (metres) in the picture's pixels (Y down, 0 at the top edge).</summary>
    public static (double X, double Y) PixelOf(SectionBackdropShot shot, S2 p)
        => ((p.X - shot.MinX) / (shot.MaxX - shot.MinX) * shot.WidthPx, (shot.MaxY - p.Y) / (shot.MaxY - shot.MinY) * shot.HeightPx);

    /// <summary>A world point projected orthographically into the picture's pixels (what the camera of the shot sees).</summary>
    public static (double X, double Y) PixelOfWorld(SectionBackdropShot shot, V3 p)
    {
        var d = p - shot.Opening;
        return PixelOf(shot, new S2(d.Dot(shot.Right), d.Dot(shot.Up)));
    }

    /// <summary>
    /// The comic finish of a read-back RGBA8 picture (row-major, <paramref name="w"/> × <paramref name="h"/>): the
    /// figure (alpha ≥ 0.5) is toned flat — its lightness pulled half way to one of <paramref name="bands"/> even bands
    /// and dimmed by <paramref name="dim"/> — and outlined in <paramref name="ink"/>: every pixel within
    /// <paramref name="outlinePx"/> outside the silhouette gets the ink, the silhouette's own rim pixels are darkened by
    /// half. Pixels far from the figure stay transparent. Returns a new array.
    /// </summary>
    public static byte[] Ink(byte[] rgba, int w, int h, (byte R, byte G, byte B) ink, int outlinePx = 2, int bands = 4, double dim = 0.86)
    {
        if (rgba.Length < w * h * 4) throw new ArgumentException("picture smaller than its size", nameof(rgba));
        var inside = new bool[w * h];
        for (int i = 0; i < w * h; i++) inside[i] = rgba[i * 4 + 3] >= 128;
        // Distance (in pixels, chessboard) to the silhouette, up to outlinePx: two passes of a small window.
        var near = new bool[w * h];
        int r = Math.Max(1, outlinePx);
        for (int y = 0; y < h; y++)
            for (int x = 0; x < w; x++)
            {
                if (inside[y * w + x]) continue;
                bool hit = false;
                for (int dy = -r; dy <= r && !hit; dy++)
                {
                    int yy = y + dy;
                    if (yy < 0 || yy >= h) continue;
                    for (int dx = -r; dx <= r; dx++)
                    {
                        int xx = x + dx;
                        if (xx < 0 || xx >= w || dx * dx + dy * dy > r * r) continue;
                        if (inside[yy * w + xx]) { hit = true; break; }
                    }
                }
                near[y * w + x] = hit;
            }
        var res = new byte[w * h * 4];
        for (int y = 0; y < h; y++)
            for (int x = 0; x < w; x++)
            {
                int i = y * w + x, o = i * 4;
                if (near[i])
                {
                    res[o] = ink.R; res[o + 1] = ink.G; res[o + 2] = ink.B; res[o + 3] = 255;
                    continue;
                }
                if (!inside[i]) continue;
                double cr = rgba[o] / 255.0, cg = rgba[o + 1] / 255.0, cb = rgba[o + 2] / 255.0;
                double lum = 0.299 * cr + 0.587 * cg + 0.114 * cb;
                double band = bands > 1 ? Math.Round(lum * (bands - 1)) / (bands - 1) : lum;
                double target = 0.5 * (lum + Math.Max(0.08, band));
                double k = lum > 1e-4 ? target / lum : 1.0;
                bool rim = (x > 0 && !inside[i - 1]) || (x + 1 < w && !inside[i + 1]) || (y > 0 && !inside[i - w]) || (y + 1 < h && !inside[i + w]);
                double f = k * dim * (rim ? 0.5 : 1.0);
                res[o] = (byte)Math.Clamp(Math.Round(cr * f * 255), 0, 255);
                res[o + 1] = (byte)Math.Clamp(Math.Round(cg * f * 255), 0, 255);
                res[o + 2] = (byte)Math.Clamp(Math.Round(cb * f * 255), 0, 255);
                res[o + 3] = 255;
            }
        return res;
    }
}
