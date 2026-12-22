using System;
using System.Linq;
using System.Text.Json;
using AnimaNative.Bench;
using AnimaNative.Scene;
using AnimaNative.Sky;
using AnimaNative.World;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>Paket 6 stage 5: a flight path read by arc length, the far air traffic, the bench's stand-ins.</summary>
public class FlightPathTests
{
    private static JsonElement Parse(string json) { using var doc = JsonDocument.Parse(json); return doc.RootElement.Clone(); }

    /// <summary>30 m along +x, then 40 m straight up along y: 70 m; at 50 m it is 20 m up. A broken row (one point, no speed) is left out.</summary>
    [Fact]
    public void WayAndBrokenRows()
    {
        var f = Assert.Single(FlightSpec.Of(Parse("""
{"flights":[{"id":"a","kind":"drone","line":[[0,5,0],[30,5,0],[30,5,0],[30,45,0]],"route":"through","count":2,"speed_mps":4,"body_m":1,"seed":3,"color":"#123456"},
{"id":"b","line":[[0,5,0]],"count":1,"speed_mps":4},{"id":"c","line":[[0,5,0],[9,5,0]],"count":1,"speed_mps":0}]}
""")));
        Assert.Equal(70, f.LengthM, 9);
        var p = f.At(50);
        Assert.Equal((30, 25, 0, 1), (Math.Round(p.X, 9), Math.Round(p.Y, 9), Math.Round(p.Z, 9), Math.Round(p.DirY, 9)));
        Assert.Null(f.Search);
        Assert.True(f.Hovers);
    }

    /// <summary>A right turn from +x to +z (x right, z down on the map): 90° between one body before and one behind = 45 each.</summary>
    [Fact]
    public void Leans()
    {
        var f = Assert.Single(FlightSpec.Of(Parse("""{"flights":[{"id":"a","kind":"air_car","line":[[0,5,0],[50,5,0],[50,5,50]],"route":"through","count":1,"speed_mps":4,"body_m":4.8}]}""")));
        var h = f.Heading(50);
        Assert.Equal(45, h.BendDeg, 6);
        Assert.Equal(Math.Sqrt(.5), h.DirX, 6);
        Assert.Equal(Math.Sqrt(.5), h.DirZ, 6);
        Assert.Equal(0, f.Heading(20).BendDeg, 6);
    }

    /// <summary>Lane 0 at 15 m/s on places of 2π·370/210 = 11.07037 m: after 60 s 81.298 places on; lane 1 (23 m/s) the other way round:
    /// 210 − 60·23/11.07037 = 85.343. After one round of 210 places it is back.</summary>
    [Fact]
    public void Traffic()
    {
        Assert.Equal(81.298, AirTraffic.Shift(0, 60), 3);
        Assert.Equal(85.343, AirTraffic.Shift(1, 60), 3);
        Assert.Equal(AirTraffic.Shift(2, 5), AirTraffic.Shift(2, 5 + 1000 * AirTraffic.Cells * AirTraffic.CellM / AirTraffic.SpeedMps(2)), 5);
        Assert.Equal((50, 115), (AirTraffic.HeightM(0, 3, 100), Math.Round(AirTraffic.HeightM(2, 3, 100), 9)));
        Assert.All(Enumerable.Range(0, AirTraffic.MaxLanes), k => Assert.InRange(Math.Abs(AirTraffic.SpeedMps(k)), 15, 31));
    }

    /// <summary>A skyline without the key keeps the rebuild key of before; with it the lanes are read and the key changes.</summary>
    [Fact]
    public void BackdropKey()
    {
        const string plain = "\"height_m\":120,\"seed\":1,\"arcs\":[[0,360]],\"style\":\"skyline\",\"tower_min_m\":30,\"density\":0.6,\"palette\":[]";
        var without = BackdropSpec.Of(Parse("{\"backdrop\":{" + plain + "}}"))!;
        var with = BackdropSpec.Of(Parse("{\"backdrop\":{" + plain + ",\"air_traffic\":{\"lanes\":3,\"density\":0.4}}}"))!;
        Assert.Equal("[120,1,[[0,360]],\"skyline\",30,0.6,[]]", without.Key);
        Assert.Equal((0, 3, .4), (without.TrafficLanes, with.TrafficLanes, with.TrafficDensity));
        Assert.NotEqual(without.Key, with.Key);
    }

    /// <summary>The stand-ins parse as one viaduct with a train and four flight paths of 2 + 1 + 8 + 1 vehicles; two moving props become 24.</summary>
    [Fact]
    public void BenchLoad()
    {
        var stand = BenchMotion.Stand(100, -50, 3);
        var rail = Assert.Single(ViaductSpec.Of(stand));
        Assert.Equal((17, 1), (rail.DeckY, rail.Trains.Length));
        var flights = FlightSpec.Of(stand);
        Assert.Equal((4, 12), (flights.Count, flights.Sum(f => f.Motion.Count)));
        Assert.Equal(19, flights[0].Line[0].Y, 6);
        Assert.NotNull(flights[0].Search);
        var map = Parse("""{"world_props":[{"id":"a","motion":{"kind":"spin"},"base":[1,2]},{"id":"b"},{"id":"c","motion":{"kind":"screen"}}]}""");
        var copies = BenchMotion.Copies(map, 0, 0);
        Assert.Equal(BenchMotion.Count - 2, copies.Count);
        Assert.All(copies, c => Assert.False(c.TryGetProperty("base", out _)));
        Assert.Empty(BenchMotion.Copies(Parse("{\"world_props\":[{\"id\":\"b\"}]}"), 0, 0));
    }

    [Fact]
    public void Hum()
    {
        Assert.Equal(.4, FlightSoundMath.Volume("drone", 1), 9);
        Assert.Equal(0, FlightSoundMath.Volume("drone", 55));
        Assert.True(FlightSoundMath.Volume("blimp", 100) > FlightSoundMath.Volume("blimp", 200));
    }
}
