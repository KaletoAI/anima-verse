using System.Text.Json;
using AnimaNative.Scatter;
using Xunit;

namespace AnimaNative.Tests;

public class TerrainOverlayTests
{
    /// <summary>
    /// Hand-derived overlay ground query:
    /// Default kind: "grass" (passable true, speed 1.0).
    /// Catalog:
    /// - grass: passable true, speed 1.0, overlay false
    /// - mud:   passable true, speed 0.5, overlay false
    /// - tape:  passable false, speed 0.0, meta.overlay true
    /// - slow:  passable true, speed 0.4, meta.overlay true
    /// Painted areas (bottom to top):
    /// 1. mud  (0,0)-(10,10)
    /// 2. tape (2,2)-(4,4)
    /// 3. slow (6,6)-(8,8)
    ///
    /// Expected queries:
    /// - (3, 3): ground is mud, overlay is tape -&gt; Kind "mud", SpeedFactor 0.0, PassableAt true (ground passability).
    /// - (7, 7): ground is mud, overlay is slow -&gt; Kind "mud", SpeedFactor 0.4, PassableAt true.
    /// - (1, 1): ground is mud, no overlay -&gt; Kind "mud", SpeedFactor 0.5.
    /// - (20, 20): outside all areas -&gt; default kind "grass", SpeedFactor 1.0.
    /// </summary>
    [Fact]
    public void OverlayKeepsGroundKindAndPassabilityWhileOverridingSpeed()
    {
        using var doc = JsonDocument.Parse("""
            {
              "default_kind": "grass",
              "types": [
                {"kind": "grass", "passable": true, "speed_factor": 1.0, "meta": {}},
                {"kind": "mud", "passable": true, "speed_factor": 0.5, "meta": {}},
                {"kind": "tape", "passable": false, "speed_factor": 0.0, "meta": {"overlay": true}},
                {"kind": "slow", "passable": true, "speed_factor": 0.4, "meta": {"overlay": true}}
              ],
              "areas": [
                {"id": "a_mud", "kind": "mud", "polygon": [[0,0],[10,0],[10,10],[0,10]]},
                {"id": "a_tape", "kind": "tape", "polygon": [[2,2],[4,2],[4,4],[2,4]]},
                {"id": "a_slow", "kind": "slow", "polygon": [[6,6],[8,6],[8,8],[6,8]]}
              ]
            }
            """);
        var t = TerrainPayload.Parse(doc.RootElement);

        Assert.False(t.TypeOf("mud")!.Overlay);
        Assert.True(t.TypeOf("tape")!.Overlay);
        Assert.True(t.TypeOf("slow")!.Overlay);
        Assert.False(t.Areas[0].Overlay);
        Assert.True(t.Areas[1].Overlay);
        Assert.True(t.Areas[2].Overlay);

        var onTape = t.TypeAt(3, 3);
        Assert.Equal("mud", onTape.Kind);
        Assert.Equal(0.0, onTape.SpeedFactor);
        Assert.True(t.PassableAt(3, 3));

        var onSlow = t.TypeAt(7, 7);
        Assert.Equal("mud", onSlow.Kind);
        Assert.Equal(0.4, onSlow.SpeedFactor);
        Assert.True(t.PassableAt(7, 7));

        var onMud = t.TypeAt(1, 1);
        Assert.Equal("mud", onMud.Kind);
        Assert.Equal(0.5, onMud.SpeedFactor);

        var outside = t.TypeAt(20, 20);
        Assert.Equal("grass", outside.Kind);
        Assert.Equal(1.0, outside.SpeedFactor);

        // Single-pass TypeAt(x, z, inPlace): outside places (inPlace: false) overlays override ground speed; inside a place
        // footprint (inPlace: true) overlays leave the underlying ground kind's speed untouched (mud = 0.5, grass = 1.0).
        var tapeInPlace = t.TypeAt(3, 3, inPlace: true);
        Assert.Equal("mud", tapeInPlace.Kind);
        Assert.Equal(0.5, tapeInPlace.SpeedFactor);
        var slowInPlace = t.TypeAt(7, 7, inPlace: true);
        Assert.Equal("mud", slowInPlace.Kind);
        Assert.Equal(0.5, slowInPlace.SpeedFactor);
        Assert.Equal(1.0, t.TypeAt(20, 20, inPlace: true).SpeedFactor);
    }

