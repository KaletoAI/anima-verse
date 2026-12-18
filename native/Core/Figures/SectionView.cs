using System;
using System.Collections.Generic;
using AnimaNative.Hud;

namespace AnimaNative.Figures;

/// <summary>
/// Orthonormal camera frame for the orthographic section view: placed at <see cref="Centre"/> on the cut plane
/// through the occupant's axis, looking along <c>-Back</c> so everything in front of the plane is clipped by the
/// camera's near plane. <c>Up</c> is the world's up inside the plane, so the picture never tilts with the axis.
/// </summary>
public readonly record struct SectionFrame(
    V3 Centre,
    V3 Right,
    V3 Up,
    V3 Back,
    double HalfHeightM);

/// <summary>
/// Pure geometry for the section view camera frame from a channel occupant's world-space segment chain.
/// </summary>
public static class SectionView
{
    public const double MinAxisLengthM = 1e-4;
    public const double VerticalCrossThreshold = 0.05;
    public const double DefaultHalfHeightM = 0.30;
    /// <summary>The half height a relation frame is widened to at most (<see cref="RelationFrame"/>); its least is the default.</summary>
    public const double MaxHalfHeightM = 0.60;
    /// <summary>Room left around the tip and the opening in a relation frame.</summary>
    public const double RelationMarginM = 0.06;
    /// <summary>Below this sine of the angle at the root between tip and opening the three points count as collinear.</summary>
    public const double CollinearSine = 0.05;
    /// <summary>
    /// The least share of the world's up a relation plane must hold to be cut along (the picture's up then tilts at most
    /// 60° off the vertical); a flatter plane is cut along the part's axis instead.
    /// </summary>
    public const double MinPlaneUpright = 0.5;
    /// <summary>The time constant (seconds) of the eased pan and zoom between two frames of the same pair.</summary>
    public const double EaseTimeS = 0.15;
    private const double MinBasisLength = 1e-6;

    /// <summary>
    /// Derive the cut-plane camera frame from the occupant's segment chain (<paramref name="segments"/> in world space),
    /// <paramref name="worldUp"/> and <paramref name="fallbackSide"/> (used when the axis is nearly parallel to
    /// <paramref name="worldUp"/>). Returns <c>null</c> when there are no segments or the frame degenerates.
    /// </summary>
    public static SectionFrame? Frame(
        IReadOnlyList<(V3 A, V3 B, double R)> segments,
        V3 worldUp,
        V3 fallbackSide,
        double halfHeightM = DefaultHalfHeightM)
    {
        if (segments is null || segments.Count == 0)
            return null;
        if (!double.IsFinite(halfHeightM) || halfHeightM <= 0.0)
            return null;

        V3 firstA = segments[0].A;
        V3 lastB = segments[segments.Count - 1].B;
        V3 span = lastB - firstA;
        double spanLen = span.Length();
        if (!double.IsFinite(spanLen) || spanLen < MinAxisLengthM)
            return null;

        V3 d = span * (1.0 / spanLen);

        V3 cross = d.Cross(worldUp);
        double crossLen = cross.Length();
        V3 n;
        if (double.IsFinite(crossLen) && crossLen >= VerticalCrossThreshold)
        {
            n = cross * (1.0 / crossLen);
        }
        else
        {
            double sideAlongAxis = fallbackSide.Dot(d);
            if (!double.IsFinite(sideAlongAxis))
                return null;
            V3 projected = fallbackSide - d * sideAlongAxis;
            double projLen = projected.Length();
            if (!double.IsFinite(projLen) || projLen < MinBasisLength)
                return null;
            n = projected * (1.0 / projLen);
        }

        // The picture stays upright: up is the world's up inside the cut plane, never the axis' own tilt.
        // In the cross branch right = up x n is the horizontal part of the axis (right·d > 0 by construction),
        // so the part's owner sits on the left; a near-vertical axis takes its side from the fallback alone.
        V3 centre = (firstA + lastB) * 0.5;
        V3 upRaw = worldUp - n * worldUp.Dot(n);
        double upLen = upRaw.Length();
        if (!double.IsFinite(upLen) || upLen < MinBasisLength)
            return null;

        V3 up = upRaw * (1.0 / upLen);
        V3 right = up.Cross(n);

        V3 back = n;
        return new SectionFrame(centre, right, up, back, halfHeightM);
    }

