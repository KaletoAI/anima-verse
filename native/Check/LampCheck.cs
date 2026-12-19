using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check light</c>, Paket 3 part (the lamps on the REAL Godot nodes; the arithmetic is in tests/LightPaket3Tests.cs):
///
///   P3-1 a spot source shows on its slot's SpotLight3D (the omni twin dark): spot angle = cone/2, the light looks along
///        its bearing (Godot −Z = <see cref="PropLights.SpotDirection"/>), range = range_m;
///   P3-2 a light split into three lamps registers three sources at intensity/3 under ONE handle; Move moves all three by
///        the same delta, Remove frees all three;
///   P3-3 without a budget no light pool decal; a budget of 1 with three omni sources shows two decals (the two without
///        the slot, opacity 1 → emission energy = the light's ground radiance <see cref="PropLights.PoolRadiance"/>) and the slot's own one fading;
///   P3-4 the window glow on a glass material: a per-hull copy with emission on UV2, the 256×1 map's texel i = the lit
///        colour or black, energy 0 by day and strength × night at night; a material not named glass/blind untouched;
///        a hull without cells (an older model) gets nothing.
/// </summary>
public static class LampCheck
{
    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"lamps: {what} FAILED ({detail})");
    }

    private static ScenePropLight Light(double intensity, string kind = "omni", double dir = 0, double pitch = -90, double cone = 60)
        => new("#ffcc88", intensity, 8, "none", "always", 0.1, new P2(0, 0), 3)
        { Kind = kind, DirDeg = dir, PitchDeg = pitch, ConeDeg = cone };

    public static string Run(Node3D host)
    {
        var root = new Node3D { Name = "LampCheck" };
        host.AddChild(root);
        try
        {
            var none = new HashSet<string>();
            // ---- P3-1 spot ----
            var pool = new PropLightPool();
            root.AddChild(pool);
            pool.Seed(7);
            var spot = pool.Register(Light(4, "spot", 90, -45, 40), new Vector3(2, 3, 0), "");
            pool.Tick(0.2, Vector3.Zero, 1, none);
            pool.Tick(0.4, Vector3.Zero, 1, none);
            var s0 = pool.Spots[0];
            var want = PropLights.SpotDirection(90, -45);
            var fwd = -s0.GlobalTransform.Basis.Z.Normalized();
            Expect("P3-1 the spot slot lit, its omni twin dark", s0.Visible && s0.LightEnergy > 0 && !pool.Lamps[0].Visible,
                   $"spot {s0.Visible}/{s0.LightEnergy} omni {pool.Lamps[0].Visible}");
            Expect("P3-1 spot angle = cone / 2 = 20°", Math.Abs(s0.SpotAngle - 20f) < 1e-4, $"{s0.SpotAngle}");
            Expect("P3-1 the spot looks along (sin90·cos45, −sin45, 0)", Math.Abs(fwd.X - want.X) < 1e-4 && Math.Abs(fwd.Y - want.Y) < 1e-4
                   && Math.Abs(fwd.Z - want.Z) < 1e-4, $"{fwd}");
            Expect("P3-1 range = range_m", Math.Abs(s0.SpotRange - 8f) < 1e-4, $"{s0.SpotRange}");
            pool.Remove(spot);

            // ---- P3-2 lamps ----
            var split = Light(6) with
            {
                Offset = new P2(0, 0), HeightM = 3,
                Lamps = new[]
                {
                    new ScenePropLamp(new P2(-1, 0), 3, Array.Empty<Overview.Vec3>()),
                    new ScenePropLamp(new P2(0, 0), 3, Array.Empty<Overview.Vec3>()),
                    new ScenePropLamp(new P2(1, 0), 3, Array.Empty<Overview.Vec3>()),
                },
            };
            int before = pool.State.Count;
            var handle = pool.Register(split, new Vector3(10, 3, 10), "");
            Expect("P3-2 three lamps → three sources", pool.State.Count == before + 3, $"{pool.State.Count - before}");
            pool.Move(handle, new Vector3(20, 3, 10));
            var xs = Enumerable.Range(0, 64).Select(i => pool.State.ViewOf(i.ToString()))
                .Where(v => v is not null && Math.Abs(v.Pos.Z - 10) < 1e-6).Select(v => v!.Pos.X).OrderBy(x => x).ToArray();
            Expect("P3-2 moved together: x 19, 20, 21", xs.SequenceEqual(new[] { 19.0, 20.0, 21.0 }), string.Join(",", xs));
            var each = Enumerable.Range(0, 64).Select(i => pool.State.LightOf(i.ToString())).Where(l => l is not null && l.Intensity == 2).Count();
            Expect("P3-2 each lamp at intensity 6 / 3 = 2", each == 3, $"{each}");
            pool.Remove(handle);
            Expect("P3-2 one Remove frees all three", pool.State.Count == before, $"{pool.State.Count}");

            // ---- P3-3 light pools ----
            var a = pool.Register(Light(10), new Vector3(1, 3, 0), "");
            pool.Register(Light(1), new Vector3(4, 3, 0), "");
            pool.Register(Light(1), new Vector3(6, 3, 0), "");
            pool.Tick(0.2, Vector3.Zero, 1, none);
            Expect("P3-3 no budget, no pool", pool.PoolsShown == 0, $"{pool.PoolsShown}");
            pool.SetBudget(1, 32);
            pool.Tick(0.2, Vector3.Zero, 1, none);
            pool.Tick(0.2, Vector3.Zero, 1, none);
            var decals = pool.GetChildren().OfType<Decal>().Where(d => d.Visible).ToList();
            // M1: a pool emits what its light would give the ground (PropLights.PoolRadiance); the slot's own at half.
            double Want(Decal d)
            {
                var id = d.Name.ToString()["Pool".Length..];
                var v = pool.State.ViewOf(id)!;
                return PropLights.PoolRadiance(pool.State.LightOf(id)!.Intensity, v.RangeM, v.DropM, 0);
            }
            Expect("P3-3 budget 1: three pools, each its light's ground radiance, the slot's own fading", pool.PoolsShown == 3
                   && decals.Count == 3
                   && decals.Count(d => Math.Abs(d.EmissionEnergy - Want(d)) < 1e-6) == 2
                   && decals.Count(d => Math.Abs(d.EmissionEnergy - Want(d) * 0.5) < 1e-6) == 1,
                   string.Join(",", decals.Select(d => $"{d.EmissionEnergy}/{Want(d)}")));
            var dec = decals.First();
            Expect("P3-3 pool radius min(8, 2·3+1) = 7 → size 14", Math.Abs(dec.Size.X - 14) < 1e-4 && Math.Abs(dec.Size.Z - 14) < 1e-4, $"{dec.Size}");
            pool.SetBudget(null, 32);
            pool.Tick(0.2, Vector3.Zero, 1, none);
            Expect("P3-3 budget unset again: pools hidden", pool.PoolsShown == 0
                   && pool.GetChildren().OfType<Decal>().All(d => !d.Visible), $"{pool.PoolsShown}");
            _ = a;

            // ---- P3-4 window glow ----
            var glass = new StandardMaterial3D { ResourceName = "glass", AlbedoColor = new Color(0.5f, 0.6f, 0.7f, 0.6f) };
            var wall = new StandardMaterial3D { ResourceName = "wall" };
            var mesh = new ArrayMesh();
            var box = new BoxMesh();
            var arrays = box.GetMeshArrays();
            mesh.AddSurfaceFromArrays(Mesh.PrimitiveType.Triangles, arrays);
            mesh.AddSurfaceFromArrays(Mesh.PrimitiveType.Triangles, arrays);
            mesh.SurfaceSetMaterial(0, glass);
            mesh.SurfaceSetMaterial(1, wall);
            var hull = new Node3D();
            var mi = new MeshInstance3D { Mesh = mesh };
            hull.AddChild(mi);
            root.AddChild(hull);
            var spec = new WindowGlowSpec(0.4, new[] { "#ffd59e", "#a8d0ff" }, 2, 4242, true);
            var binder = WindowGlowBinder.Apply(hull, spec)!;
            var copy = mi.GetSurfaceOverrideMaterial(0) as StandardMaterial3D;
            Expect("P3-4 a per-hull glass copy with emission on UV2", binder is not null && copy is not null && copy != glass
                   && copy.EmissionEnabled && copy.EmissionOnUV2 && glass.EmissionEnabled == false, $"{copy}");
            Expect("P3-4 the wall untouched", mi.GetSurfaceOverrideMaterial(1) is null, "");
            var img = ((ImageTexture)copy!.EmissionTexture).GetImage();
            var texels = WindowGlowMath.Texels(spec);
            int match = 0;
            for (int i = 0; i < 256; i++)
            {
                var px = img.GetPixel(i, 0);
                var wantC = texels[i].Length > 0 ? Color.FromHtml(texels[i]) : Colors.Black;
                if (Math.Abs(px.R - wantC.R) < 0.01 && Math.Abs(px.G - wantC.G) < 0.01 && Math.Abs(px.B - wantC.B) < 0.01) match++;
            }
            Expect("P3-4 the 256 texels are the lit colours or black", img.GetWidth() == 256 && img.GetHeight() == 1 && match == 256, $"{match}");
            Expect("P3-4 dark by day", copy.EmissionEnergyMultiplier == 0f, $"{copy.EmissionEnergyMultiplier}");
            // What a cell EMITS (Godot's operator: Add = colour + texel, Multiply = colour × texel): a dark cell nothing, a
            // lit cell its palette colour. With Add every window was white (acceptance finding B2, 2026-12-19).
            int dark = Array.FindIndex(texels, t => t.Length == 0), lit = Array.FindIndex(texels, t => t.Length > 0);
            Color Emitted(int i)
            {
                var tex = img.GetPixel(i, 0);
                var e = copy.Emission;
                return copy.EmissionOperator == BaseMaterial3D.EmissionOperatorEnum.Add
                    ? new Color(e.R + tex.R, e.G + tex.G, e.B + tex.B) : new Color(e.R * tex.R, e.G * tex.G, e.B * tex.B);
            }
            var litWant = Color.FromHtml(texels[lit]);
            Expect("P3-4 a dark cell emits nothing", dark >= 0 && Emitted(dark).R + Emitted(dark).G + Emitted(dark).B < 1e-4,
                   $"{Emitted(dark)}");
            Expect("P3-4 a lit cell emits its palette colour", lit >= 0 && Math.Abs(Emitted(lit).R - litWant.R) < 0.01
                   && Math.Abs(Emitted(lit).G - litWant.G) < 0.01 && Math.Abs(Emitted(lit).B - litWant.B) < 0.01, $"{Emitted(lit)}");
            // …and the cut/occlusion twin of the copy reads the same: emission on UV2, colour × texel.
            var twin = StandardShaderCode.Generate(CutMaterials.SpecOf(copy)) ?? "";
            Expect("P3-4 the cut twin multiplies the UV2 texel", twin.Contains("texture(texture_emission, base_uv2)")
                   && twin.Contains("EMISSION = (emission.rgb * emission_tex) * emission_energy;"), "");
            binder.SetNight(1);
            Expect("P3-4 strength × night at night = 2", Math.Abs(copy.EmissionEnergyMultiplier - 2f) < 1e-5, $"{copy.EmissionEnergyMultiplier}");
            binder.SetNight(0.25);
            Expect("P3-4 dusk 0.25 → 0.5", Math.Abs(copy.EmissionEnergyMultiplier - 0.5f) < 1e-5, $"{copy.EmissionEnergyMultiplier}");
            var old = new Node3D();
            var mi2 = new MeshInstance3D { Mesh = mesh };
            old.AddChild(mi2);
            root.AddChild(old);
            Expect("P3-4 a hull without cells gets nothing", WindowGlowBinder.Apply(old, spec with { Cells = false }) is null
                   && mi2.GetSurfaceOverrideMaterial(0) is null, "");
            return "lamps P3-1..4 ok (spot slot, three lamps under one handle, pools only with a budget, window glow on UV2)";
        }
        finally
        {
            root.QueueFree();
        }
    }
}
