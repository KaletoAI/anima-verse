using System;
using System.Collections.Generic;
using System.Buffers;
using System.Linq;
using System.Text.Json;
using AnimaNative.World;

namespace AnimaNative.Figures;

/// <summary>Task 42: monotonic request, headers and completed-parse timestamps, all in milliseconds.</summary>
public readonly record struct MapReceipt(double PolledAt, double HeadersAt, double ParsedAt)
{
    private const string Field = "_nativeReceipt";
    /// <summary>
    /// Task 42: client-only metadata travels with the JSON root because bootstrap and poll dispatch clone it before
    /// FigureManager sees it. An object-identity table would lose the stamps there. No server fields are changed;
    /// this private field is never sent to the server. The original receipt measures the HTTP parse, before copying.
    /// </summary>
    public JsonDocument Attach(JsonElement root)
    {
        var buffer = new ArrayBufferWriter<byte>();
        using (var w = new Utf8JsonWriter(buffer))
        {
            w.WriteStartObject();
            foreach (var p in root.EnumerateObject()) if (p.Name != Field) p.WriteTo(w);
            w.WriteStartObject(Field);
            w.WriteNumber("polledAt", PolledAt); w.WriteNumber("headersAt", HeadersAt); w.WriteNumber("parsedAt", ParsedAt);
            w.WriteEndObject(); w.WriteEndObject();
        }
        return JsonDocument.Parse(buffer.WrittenMemory);
    }
    public static MapReceipt? FromMap(JsonElement root)
        => root.TryGetProperty(Field, out var m) && m.ValueKind == JsonValueKind.Object
            ? new MapReceipt(Json.Num(m, "polledAt"), Json.Num(m, "headersAt"), Json.Num(m, "parsedAt")) : null;
}

/// <summary>
/// Task 42 / E6-T2: import-free travelPath.ts arithmetic, in world metres on XZ pairs — what the travel line still needs
/// (plan E6 decision 14). The route tracking (paces, catch-up, dead reckoning, receipt age) went in plan E6 Task 4: a
/// journey plays its travel order (TravelTrack). travel.json is the oracle.
/// </summary>
public static class TravelPath
{
    public const double TrimBucketM = 5, LineSpacingM = 4;
    public const int LineMaxPoints = 400;
    private static bool Positive(double v) => double.IsFinite(v) && v > 0;
    private static double SegLength((double X, double Z) a, (double X, double Z) b)
    {
        double x = b.X - a.X, z = b.Z - a.Z, l = Math.Sqrt(x * x + z * z);
        return double.IsFinite(l) ? l : 0;
    }
    public static double PolylineLength(IReadOnlyList<(double X, double Z)>? points)
    {
        double total = 0;
        if (points is not null) for (int i = 0; i + 1 < points.Count; i++) total += SegLength(points[i], points[i + 1]);
        return total;
    }
    public static double ClampProgress(double value, double totalM)
    {
        double total = Positive(totalM) ? totalM : 0;
        return double.IsNaN(value) ? 0 : value < 0 ? 0 : value > total ? total : value;
    }
    public static (double X, double Z)? PointAtDistance(IReadOnlyList<(double X, double Z)>? points, double d)
    {
        if (points is null || points.Count == 0) return null;
        double rest = ClampProgress(d, PolylineLength(points));
        for (int i = 0; i + 1 < points.Count; i++)
        {
            var a = points[i]; var b = points[i + 1]; double l = SegLength(a, b);
            if (l <= 0) continue;
            if (rest <= l) return (a.X + (b.X - a.X) * (rest / l), a.Z + (b.Z - a.Z) * (rest / l));
            rest -= l;
        }
        return points[^1];
    }
    public static double TrimBucket(double progressM) => Positive(progressM) ? Math.Floor(progressM / TrimBucketM) : 0;
    public static List<(double X, double Z)> RemainingPoints(IReadOnlyList<(double X, double Z)>? points, double progressM)
    {
        if (points is null || points.Count == 0) return new();
        double rest = ClampProgress(progressM, PolylineLength(points));
        for (int i = 0; i + 1 < points.Count; i++)
        {
            var a = points[i]; var b = points[i + 1]; double l = SegLength(a, b);
            if (l <= 0) continue;
            if (rest <= l)
            {
                var result = new List<(double, double)> { (a.X + (b.X - a.X) * (rest / l), a.Z + (b.Z - a.Z) * (rest / l)) };
                result.AddRange(points.Skip(rest >= l ? i + 2 : i + 1));
                return result;
            }
            rest -= l;
        }
        return new() { points[^1] };
    }
    public static List<(double X, double Z)> DensifyPolyline(IReadOnlyList<(double X, double Z)>? points,
        double spacingM = LineSpacingM, double maxPoints = LineMaxPoints)
    {
        double total = PolylineLength(points);
        if (points is null) return new();
        if (points.Count < 2 || !Positive(spacingM) || total <= 0) return points.ToList();
        double cap = double.IsFinite(maxPoints) && maxPoints > points.Count ? maxPoints : points.Count;
        double spacing = Math.Max(spacingM, total / (cap - 1));
        var result = new List<(double, double)> { points[0] };
        for (int i = 0; i + 1 < points.Count; i++)
        {
            var a = points[i]; var b = points[i + 1]; double l = SegLength(a, b);
            double pieces = l > spacing ? Math.Ceiling(l / spacing) : 1;
            for (int k = 1; k < pieces; k++) result.Add((a.X + (b.X - a.X) * (k / pieces), a.Z + (b.Z - a.Z) * (k / pieces)));
            result.Add(b);
        }
        return result;
    }
}