    /// <summary>
    /// The frame for a contact relation that is NOT engaged (no occupant yet): the plane through the part's root
    /// (<paramref name="root"/>), its tip (<paramref name="tip"/>) and the target opening's centre
    /// (<paramref name="opening"/>), centred between tip and opening, its half height widened so that both lie inside a
    /// picture of <paramref name="aspect"/> (width / height) with <see cref="RelationMarginM"/> to spare, clamped to
    /// [<see cref="DefaultHalfHeightM"/>, <see cref="MaxHalfHeightM"/>].
    /// The picture is as upright as the plane allows (up = the world's up inside the plane) and the owner stays on the
    /// LEFT as in <see cref="Frame"/>: right points along the part, root → tip (towards the opening while the part stands
    /// nearly upright in the picture). When the three points are nearly collinear (<see cref="CollinearSine"/>) — the tip
    /// at or in the opening, which is where an engaged frame takes over — or the plane lies flatter than
    /// <see cref="MinPlaneUpright"/>, the plane is the one
    /// <see cref="Frame"/> cuts along the part's axis (root → tip), centred on the point between tip and opening moved
    /// onto that plane.
    /// Null when the axis is shorter than <see cref="MinAxisLengthM"/> or no frame can be built.
    /// </summary>
    public static SectionFrame? RelationFrame(V3 root, V3 tip, V3 opening, V3 worldUp, V3 fallbackSide, double aspect)
    {
        if (!double.IsFinite(aspect) || aspect <= 0.0)
            return null;
        V3 axis = tip - root;
        double axisLen = axis.Length();
        if (!double.IsFinite(axisLen) || axisLen < MinAxisLengthM)
            return null;
        V3 toOpening = opening - root;
        double openingLen = toOpening.Length();
        if (!double.IsFinite(openingLen))
            return null;

        V3 right, up, back;
        V3 normal = axis.Cross(toOpening);
        double normalLen = normal.Length();
        V3 n = normalLen > 0.0 ? normal * (1.0 / normalLen) : V3.Zero;
        V3 upRaw = worldUp - n * worldUp.Dot(n);
        double upLen = upRaw.Length();
        bool inPlane = openingLen >= MinAxisLengthM && double.IsFinite(normalLen)
                       && normalLen >= CollinearSine * axisLen * openingLen
                       && double.IsFinite(upLen) && upLen >= MinPlaneUpright;
        if (inPlane)
        {
            up = upRaw * (1.0 / upLen);
            right = up.Cross(n);
            double side = right.Dot(axis) / axisLen;
            if (Math.Abs(side) < VerticalCrossThreshold)
                side = right.Dot(toOpening);
            if (side < 0.0)
            {
                n = n * -1.0;
                right = right * -1.0;
            }
            back = n;
        }
        else
        {
            if (Frame(new[] { (root, tip, 0.0) }, worldUp, fallbackSide) is not { } along)
                return null;
            right = along.Right;
            up = along.Up;
            back = along.Back;
        }

        // Centred between tip and opening — on the cut plane (the axis plane does not hold the opening).
        V3 centre = (tip + opening) * 0.5;
        centre = centre - back * (centre - root).Dot(back);
        V3 half = (opening - tip) * 0.5;
        double need = Math.Max(Math.Abs(half.Dot(up)), Math.Abs(half.Dot(right)) / aspect) + RelationMarginM;
        double halfHeight = Math.Clamp(need, DefaultHalfHeightM, MaxHalfHeightM);
        return new SectionFrame(centre, right, up, back, halfHeight);
    }

    /// <summary>
    /// One eased step from <paramref name="from"/> towards <paramref name="to"/> by <paramref name="k"/> (0 = stay, 1 = arrive):
    /// the centre and the half height move linearly, the orientation turns along the shortest rotation (slerp), so a
    /// change of the cut — the part entering or leaving the channel — glides instead of jumping.
    /// </summary>
    public static SectionFrame Ease(SectionFrame from, SectionFrame to, double k)
    {
        double t = double.IsFinite(k) ? Math.Clamp(k, 0.0, 1.0) : 1.0;
        if (t >= 1.0) return to;
        V3 centre = from.Centre + (to.Centre - from.Centre) * t;
        double half = from.HalfHeightM + (to.HalfHeightM - from.HalfHeightM) * t;
        var q = Orientation(from).Slerp(Orientation(to), t).ThreeNormalized();
        return new SectionFrame(centre, q.Rotate(new V3(1, 0, 0)), q.Rotate(new V3(0, 1, 0)), q.Rotate(new V3(0, 0, 1)), half);
    }

    /// <summary>The rotation whose columns are the frame's right, up and back.</summary>
    private static Quat Orientation(SectionFrame f)
        => RigMath.FromRotationMatrix(f.Right.X, f.Up.X, f.Back.X, f.Right.Y, f.Up.Y, f.Back.Y, f.Right.Z, f.Up.Z, f.Back.Z).ThreeNormalized();

    /// <summary>The share of the way <see cref="Ease"/> goes in <paramref name="dtS"/> seconds: 1 − e^(−dt / <see cref="EaseTimeS"/>).</summary>
    public static double EaseShare(double dtS)
        => double.IsFinite(dtS) && dtS > 0.0 ? 1.0 - Math.Exp(-dtS / EaseTimeS) : 0.0;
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
