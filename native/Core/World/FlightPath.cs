using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using AnimaNative.Scene;

namespace AnimaNative.World;

/// <summary>A point of a way with the unit direction it goes on in.</summary>
public readonly record struct FlightPoint(double X, double Y, double Z, double DirX, double DirY, double DirZ);

/// <summary>
/// Paket 6 stage 5: one row of the worldmap's <c>flights</c> (docs/schnittstellen-3d.md "Moving scenery") — the finished way of
/// app/core/flight.py, read by arc length. Where a vehicle is on it: <see cref="MotionMath.Flight"/>.
/// </summary>
public sealed class FlightSpec
{
    public required string Id { get; init; }
    /// <summary>The row as it came: another text is another flight path.</summary>
    public required string Raw { get; init; }
    public required string Kind { get; init; }
    public required (double X, double Y, double Z)[] Line { get; init; }
    public required FlightMotion Motion { get; init; }
    public required double BodyM { get; init; }
    public required bool Lights { get; init; }
    public required bool Sound { get; init; }
    public required string Color { get; init; }
    public SearchLightSpec? Search { get; init; }
    /// <summary>A blimp's screen: a <c>world_props</c> row at the origin and how much larger it hangs there.</summary>
    public JsonElement? Screen { get; init; }

    public bool Hovers => Kind is "drone" or "police_drone";

    private double[]? _along;
    public double[] Along => _along ??= Lengths();
    public double LengthM => Along[^1];

    private double[] Lengths()
    {
        var s = new double[Line.Length];
        for (int i = 1; i < s.Length; i++) s[i] = s[i - 1] + Distance(Line[i - 1], Line[i]);
        return s;
    }

    private static double Distance((double X, double Y, double Z) a, (double X, double Y, double Z) b)
        => Math.Sqrt((b.X - a.X) * (b.X - a.X) + (b.Y - a.Y) * (b.Y - a.Y) + (b.Z - a.Z) * (b.Z - a.Z));

    public FlightPoint At(double s)
    {
        int i = Array.BinarySearch(Along, s);
        if (i < 0) i = ~i;
        i = Math.Clamp(i, 1, Line.Length - 1);
        var (a, b) = (Line[i - 1], Line[i]);
        double leg = Along[i] - Along[i - 1], on = s - Along[i - 1];
        double dx = (b.X - a.X) / leg, dy = (b.Y - a.Y) / leg, dz = (b.Z - a.Z) / leg;
        return new FlightPoint(a.X + dx * on, a.Y + dy * on, a.Z + dz * on, dx, dy, dz);
    }

    /// <summary>How sharply the way bends to the right around <paramref name="s"/>, degrees over a body's length: what a vehicle leans into.
    /// The direction is taken one body before and behind, so it changes smoothly over the way's short legs.</summary>
    public (double DirX, double DirY, double DirZ, double BendDeg) Heading(double s)
    {
        double reach = Math.Max(BodyM, 1);
        FlightPoint P(double at) => At(Motion.Route == "loop" ? (at % LengthM + LengthM) % LengthM : Math.Clamp(at, 0, LengthM));
        var (a, b) = (P(s - reach), P(s + reach));
        double x = b.X - a.X, y = b.Y - a.Y, z = b.Z - a.Z, n = Math.Sqrt(x * x + y * y + z * z);
        if (n < 1e-6) { var p = At(s); return (p.DirX, p.DirY, p.DirZ, 0); }
        double bend = Math.Atan2(a.DirX * b.DirZ - a.DirZ * b.DirX, a.DirX * b.DirX + a.DirZ * b.DirZ) * 180 / Math.PI;
        return (x / n, y / n, z / n, bend / 2);
    }

    public static List<FlightSpec> Of(JsonElement map) => Json.Arr(map, "flights").Select(One).OfType<FlightSpec>().ToList();

    private static FlightSpec? One(JsonElement row)
    {
        string id = Json.Str(row, "id");
        var line = new List<(double X, double Y, double Z)>();
        foreach (var p in Json.Arr(row, "line"))
            if (p.ValueKind == JsonValueKind.Array && p.GetArrayLength() == 3 && (Json.Num(p[0]), Json.Num(p[1]), Json.Num(p[2])) is var q
                && (line.Count == 0 || Distance(line[^1], q) > 1e-6)) line.Add(q);
        int count = (int)Json.Num(row, "count", 1);
        double speed = Json.Num(row, "speed_mps");
        if (id.Length == 0 || line.Count < 2 || count < 1 || !(speed > 0)) return null;
        SearchLightSpec? search = null;
        if (row.TryGetProperty("searchlight", out var l) && l.ValueKind == JsonValueKind.Object)
            search = new SearchLightSpec(Json.Num(l, "cone_deg", 18), Json.Num(l, "intensity", 100), Json.Num(l, "range_m", 40), Json.Str(l, "color", "#ffffff"));
        return new FlightSpec
        {
            Id = id, Raw = row.GetRawText(), Kind = Json.Str(row, "kind"), Line = line.ToArray(), BodyM = Json.Num(row, "body_m", 1),
            Motion = new FlightMotion(Json.Str(row, "route"), count, speed, (int)Json.Num(row, "seed"), search is null ? 0 : Json.Num(l, "sweep_m"),
                                      search is null ? 12 : Math.Max(1, Json.Num(l, "period_s", 12))),
            Lights = Json.Bool(row, "lights"), Sound = Json.Bool(row, "sound"), Color = Json.Str(row, "color", "#808080"), Search = search,
            Screen = row.TryGetProperty("screen", out var screen) && screen.ValueKind == JsonValueKind.Object ? screen.Clone() : null,
        };
    }
}

/// <summary>A searchlight's lamp (its sweep is in <see cref="FlightMotion"/>).</summary>
public sealed record SearchLightSpec(double ConeDeg, double Intensity, double RangeM, string Color);

/// <summary>What one hears of a vehicle in the air: full within <c>full</c> metres, then falling with the distance, silent from <c>end</c> on.</summary>
public static class FlightSoundMath
{
    public static (double FullM, double EndM, double Pitch, double Gain) Of(string kind) => kind switch
    {
        "police_drone" => (3, 80, .85, .5),
        "air_car" => (6, 160, .5, .6),
        "blimp" => (18, 220, .3, .5),
        _ => (2, 55, 1.15, .4),
    };

    public static double Volume(string kind, double distanceM)
    {
        var (full, end, _, gain) = Of(kind);
        return distanceM >= end ? 0 : gain * Math.Min(1, full / Math.Max(distanceM, 1e-3)) * Math.Min(1, (end - distanceM) / (end * .25));
    }
}
