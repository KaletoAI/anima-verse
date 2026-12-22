using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using AnimaNative.Scene;

namespace AnimaNative.World;

/// <summary>A point of a viaduct's line: world metres and the heading as a unit vector.</summary>
public readonly record struct RailPoint(double X, double Z, double DirX, double DirZ);

/// <summary>
/// Paket 6 stage 4: one row of the worldmap's <c>viaducts</c> (docs/schnittstellen-3d.md "Moving scenery") — finished geometry
/// of app/core/viaduct.py, nothing is decided here. The line is read by arc length; right of its direction = (−DirZ, DirX).
/// </summary>
public sealed class ViaductSpec
{
    public required string Id { get; init; }
    /// <summary>Everything but the trains: another key is another model.</summary>
    public required string ShapeKey { get; init; }
    public required string Style { get; init; }
    public required (double X, double Z)[] Line { get; init; }
    public required double DeckY { get; init; }
    public required double WidthM { get; init; }
    public required double ThickM { get; init; }
    public required double PillarSizeM { get; init; }
    public required (double X, double Z, double YawDeg)[] Pillars { get; init; }
    public required double[] Tracks { get; init; }
    public required TrainMotion[] Trains { get; init; }

    private double[]? _along;
    /// <summary>The arc length at every point of the line.</summary>
    public double[] Along => _along ??= Lengths();
    public double LengthM => Along[^1];

    private double[] Lengths()
    {
        var s = new double[Line.Length];
        for (int i = 1; i < s.Length; i++) s[i] = s[i - 1] + Math.Sqrt(Math.Pow(Line[i].X - Line[i - 1].X, 2) + Math.Pow(Line[i].Z - Line[i - 1].Z, 2));
        return s;
    }

    /// <summary>The line at arc length <paramref name="s"/>; beyond an end it runs on straight.</summary>
    public RailPoint At(double s)
    {
        int i = Array.BinarySearch(Along, s);
        if (i < 0) i = ~i;
        i = Math.Clamp(i, 1, Line.Length - 1);
        var (a, b) = (Line[i - 1], Line[i]);
        double leg = Along[i] - Along[i - 1], dx = (b.X - a.X) / leg, dz = (b.Z - a.Z) / leg, on = s - Along[i - 1];
        return new RailPoint(a.X + dx * on, a.Z + dz * on, dx, dz);
    }

    /// <summary>A point <paramref name="right"/> metres beside the line.</summary>
    public (double X, double Z) Beside(double s, double right)
    {
        var p = At(s);
        return (p.X - p.DirZ * right, p.Z + p.DirX * right);
    }

    /// <summary>The arc lengths of a car's two ends (rear, front in travel direction): car <paramref name="i"/> of a train whose nose
    /// has come <paramref name="headM"/>.</summary>
    public (double Rear, double Front) Car(TrainMotion m, double headM, int i)
    {
        double front = headM - i * m.CarM, rear = front - m.CarM;
        return m.Reverse ? (LengthM - rear, LengthM - front) : (rear, front);
    }

    /// <summary>How far (x, z) is from the part of the line a train covers now; infinite when none of it is on the line.</summary>
    public double DistanceToTrain(TrainMotion m, double headM, double x, double z)
    {
        double from = Math.Max(0, headM - m.Cars * m.CarM), to = Math.Min(LengthM, headM);
        if (to <= from) return double.PositiveInfinity;
        if (m.Reverse) (from, to) = (LengthM - to, LengthM - from);
        double best = double.PositiveInfinity;
        int n = Math.Max(1, (int)Math.Ceiling((to - from) / 6));
        for (int i = 0; i <= n; i++)
        {
            var (px, pz) = Beside(from + (to - from) * i / n, m.OffsetM);
            best = Math.Min(best, Math.Sqrt((px - x) * (px - x) + (pz - z) * (pz - z)));
        }
        return best;
    }

    /// <summary>The rows of a worldmap; a broken one is left out.</summary>
    public static List<ViaductSpec> Of(JsonElement map) => Json.Arr(map, "viaducts").Select(One).OfType<ViaductSpec>().ToList();

    private static ViaductSpec? One(JsonElement row)
    {
        static double[][] Rows(JsonElement e, string key, int n) => Json.Arr(e, key)
            .Where(p => p.ValueKind == JsonValueKind.Array && p.GetArrayLength() == n).Select(p => p.EnumerateArray().Select(v => v.GetDouble()).ToArray()).ToArray();
        string id = Json.Str(row, "id");
        var line = new List<(double X, double Z)>();
        foreach (var p in Rows(row, "line", 2))
            if (line.Count == 0 || Math.Abs(line[^1].X - p[0]) + Math.Abs(line[^1].Z - p[1]) > 1e-6) line.Add((p[0], p[1]));
        if (id.Length == 0 || line.Count < 2 || Json.NumOrNull(row, "deck_y") is not { } deck) return null;
        return new ViaductSpec
        {
            Id = id, Line = line.ToArray(), DeckY = deck, Style = Json.Str(row, "style"),
            ShapeKey = string.Join("|", row.EnumerateObject().Where(p => p.Name != "trains").Select(p => p.Value.GetRawText())),
            WidthM = Json.Num(row, "width_m", 6), ThickM = Json.Num(row, "thick_m", 1.2), PillarSizeM = Json.Num(row, "pillar_size_m", 1),
            Pillars = Rows(row, "pillars", 3).Select(p => (p[0], p[1], p[2])).ToArray(),
            Tracks = Json.Arr(row, "tracks").Select(v => v.GetDouble()).ToArray(),
            Trains = Json.Arr(row, "trains").Select(t => new TrainMotion(Json.Str(t, "id"), Json.Num(t, "offset_m"), True(t, "reverse"),
                Math.Max(1, Json.Num(t, "interval_s", 60)), Json.Num(t, "offset_s"), Math.Max(.1, Json.Num(t, "speed_mps", 10)), (int)Json.Num(t, "cars", 1),
                Json.Num(t, "car_m", 18), True(t, "lights"), True(t, "sound"), True(t, "shake_lights"), Json.Str(t, "color"), (int)Json.Num(t, "seed"))).ToArray(),
        };
    }

    private static bool True(JsonElement e, string key) => e.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.True;
}

/// <summary>What one hears of a passing train.</summary>
public static class TrainSoundMath
{
    public const double SoundMps = 343, FullM = 12, EndM = 260, Muffled = 0.35;

    /// <summary>The pitch at a radial speed (+ = it moves away from the listener).</summary>
    public static double Pitch(double awayMps) => SoundMps / (SoundMps + Math.Clamp(awayMps, -120, 120));

    /// <summary>The volume at a distance: full within 12 m, then falling with it, silent from 260 m on.</summary>
    public static double Volume(double distanceM)
        => distanceM >= EndM ? 0 : Math.Min(1, FullM / Math.Max(distanceM, 1e-3)) * Math.Min(1, (EndM - distanceM) / 60);
}