    /// <summary>
    /// Hand-derived water mirror under an overlay:
    /// Lake (0,0)-(20,20) carries a flat water_profile at mirror y = 5.0.
    /// - Overlay "tape" painted over (2,2)-(8,8): skipped by WaterLevelAt and TypeAt's water reading -&gt; mirror remains 5.0 at (5, 5).
    /// - Non-overlay "sand" painted over (12,12)-(16,16): replaces the lake as ground -&gt; WaterLevelAt is null at (14, 14).
    /// </summary>
    [Fact]
    public void OverlayAboveWaterPreservesWaterLevel()
    {
        using var doc = JsonDocument.Parse("""
            {
              "default_kind": "grass",
              "types": [
                {"kind": "lake", "passable": true, "speed_factor": 0.6, "meta": {"water": true, "movement": "swim"}},
                {"kind": "sand", "passable": true, "speed_factor": 0.9, "meta": {}},
                {"kind": "tape", "passable": false, "speed_factor": 0.0, "meta": {"overlay": true}}
              ],
              "areas": [
                {"id": "lake1", "kind": "lake", "polygon": [[0,0],[20,0],[20,20],[0,20]],
                 "meta": {"water_profile": {"axis": [[0, 10, 0, 5], [20, 10, 20, 5]], "level_up": 5, "level_down": 5,
                          "axis_x": 0, "axis_z": 10, "dir_x": 1, "dir_z": 0, "s_min": 0, "s_max": 20}}},
                {"id": "tape1", "kind": "tape", "polygon": [[2,2],[8,2],[8,8],[2,8]]},
                {"id": "bank1", "kind": "sand", "polygon": [[12,12],[16,12],[16,16],[12,16]]}
              ]
            }
            """);
        var t = TerrainPayload.Parse(doc.RootElement);

        Assert.Equal(5.0, t.WaterLevelAt(5, 5));
        var pt = t.TypeAt(5, 5);
        Assert.Equal("lake", pt.Kind);
        Assert.Equal(5.0, pt.WaterLevel);
        Assert.Equal(0.0, pt.SpeedFactor);

        Assert.Null(t.WaterLevelAt(14, 14));
    }

    /// <summary>
    /// Along-stroke entries parse <c>"blocks": true</c> into <see cref="ScatterEntry.Blocks"/> = true and default to false
    /// when omitted; non-along scatter rows keep <c>Blocks</c> false.
    /// </summary>
    [Fact]
    public void AlongEntriesReadBlocksFlag()
    {
        using var doc = JsonDocument.Parse("""
            {
              "areas": [
                {
                  "id": "wall",
                  "kind": "grass",
                  "polygon": [[0,-2],[30,-2],[30,2],[0,2]],
                  "meta": {
                    "stroke": {
                      "points": [[0,0],[30,0]],
                      "width_m": 4,
                      "along": [
                        {"model": "/props/fence.glb", "spacing_m": 6, "offset_m": 0, "blocks": true},
                        {"model": "/props/lamp.glb", "spacing_m": 6, "offset_m": 1}
                      ]
                    },
                    "scatter": [
                      {"model": "/props/tuft.glb", "density_per_100m2": 5, "blocks": true}
                    ]
                  }
                }
              ]
            }
            """);
        var t = TerrainPayload.Parse(doc.RootElement);
        var area = Assert.Single(t.Areas);
        Assert.Equal(2, area.Along.Count);
        Assert.True(area.Along[0].Blocks);
        Assert.False(area.Along[1].Blocks);
        Assert.False(Assert.Single(area.Scatter).Blocks);
    }
}
