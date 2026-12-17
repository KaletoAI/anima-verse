using System.Collections.Generic;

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
}
