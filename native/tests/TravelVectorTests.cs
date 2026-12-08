using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json.Nodes;
using AnimaNative.Figures;
using AnimaNative.Tests.Vectors;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Task 42 / E6-T2: all travel.json cases, with travelVectorDispatch.mjs shapes and format /1 sentinels — the travel line's
/// polyline maths only since plan E6 Task 4 (the route tracking went with its functions).
/// </summary>
public class TravelVectorTests
{
    private static readonly Lazy<VectorFile> File = new(() => VectorFile.Load("travel"));
    private static double N(JsonNode? n) => VectorCompare.TryNum(n, out var d) ? d : double.NaN;
    private static (double X, double Z)? Point(JsonNode? n) => n is JsonArray a ? (N(a[0]), N(a[1])) : null;
    private static List<(double X, double Z)>? Points(JsonNode? n) => n is JsonArray a ? a.Select(p => Point(p) ?? (double.NaN, double.NaN)).ToList() : null;
    private static JsonNode? Pt((double X, double Z)? p) => p is { } v ? new JsonArray(v.X, v.Z) : null;
    private static JsonNode Pts(IEnumerable<(double X, double Z)> ps) => new JsonArray(ps.Select(p => Pt(p)).ToArray());
    private static readonly Dictionary<string, Func<JsonArray, JsonNode?>> Dispatch = new()
    {
        ["polylineLength"] = a => TravelPath.PolylineLength(Points(a[0])),
        ["pointAtDistance"] = a => Pt(TravelPath.PointAtDistance(Points(a[0]), N(a[1]))),
        ["clampProgress"] = a => TravelPath.ClampProgress(N(a[0]), N(a[1])),
        ["trimBucket"] = a => TravelPath.TrimBucket(N(a[0])),
        ["remainingPoints"] = a => Pts(TravelPath.RemainingPoints(Points(a[0]), N(a[1]))),
        ["densifyPolyline"] = a => Pts(TravelPath.DensifyPolyline(Points(a[0]), a.Count > 1 ? N(a[1]) : 4, a.Count > 2 ? N(a[2]) : 400)),
    };
    public static TheoryData<string> Cases => VectorFile.Labels("travel");
    [Theory, MemberData(nameof(Cases))]
    public void Case(string label) => File.Value.AssertCase(label, Dispatch);
    [Fact]
    public void EveryFunctionIsDispatched() => Assert.Empty(File.Value.MissingFunctions(Dispatch));
}
