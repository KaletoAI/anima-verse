using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Embody;
using AnimaNative.Scatter;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check blocks</c> (Paket 5): four backdrop buildings of <c>fixtures/blocks</c> (native/tools/blocks_fixture.py) —
/// three of model A (12 × 10 m, 6 storeys) at x 0, 12, 24 and one B (10 × 10 m, 4 storeys) at x 35, z 0.
///
///   B1 blocks: the middle of a house and a point 0.2 m before its front (figure radius 0.3) are blocked, 0.4 m before it
///      is free; a step through a house crosses it; the L-shaped house blocks in its arm (45, 4), not in its notch (54, 4);
///   B2 tiers of A1 with the camera at (0, 0, z): 50 → full, 64 → full (kept up to 66), 100 → low, 160 → low (kept up to
///      165), 170 → far, 5000 → far and still visible; back at 155 → far no longer: low below 150 only;
///   B3 the far picture: two surfaces, no texture, the same box as the full model, the window cells of the low tier;
///   B4 sharing: the three A's draw the SAME meshes, all four the same wall material, and the glass of all four (one
///      pattern) is one material; the quarter needs two models;
///   B5 the night turns every pane's energy, 0 by day;
///   B6 the wall casts a shadow, the fitting none, the far picture none;
///   B7 no-facade-props hides the one fitting of each of the four houses and brings it back;
///   B8 the bench's quarter: 50 copies, two models, taken by no map poll.
/// </summary>
public static class BlockCheck
{
    private static void Expect(string what, bool ok, string detail = "")
    {
        if (!ok) throw new InvalidOperationException($"blocks: {what} FAILED ({detail})");
    }

    private static List<(MeshInstance3D Mesh, int Surface, StandardMaterial3D Mat)> Surfaces(Node n)
    {
        var all = new List<(MeshInstance3D, int, StandardMaterial3D)>();
        if (n is MeshInstance3D { Mesh: { } mesh } mi)
            for (int i = 0; i < mesh.GetSurfaceCount(); i++)
                if (mi.GetActiveMaterial(i) is StandardMaterial3D m) all.Add((mi, i, m));
        foreach (var c in n.GetChildren()) all.AddRange(Surfaces(c));
        return all;
    }

