using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using AnimaNative.Overview;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using AnimaNative.Tests.Vectors;
using AnimaNative.World;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Paket 3 (lights): shared/test-vectors/window_glow.json (the server's <c>window_glow.hash01</c> and an independent Python
/// implementation of the contract's neon/pulse text) and the hand-derived facts of the effect selection (plan D6), the
/// light pools (D7), the spot direction (D2) and the scene payload's v24 light fields.
/// </summary>
public class LightPaket3Tests
{
    private static readonly Lazy<VectorFile> File = new(() => VectorFile.Load("window_glow"));

    private static WindowGlowSpec Spec(JsonNode? b) => new(
        VectorCompare.Num(b!["fraction"]), ((JsonArray)b["colors"]!).Select(c => c!.GetValue<string>()).ToArray(),
        VectorCompare.Num(b["strength"]), (int)VectorCompare.Num(b["seed"]), true);

    private static readonly Dictionary<string, Func<JsonArray, JsonNode?>> Dispatch = new()
    {
        ["hash01"] = a => WindowGlowMath.Hash01(unchecked((int)(long)VectorCompare.Num(a[0])), (int)VectorCompare.Num(a[1])),
        ["texels"] = a => new JsonArray(WindowGlowMath.Texels(Spec(a[0])).Select(t => (JsonNode?)t).ToArray()),
        ["litCount"] = a => Enumerable.Range(0, WindowGlowMath.Cells).Count(i => WindowGlowMath.Lit(Spec(a[0]), i)),
        ["neon"] = a => PropLights.FlickerFactor("neon", VectorCompare.Num(a[0]), VectorCompare.Num(a[1])),
        ["buzz"] = a => PropLights.FlickerFactor("buzz", VectorCompare.Num(a[0]), VectorCompare.Num(a[1])),
        ["pulse"] = a => PropLights.FlickerFactor("pulse", VectorCompare.Num(a[0]), VectorCompare.Num(a[1])),
    };

    public static TheoryData<string> Cases => VectorFile.Labels("window_glow");

    [Theory]
    [MemberData(nameof(Cases))]
    public void Case(string label) => File.Value.AssertCase(label, Dispatch);

    [Fact]
    public void EveryFunctionIsDispatched() => Assert.Empty(File.Value.MissingFunctions(Dispatch));

    private static LightSourceView Src(string id, double x, double z, double i, double r, string when = "always")
        => new(id, new Vec3(x, 0, z), r, when, "", i);

    private static readonly HashSet<string> NoRooms = new();

    /// <summary>
    /// D6 by hand, focus (0,0,0), no camera: A (10,0) I 1 R 5 → 25/100 = .25; B (3,0) I .2 R 5 → 5/9 = .556;
    /// C (30,0) I 10 R 20 → 4000/900 = 4.44. Two slots → C and B; the nearest-two rule would take B and A.
    /// </summary>
    [Fact]
    public void EffectBeatsDistance()
    {
        var s = new[] { Src("A", 10, 0, 1, 5), Src("B", 3, 0, 0.2, 5), Src("C", 30, 0, 10, 20) };
        Assert.Equal(new[] { "C", "B" }, PropLights.PickByEffect(s, default, null, 2, 1, NoRooms).ToArray().OrderByDescending(x => x).ToArray());
        Assert.Equal(new[] { "B", "A" }, PropLights.PickLights(s, default, 2, 1, NoRooms).OrderByDescending(x => x).ToArray());
        Assert.Equal(0.25, PropLights.Effect(s[0], default, null, false), 9);
        Assert.Equal(5.0 / 9, PropLights.Effect(s[1], default, null, false), 9);
    }

    /// <summary>
    /// The view cone: camera at the origin looking +z, half fov 30° (cone 45°). D (0,40) I 1 R 10 in view: 100/1600 =
    /// .0625; E (0,−40) behind (180° &gt; 45°, d 40 ≥ R) ×.35 = .021875 → one slot picks D. Within its range a source behind
    /// counts fully (the viewer stands in its light).
    /// </summary>
    [Fact]
    public void ViewConeWeighs()
    {
        var view = new ViewCone(default, new Vec3(0, 0, 1), 30);
        var d = Src("D", 0, 40, 1, 10);
        var e = Src("E", 0, -40, 1, 10);
        Assert.Equal(0.0625, PropLights.Effect(d, default, view, false), 9);
        Assert.Equal(0.021875, PropLights.Effect(e, default, view, false), 9);
        Assert.Equal(new[] { "D" }, PropLights.PickByEffect(new[] { e, d }, default, view, 1, 1, NoRooms).ToArray());
        var near = Src("N", 0, -5, 1, 10);
        Assert.Equal(100.0 / 25, PropLights.Effect(near, default, view, false), 9);
    }

    /// <summary>Hysteresis: F (5,0) and G (−5,0), I 1 R 5, both s = 1. Ties go to registration order (F); a held G counts 1.5 and stays.</summary>
    [Fact]
    public void HeldSlotStays()
    {
        var s = new[] { Src("F", 5, 0, 1, 5), Src("G", -5, 0, 1, 5) };
        Assert.Equal(new[] { "F" }, PropLights.PickByEffect(s, default, null, 1, 1, NoRooms).ToArray());
        Assert.Equal(new[] { "G" }, PropLights.PickByEffect(s, default, null, 1, 1, NoRooms, new[] { "G" }).ToArray());
        Assert.Equal(1.5, PropLights.Effect(s[1], default, null, true), 9);
    }

    /// <summary>The night gate and the 30 m reach still hold: a night light by day and one beyond range + 30 m are no candidates.</summary>
    [Fact]
    public void GatesHold()
    {
        var s = new[] { Src("Night", 1, 0, 50, 5, "night"), Src("Far", 100, 0, 100, 5), Src("Ok", 2, 0, 1, 5) };
        Assert.Equal(new[] { "Ok" }, PropLights.PickByEffect(s, default, null, 3, 0, NoRooms).ToArray());
    }

    /// <summary>D2: 0° = +z, 90° = +x; pitch −90 straight down.</summary>
    [Fact]
    public void SpotDirectionBearing()
    {
        static void Near(Vec3 want, Vec3 got)
        {
            Assert.Equal(want.X, got.X, 9); Assert.Equal(want.Y, got.Y, 9); Assert.Equal(want.Z, got.Z, 9);
        }
        Near(new Vec3(0, 0, 1), PropLights.SpotDirection(0, 0));
        Near(new Vec3(1, 0, 0), PropLights.SpotDirection(90, 0));
        Near(new Vec3(0, 0, -1), PropLights.SpotDirection(180, 0));
        Near(new Vec3(0, -1, 0), PropLights.SpotDirection(37, -90));
    }

    /// <summary>
    /// D7: omni R 10 drop 3 → radius min(10, 7) = 7 under the source. Spot 90°/−45° = (.7071, −.7071, 0), R 10, drop 4 →
    /// radius min(10, 9) = 9, ahead min(5, 4·.7071/.7071 = 4) = 4 along +x. A level spot (pitch 0) throws none.
    /// </summary>
    [Fact]
    public void PoolRadianceIsTheRealLightsGroundRadiance()
    {
        // By hand: albedo 0.25, L = 0.25/π · I · (drop/d) · (1 − (d/R)⁴)² / d².
        // omni I 10, drop 3, R 8: d = 3, (3/8)⁴ = 0.019775390625, window = 0.980224609375² = 0.96084028482437,
        //   L = 0.0795774715459 · 10 · 1 · 0.96084028482437 / 9 = 0.0849565…
        Assert.Equal(0.0795774715459477 * 10 * 0.96084028482437 / 9, PropLights.PoolRadiance(10, 8, 3, 0), 12);
        // spot I 20, drop 4, ahead 3, R 10: d = 5, N·L = 0.8, (5/10)⁴ = 0.0625, window = 0.9375² = 0.87890625,
        //   L = 0.0795774715459 · 20 · 0.8 · 0.87890625 / 25 = 0.0447622…
        Assert.Equal(0.0795774715459477 * 20 * 0.8 * 0.87890625 / 25, PropLights.PoolRadiance(20, 10, 4, 3), 12);
        // a lamp on the ground counts from 0.5 m: drop 0 → d 0.5, R 10: window (1 − 0.0000625)² , L = 0.0795774… · 1 / 0.25 · w
        Assert.Equal(0.0795774715459477 / 0.25 * Math.Pow(1 - Math.Pow(0.05, 4), 2), PropLights.PoolRadiance(1, 10, 0, 0), 12);
        // beyond the range nothing; a weak fill light high up gives far less than a street lamp low down
        Assert.Equal(0, PropLights.PoolRadiance(5, 4, 5, 0));
        Assert.True(PropLights.PoolRadiance(2, 12, 6, 0) < PropLights.PoolRadiance(4, 12, 3, 0) / 5);
    }

    [Fact]
    public void PoolShapes()
    {
        Assert.Equal((0.0, 0.0, 7.0), PropLights.PoolShape("omni", default, 10, 3));
        var p = PropLights.PoolShape("spot", PropLights.SpotDirection(90, -45), 10, 4)!.Value;
        Assert.Equal(4, p.Dx, 9); Assert.Equal(0, p.Dz, 9); Assert.Equal(9, p.Radius, 9);
        Assert.Null(PropLights.PoolShape("spot", PropLights.SpotDirection(0, 0), 10, 4));
        var down = PropLights.PoolShape("spot", PropLights.SpotDirection(0, -90), 10, 2)!.Value;
        Assert.Equal(5, down.Radius, 9);
    }

    private static ScenePropLight Light(double intensity, string kind = "omni", double pitch = -90)
        => new("#ffffff", intensity, 8, "none", "always", 0.1, new P2(0, 0), 3) { Kind = kind, PitchDeg = pitch };

    /// <summary>
    /// D1/D7 on the pool state: without a budget no light pools and six slots (today's); budget 1 → one slot. The first
    /// update hands the empty slot to the chosen source at gain 0 (StepLightSlot), the second 0.2 s raises it to .5
    /// (0.2 / 0.4), so its pool shows 1 − .5 = .5; the other omni shows 1. A level spot throws no pool.
    /// </summary>
    [Fact]
    public void PoolsOnlyWithABudget()
    {
        var st = new LightPoolState();
        var a = st.Register(Light(10), new Vec3(1, 3, 0), "", 0);
        var b = st.Register(Light(1), new Vec3(4, 3, 0), "", 0);
        var c = st.Register(Light(1, "spot", 0), new Vec3(6, 3, 0), "", 0);
        st.Update(0.2, default, 1, NoRooms);
        Assert.Equal(6, st.SlotCount);
        Assert.Empty(st.Pools);
        st.Budget = 1;
        var st2 = new LightPoolState { Budget = 1 };
        var a2 = st2.Register(Light(10), new Vec3(1, 3, 0), "", 0);
        var b2 = st2.Register(Light(1), new Vec3(4, 3, 0), "", 0);
        st2.Register(Light(1, "spot", 0), new Vec3(6, 3, 0), "", 0);
        st2.Update(0.2, default, 1, NoRooms);
        Assert.Equal(1.0, st2.Pools.Single(p => p.SourceId == a2).Opacity, 9);
        var (slots, _) = st2.Update(0.2, default, 1, NoRooms);
        Assert.Equal(1, st2.SlotCount);
        Assert.Equal(a2, slots[0].SourceId);
        Assert.Equal(2, st2.Pools.Count);
        Assert.Equal(0.5, st2.Pools.Single(p => p.SourceId == a2).Opacity, 9);
        Assert.Equal(1.0, st2.Pools.Single(p => p.SourceId == b2).Opacity, 9);
        Assert.Equal(0, slots.Skip(1).Count(s => s.SourceId.Length > 0));
        _ = (a, b, c);
    }

    /// <summary>40 sources beyond a budget of 1 show at most 32 pools, the nearest: x = 1…40 m, the source at 1 m holds the slot (gain 0 → pool 1).</summary>
    [Fact]
    public void PoolsCapAtTheNearest()
    {
        var st = new LightPoolState { Budget = 1 };
        var ids = Enumerable.Range(1, 40).Select(i => st.Register(Light(1), new Vec3(i, 3, 0), "", 0)).ToList();
        st.Update(0.2, default, 1, NoRooms);
        Assert.Equal(PropLights.MaxPools, st.Pools.Count);
        Assert.Equal(ids.Take(32), st.Pools.Select(p => p.SourceId));
    }

    /// <summary>The bench load: 32 lit within 8…36 m (16 spots), 60 extra within 40…110 m; with budget 32 the 32 lit ones win.</summary>
    [Fact]
    public void BenchLoadLayout()
    {
        var l = AnimaNative.Bench.BenchLightLoad.Layout(100, -50);
        Assert.Equal(92, l.Count);
        double R(AnimaNative.Bench.BenchLightLoad.Source s) => Math.Sqrt((s.X - 100) * (s.X - 100) + (s.Z + 50) * (s.Z + 50));
        Assert.All(l.Take(32), s => Assert.InRange(R(s), 8, 36));
        Assert.All(l.Skip(32), s => Assert.InRange(R(s), 40, 110));
        Assert.Equal(16, l.Take(32).Count(s => s.Light.Kind == "spot"));
        var st = new LightPoolState { Budget = 32 };
        var ids = l.Select(s => st.Register(s.Light, new Vec3(s.X, 4, s.Z), "", 0)).ToList();
        var (slots, halos) = st.Update(0.2, new Vec3(100, 0, -50), 1, NoRooms);
        Assert.Equal(ids.Take(32).OrderBy(x => x), slots.Where(s => s.SourceId.Length > 0).Select(s => s.SourceId).OrderBy(x => x));
        Assert.Equal(92, halos.Count);
    }

    /// <summary>The budget is clamped to 1…32 and a change selects again at the next update.</summary>
    [Fact]
    public void BudgetClamps()
    {
        var st = new LightPoolState { Budget = 99 };
        Assert.Equal(PropLights.MaxSlots, st.SlotCount);
        st.Budget = null;
        Assert.Equal(PropLights.PoolSize, st.SlotCount);
    }

    /// <summary>v24 light fields: a spot keeps its bearing/pitch/cone; an omni reads the spot keys' defaults; lamps carry their flames as deltas.</summary>
    [Fact]
    public void SceneLightParses()
    {
        using var doc = JsonDocument.Parse("""
            {"light": {"color": "#ff00aa", "intensity": 3, "range_m": 12, "flicker": "neon", "when": "night", "glow_m": 0.2,
                       "kind": "spot", "dir_deg": 135, "pitch_deg": -30, "cone_deg": 40,
                       "offset_m": [1, 2], "height_m": 4,
                       "lamps": [{"offset_m": [0, 2], "height_m": 4, "points": [{"offset_m": [0, 2.5], "height_m": 4}]},
                                 {"offset_m": [2, 2], "height_m": 4, "points": [{"offset_m": [2, 2], "height_m": 4.5}]}]}}
            """);
        var l = SceneJson.Light(doc.RootElement)!;
        Assert.Equal("spot", l.Kind); Assert.Equal(135, l.DirDeg); Assert.Equal(-30, l.PitchDeg); Assert.Equal(40, l.ConeDeg);
        Assert.Equal("neon", l.Flicker);
        Assert.Equal(2, l.Lamps.Length);
        Assert.Equal(new Vec3(0, 0, 0.5), l.Lamps[0].Points[0]);
        Assert.Equal(new Vec3(0, 0.5, 0), l.Lamps[1].Points[0]);
        using var omni = JsonDocument.Parse("""{"light": {"color": "#fff", "intensity": 1, "range_m": 5, "dir_deg": 90}}""");
        var o = SceneJson.Light(omni.RootElement)!;
        Assert.Equal("omni", o.Kind); Assert.Equal(0, o.DirDeg); Assert.Empty(o.Lamps);
    }

    /// <summary>The building spec's window_glow: absent or share 0 = null; cells false keeps the spec (the binder then does nothing).</summary>
    [Fact]
    public void WindowGlowSpecParses()
    {
        using var on = JsonDocument.Parse("""{"window_glow": {"fraction": 0.4, "colors": ["#ffd59e"], "strength": 2, "seed": 9, "cells": true}}""");
        var g = WindowGlowSpec.Of(on.RootElement)!;
        Assert.Equal(0.4, g.Fraction); Assert.True(g.Cells); Assert.Equal(9, g.Seed); Assert.Equal(2, g.Strength);
        using var off = JsonDocument.Parse("""{"window_glow": {"fraction": 0, "colors": ["#fff"]}}""");
        Assert.Null(WindowGlowSpec.Of(off.RootElement));
        using var none = JsonDocument.Parse("{}");
        Assert.Null(WindowGlowSpec.Of(none.RootElement));
        Assert.Equal("", WindowGlowMath.Texels(g)[WindowGlowMath.NoWindowCell]);
    }
}
