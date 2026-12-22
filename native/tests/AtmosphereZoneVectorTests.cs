using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json.Nodes;
using AnimaNative.Sky;
using AnimaNative.Tests.Vectors;
using Xunit;
using static AnimaNative.Tests.SceneVectorAdapters;
using static AnimaNative.Tests.ScatterVectorAdapters;

namespace AnimaNative.Tests;

/// <summary>
/// shared/test-vectors/atmosphere_zones.json against <see cref="ZoneMath"/> (contract § A17d; the hand derivations are in
/// scripts/smoke_atmosphere_zones.py, the server twin is app/core/atmosphere_zones.py).
///
/// <code>
///   vector fn      C#                  shape translation
///   zoneWeight     ZoneMath.Weight     [[x, z], …] → (X, Z)[]
///   zoneShares     ZoneMath.Shares     zone indices → ids; the shares sorted by id
///   dominantZone   ZoneMath.Dominant   zone index → id, null = the world
/// </code>
/// </summary>
public class AtmosphereZoneVectorTests
{
    private static readonly Lazy<VectorFile> File = new(() => VectorFile.Load("atmosphere_zones"));

    private static (double X, double Z)[] Polygon(JsonNode? n)
        => ((JsonArray)n!).Select(p => (Num(((JsonArray)p!)[0]), Num(((JsonArray)p!)[1]))).ToArray();

    private static AtmosphereZone[] Zones(JsonNode? n)
        => ((JsonArray)n!).Select(z => new AtmosphereZone(Str(Key(z, "id")), Polygon(Key(z, "polygon")), Num(Key(z, "blend_m")),
                                                         (int)Num(Key(z, "priority")), false, AtmosphereSpec.Today, null, null)).ToArray();

    private static readonly Dictionary<string, Func<JsonArray, JsonNode?>> Dispatch = new()
    {
        ["zoneWeight"] = a => ZoneMath.Weight(Num(Arity(a, 4, 4)[0]), Num(a[1]), Polygon(a[2]), Num(a[3])),
        ["zoneShares"] = a =>
        {
            var zones = Zones(Arity(a, 3, 3)[2]);
            var s = ZoneMath.Shares(Num(a[0]), Num(a[1]), zones);
            var list = s.Zones.OrderBy(e => zones[e.Zone].Id, StringComparer.Ordinal)
                        .Select(e => (JsonNode)new JsonArray(zones[e.Zone].Id, e.Share)).ToArray();
            return new JsonObject { ["shares"] = new JsonArray(list), ["world"] = s.World };
        },
        ["dominantZone"] = a =>
        {
            var zones = Zones(Arity(a, 3, 3)[2]);
            return ZoneMath.Dominant(ZoneMath.Shares(Num(a[0]), Num(a[1]), zones), zones) is { } i ? zones[i].Id : null;
        },
    };

    public static TheoryData<string> Cases => VectorFile.Labels("atmosphere_zones");

    [Theory]
    [MemberData(nameof(Cases))]
    public void Case(string label) => File.Value.AssertCase(label, Dispatch);

    [Fact]
    public void EveryFunctionIsDispatched() => Assert.Empty(File.Value.MissingFunctions(Dispatch));
}