    public static async Task<string> RunAsync(Node3D host, string dir)
    {
        var source = new FixtureSource(Path.Combine(dir, "blocks"));
        using var map = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(source.Dir, "worldmap.json")));
        using var terrain = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(source.Dir, "terrain.json")));
        using var flat = JsonDocument.Parse("""{"heights":[[0,0],[0,0]],"step_m":1024}""");
        var cache = new ModelCache(source, m => throw new InvalidOperationException(m));
        var layer = new WorldPropsLayer(cache, new WorldHeight(HeightfieldOverview.Parse(flat.RootElement)), null,
                                        m => throw new InvalidOperationException(m));
        host.AddChild(layer);
        try
        {
            // ---- B1 ----
            var walls = WalkBlockers.Parse(terrain.RootElement);
            const double r = WalkBlockers.FigureRadiusM;
            Expect("B1 inside a house", walls.PointBlocked(0, 0, false, r).Length > 0);
            Expect("B1 0.2 m before the front", walls.PointBlocked(0, 5.2, false, r).Length > 0);
            Expect("B1 0.4 m before the front", walls.PointBlocked(0, 5.4, false, r).Length == 0);
            Expect("B1 a step through the house", walls.SegmentCrosses(new P2(0, 8), new P2(0, -8), false));
            Expect("B1 the arm of the L", walls.PointBlocked(45, 4, true, r).Length > 0);
            Expect("B1 the notch of the L", walls.PointBlocked(54, 4, true, r).Length == 0);

            // ---- B2 ----
            layer.SyncWorldMap(map.RootElement);
            var a1 = layer.Records["a1"];
            foreach (var (z, tier, url) in new[] { (50, 0, "full"), (64, 0, "full"), (100, 1, "low"), (160, 1, "low"), (170, 3, "far"),
                                                   (5000, 3, "far"), (155, 3, "far"), (149, 1, "low"), (170, 3, "far") })
            {
                await layer.TickAsync(new Vector3(0, 0, z));
                Expect($"B2 {z} m", a1.Tier == tier && a1.ShownUrl.EndsWith("tier=" + url) && a1.Node!.Visible, $"{a1.Tier} {a1.ShownUrl}");
            }

            // ---- B3 ----
            var far = Surfaces(a1.Node!);
            Expect("B3 two surfaces", far.Count == 2, string.Join(",", far.Select(s => s.Mat.ResourceName)));
            Expect("B3 no texture", far.All(s => s.Mat.AlbedoTexture is null && s.Mat.NormalTexture is null));
            Expect("B3 no shadow", far.All(s => s.Mesh.CastShadow == GeometryInstance3D.ShadowCastingSetting.Off));
            var farBox = ModelPlacement.Measure(a1.Node!, Transform3D.Identity);
            var cells = Cells(far.Single(s => s.Mat.ResourceName == "glass"));
            await layer.TickAsync(new Vector3(0, 0, 100));
            Expect("B3 the window cells of the low tier", cells.SetEquals(Cells(Surfaces(a1.Node!).Single(s => s.Mat.ResourceName == "glass"))),
                   $"{string.Join(",", cells)} / {string.Join(",", Cells(Surfaces(a1.Node!).Single(s => s.Mat.ResourceName == "glass")))}");
            await layer.TickAsync(new Vector3(0, 0, 40));
            var box = ModelPlacement.Measure(a1.Node!, Transform3D.Identity);
            Expect("B3 the box of the full model", (box.Position - farBox.Position).Length() < 1e-2 && (box.Size - farBox.Size).Length() < 1e-2, $"{box} {farBox}");

            // ---- B4 ----
            var houses = new[] { "a1", "a2", "a3", "b1" }.Select(id => Surfaces(layer.Records[id].Node!)).ToList();
            ulong Mat(int house, string name) => houses[house].First(s => s.Mat.ResourceName == name).Mat.GetInstanceId();
            Expect("B4 equal houses, equal meshes", houses[0].Zip(houses[1]).Concat(houses[0].Zip(houses[2]))
                   .All(p => p.First.Mesh.Mesh.GetRid() == p.Second.Mesh.Mesh.GetRid()));
            foreach (var name in new[] { "wall", "glass", "fit_metal" })
                Expect($"B4 one material {name}", Enumerable.Range(1, 3).All(i => Mat(i, name) == Mat(0, name)));
            Expect("B4 the wall kept its textures", houses[3].First(s => s.Mat.ResourceName == "wall").Mat is { AlbedoTexture: not null, NormalTexture: not null });
            Expect("B4 two models", layer.BlockSummary().Contains("buildings=4 full=4 low=0 far=0 models=2 "), layer.BlockSummary());

            // ---- B5 ----
            float Energy(int house) => houses[house].First(s => s.Mat.ResourceName == "glass").Mat.EmissionEnergyMultiplier;
            layer.TickGlow(0.02, 1);
            Expect("B5 lit at night", Energy(0) == 1 && Energy(3) == 1, $"{Energy(0)} {Energy(3)}");
            layer.TickGlow(0.02, 0);
            Expect("B5 dark by day", Energy(0) == 0 && Energy(3) == 0, $"{Energy(0)} {Energy(3)}");

            // ---- B6 ----
            Expect("B6 the wall casts", houses[0].First(s => s.Mat.ResourceName == "wall").Mesh.CastShadow == GeometryInstance3D.ShadowCastingSetting.On);
            Expect("B6 the fitting does not", houses[0].First(s => s.Mat.ResourceName == "fit_metal").Mesh.CastShadow == GeometryInstance3D.ShadowCastingSetting.Off);

            // ---- B7 ----
            var fittings = houses.Select(h => h.First(s => s.Mat.ResourceName == "fit_metal").Mesh).ToList();
            var sw = Bench.BenchSwitches.Apply("no-facade-props", new Bench.BenchSwitchContext());
            Expect("B7 hidden", sw.Applied && fittings.All(m => !m.Visible) && houses[0].First(s => s.Mat.ResourceName == "wall").Mesh.Visible
                   && sw.Detail.StartsWith("4 "), sw.Detail);
            sw.Restore();
            Expect("B7 back", fittings.All(m => m.Visible));

            // ---- B8 ----
            layer.AddCopies(Bench.BenchBlocks.Copies(map.RootElement, 0, 0));
            await layer.TickAsync(new Vector3(0, 0, 0));
            layer.SyncWorldMap(map.RootElement);
            string summary = layer.BlockSummary();
            var copies = layer.Records.Values.Where(x => x.Extra).ToList();
            Expect("B8 50 copies stay", copies.Count == Bench.BenchBlocks.Count && copies.All(c => c.Node is not null), summary);
            Expect("B8 every tier in use", new byte[] { 0, 1, 3 }.All(t => copies.Any(c => c.Tier == t)), summary);
            // Two models in three tiers.
            Expect("B8 six files", summary.Contains("models=6 "), summary);
            return $"blocks B1..B8 ok ({summary})";
        }
        finally
        {
            layer.Free();
            cache.FreeAll();
        }
    }

    private static HashSet<int> Cells((MeshInstance3D Mesh, int Surface, StandardMaterial3D Mat) s)
        => s.Mesh.Mesh.SurfaceGetArrays(s.Surface)[(int)Mesh.ArrayType.TexUV2].AsVector2Array().Select(v => (int)MathF.Floor(v.X * 256)).ToHashSet();
}
