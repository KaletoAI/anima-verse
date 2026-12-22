using System;
using System.Linq;
using System.Text.Json;
using AnimaNative.World;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>Paket 6 stage 4: the line of a viaduct read by arc length. The fixture is a right angle: 100 m along +x, then 100 m along +z,
/// with a train of two 18 m cars on a track 2 m to the right.</summary>
public class ViaductPathTests
{
    private static ViaductSpec Spec(string trains = """{"id":"trn_a","offset_m":2,"reverse":false,"cars":2,"car_m":18,"interval_s":60,"offset_s":0,"speed_mps":10,"lights":true,"sound":false,"shake_lights":false,"color":"#ffffff","seed":1}""")
    {
        using var doc = JsonDocument.Parse("{\"viaducts\":[{\"id\":\"via_a\",\"style\":\"steel\",\"line\":[[0,0],[100,0],[100,0],[100,100]],\"deck_y\":14,\"width_m\":8,\"thick_m\":1.2,"
            + "\"pillar_size_m\":1.5,\"pillars\":[[50,0,90]],\"tracks\":[-2,2],\"trains\":[" + trains + "]},{\"id\":\"via_broken\",\"line\":[[0,0]],\"deck_y\":5}]}");
        return Assert.Single(ViaductSpec.Of(doc.RootElement));
    }

    private static void Near((double X, double Z) want, (double X, double Z) got)
    {
        Assert.Equal(want.X, got.X, 6);
        Assert.Equal(want.Z, got.Z, 6);
    }

    [Fact]
    public void LengthAndPoints()
    {
        var v = Spec();
        Assert.Equal(200, v.LengthM, 6);
        // Right of +x is +z, right of +z is -x.
        Near((50, 2), v.Beside(50, 2));
        Near((98, 50), v.Beside(150, 2));
        // Beyond both ends it runs on straight.
        Near((-10, 0), v.Beside(-10, 0));
        Near((100, 120), v.Beside(220, 0));
    }

    [Fact]
    public void Cars()
    {
        var v = Spec();
        var t = v.Trains[0];
        Assert.Equal((52.0, 70.0), v.Car(t, 70, 0));
        Assert.Equal((34.0, 52.0), v.Car(t, 70, 1));
        // The other way: 70 m come from the far end, the rear behind it.
        Assert.Equal((148.0, 130.0), v.Car(t with { Reverse = true }, 70, 0));
    }

    [Fact]
    public void DistanceToTheTrain()
    {
        var v = Spec();
        var t = v.Trains[0];
        // It covers 34…70 on z = 2: abeam 10 m, ahead of the nose 30 m, and nothing of it is on the line after 236 m.
        Assert.Equal(10, v.DistanceToTrain(t, 70, 52, 12), 6);
        Assert.Equal(30, v.DistanceToTrain(t, 70, 100, 2), 6);
        Assert.True(double.IsInfinity(v.DistanceToTrain(t, 240, 100, 100)));
    }

    [Fact]
    public void OnlyTheTrainsChange()
    {
        Assert.Equal(Spec().ShapeKey, Spec("").ShapeKey);
        Assert.Empty(Spec("").Trains);
        using var none = JsonDocument.Parse("{}");
        Assert.Empty(ViaductSpec.Of(none.RootElement));
    }

    [Fact]
    public void Sound()
    {
        // 343 / (343 - 16) and 343 / (343 + 16).
        Assert.Equal(1.04893, TrainSoundMath.Pitch(-16), 5);
        Assert.Equal(0.95543, TrainSoundMath.Pitch(16), 5);
        Assert.Equal(1, TrainSoundMath.Volume(5), 6);
        Assert.Equal(.25, TrainSoundMath.Volume(48), 6);
        Assert.Equal(0, TrainSoundMath.Volume(260), 6);
    }
}
