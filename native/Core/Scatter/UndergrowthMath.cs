using System;
using System.Collections.Generic;

namespace AnimaNative.Scatter;

/// <summary>
/// The pure half of the undergrowth layer's placement: the 64 m cell raster around the anchor, the per-cell seed and
/// the shade hash of a point. Vector-checked against shared/test-vectors/undergrowth.json
/// (native/tests/UndergrowthVectorTests.cs). What grows on a point — the styles, elements, colours and the fade —
/// is <see cref="UndergrowthStyles"/>; the art is <see cref="UndergrowthArt"/> (terrain look stage 4a).
/// </summary>
public static class UndergrowthMath
{
    private const int MaxCellsPerAxis = 32;

    public static string CellKey(int cx, int cz) => $"{cx},{cz}";

    public static string CellSeed(string areaId, int cx, int cz) => $"terrain:undergrowth:{areaId}:{cx},{cz}";

    /// <summary><c>wantedUndergrowthCells</c>: cells whose square lies within the radius, nearest first,
    /// ties by key (string order).</summary>
    public static List<(int Cx, int Cz)> WantedCells(double x, double z, double radiusM = ScatterLod.UgCellRadiusM)
    {
        var result = new List<(int, int)>();
        if (!double.IsFinite(x) || !double.IsFinite(z) || !(radiusM >= 0)) return result;
        double cell = ScatterLod.UgCellM;
        int firstX = (int)Math.Floor((x - radiusM) / cell), lastX = (int)Math.Floor((x + radiusM) / cell);
        int firstZ = (int)Math.Floor((z - radiusM) / cell), lastZ = (int)Math.Floor((z + radiusM) / cell);
        if (lastX - firstX > MaxCellsPerAxis || lastZ - firstZ > MaxCellsPerAxis) return result;
        double reach = radiusM * radiusM;
        var hits = new List<(string Key, double D2, int Cx, int Cz)>();
        for (int cz = firstZ; cz <= lastZ; cz += 1)
        {
            double dz = Math.Max(Math.Max(cz * cell - z, 0), z - (cz + 1) * cell);
            for (int cx = firstX; cx <= lastX; cx += 1)
            {
                double dx = Math.Max(Math.Max(cx * cell - x, 0), x - (cx + 1) * cell);
                double d2 = dx * dx + dz * dz;
                if (d2 > reach) continue;
                hits.Add((CellKey(cx, cz), d2, cx, cz));
            }
        }
        hits.Sort((a, b) => a.D2 != b.D2 ? a.D2.CompareTo(b.D2) : string.CompareOrdinal(a.Key, b.Key));
        foreach (var h in hits) result.Add((h.Cx, h.Cz));
        return result;
    }

    /// <summary><c>undergrowthShade</c>: a [0, 1) hash of the instance's float32 position (centimetres).</summary>
    public static double Shade(double x, double z)
    {
        double xv = Js.Fround(x), zv = Js.Fround(z);
        if (!double.IsFinite(xv) || !double.IsFinite(zv)) return 0.5;
        int xi = Js.ToInt32(Js.Round(xv * 100));
        int zi = Js.ToInt32(Js.Round(zv * 100));
        return ScatterLod.InstanceHash(unchecked(xi * 73856093 ^ zi * 19349663));
    }
}
