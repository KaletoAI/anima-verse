using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using AnimaNative.Gltf;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check signs</c> (Paket 5): the sign <c>fixtures/signs/hotel_{full,low}.glb</c>, written by app/core/sign_mesh.py —
/// "HOTEL", band 3 × 0.9 m on a wall, letter 3 (E) dark, letter 1 (O) stuttering, colour #ff2d95, light flicker neon.
///
///   N1 text and tiers: both files stand 3 × 0.9 × 0.12 m, floor at 0, centred — the back at −0.06 is the wall face, so a
///      placement at depth/2 from the wall is flush; full 938 triangles, low 164; tubes neon_0, neon_flicker_0, neon_off;
///   N2 broken: exactly one lit and one stuttering surface, the dark letter's material does not emit, and the glass of the
///      E (x of letter 3 of 5: centre between 0.2 and 0.9 m) stands where the dark material is;
///   N3 light: with the light at 1 nothing is copied; in an outage (neon 0.08) the lit tube's own copy holds base × the
///      light's factor, a second placement of the same template keeps the template's energy;
///   N4 the stutter reaches 0.05 × base and comes back above 0.95 × base within 20 s;
///   N5 a cut copy is driven through emission_energy;
///   N6 no-signs: the mesh hidden, the light muted (no slot lit); back again afterwards.
/// </summary>
public static class SignCheck
{
    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"signs: {what} FAILED ({detail})");
    }

    private static IEnumerable<(MeshInstance3D Mesh, int Surface, StandardMaterial3D Mat)> Surfaces(Node n)
    {
        if (n is MeshInstance3D { Mesh: { } mesh } mi)
            for (int i = 0; i < mesh.GetSurfaceCount(); i++)
                if (mi.GetActiveMaterial(i) is StandardMaterial3D m) yield return (mi, i, m);
        foreach (var c in n.GetChildren())
        foreach (var s in Surfaces(c))
            yield return s;
    }

    private static Aabb SurfaceBox(MeshInstance3D mi, int surface)
    {
        var pts = mi.Mesh.SurfaceGetArrays(surface)[(int)Mesh.ArrayType.Vertex].AsVector3Array();
        var box = new Aabb(pts[0], Vector3.Zero);
        foreach (var p in pts) box = box.Expand(p);
        return box;
    }

    public static string Run(Node3D host, string dir)
    {
        var root = new Node3D { Name = "SignCheck" };
        host.AddChild(root);
        bool was = SignTubes.Off;
        SignTubes.Off = false;
        var templates = new List<Node3D>();
        try
        {
            // ---- N1 / N2 ----
            foreach (var (tier, tris) in new[] { ("full", 938), ("low", 164) })
            {
                var (t, _) = GlbLoader.Import(File.ReadAllBytes(Path.Combine(dir, "signs", $"hotel_{tier}.glb")), tier);
                templates.Add(t);
                var box = ModelPlacement.Measure(t, Transform3D.Identity);
                Expect($"N1 {tier}: 3 × 0.9 × 0.12 m on the floor, centred, back at −0.06",
                       (box.Size - new Vector3(3, 0.9f, 0.12f)).Length() < 1e-3 && (box.Position - new Vector3(-1.5f, 0, -0.06f)).Length() < 1e-3, $"{box}");
                var all = Surfaces(t).ToList();
                int count = all.Sum(s => s.Mesh.Mesh.SurfaceGetArrays(s.Surface)[(int)Mesh.ArrayType.Index].AsInt32Array().Length / 3);
                Expect($"N1 {tier}: {tris} triangles", count == tris, $"{count}");
                foreach (var name in new[] { "neon_0", "neon_flicker_0", "neon_off" })
                    Expect($"N1 {tier}: material {name}", all.Count(s => s.Mat.ResourceName == name) == 1, string.Join(",", all.Select(s => s.Mat.ResourceName)));
                var off = all.Single(s => s.Mat.ResourceName == "neon_off");
                Expect($"N2 {tier}: the dark letter does not emit", !off.Mat.EmissionEnabled || off.Mat.Emission.Luminance == 0, $"{off.Mat.Emission}");
                var e = SurfaceBox(off.Mesh, off.Surface).GetCenter();
                Expect($"N2 {tier}: the dark letter is the E, fourth of five", e.X > 0.2f && e.X < 0.9f, $"{e}");
            }

            // ---- N3 ----
            var none = new HashSet<string>();
            var pool = new PropLightPool();
            root.AddChild(pool);
            pool.Seed(7);
            var light = new ScenePropLight("#ff2d95", 4.5, 9, "neon", "always", 0, new P2(0, 0), 3);
            var a = (Node3D)templates[0].Duplicate();
            var b = (Node3D)templates[0].Duplicate();
            root.AddChild(a);
            root.AddChild(b);
            var sign = SignTubes.Apply(a, 1.0)!;
            Expect("N2 one lit and one stuttering surface", sign.Count == (1, 1), $"{sign.Count}");
            Expect("N2 a model without tubes is no sign", SignTubes.Apply(new Node3D()) is null, "");
            var litA = Surfaces(a).Single(s => s.Mat.ResourceName == "neon_0");
            float baseEnergy = litA.Mat.EmissionEnergyMultiplier;
            Expect("N3 the tube burns above 1", baseEnergy > 1, $"{baseEnergy}");
            sign.Tick(0, null, null);
            Expect("N3 a steady lit tube needs no copy", ReferenceEquals(litA.Mesh.GetActiveMaterial(litA.Surface), litA.Mat)
                   || litA.Mesh.GetActiveMaterial(litA.Surface).GetInstanceId() == litA.Mat.GetInstanceId(), $"{sign.Copies}");
            var handle = pool.Register(light, new Vector3(0, 3, 0), "");
            double lo = 9, hi = 0, brokenLo = 9, brokenHi = 0;
            var brokenA = Surfaces(a).Single(s => s.Mat.ResourceName == "neon_flicker_0");
            bool follows = true;
            for (int i = 0; i < 1200; i++)
            {
                sign.Tick(1 / 60.0, pool, handle);
                double now = ((StandardMaterial3D)litA.Mesh.GetActiveMaterial(litA.Surface)).EmissionEnergyMultiplier / baseEnergy;
                double stutter = ((StandardMaterial3D)brokenA.Mesh.GetActiveMaterial(brokenA.Surface)).EmissionEnergyMultiplier / baseEnergy;
                follows &= Math.Abs(now - pool.FactorOf(handle)!.Value) < 2e-3;
                (lo, hi, brokenLo, brokenHi) = (Math.Min(lo, now), Math.Max(hi, now), Math.Min(brokenLo, stutter), Math.Max(brokenHi, stutter));
                pool.Tick(1 / 60.0, Vector3.Zero, 1, none);
            }
            Expect("N3 the lit tube follows the light's factor, outage 0.08 included", follows && Math.Abs(lo - 0.08) < 2e-3 && hi > 1, $"{follows} {lo}..{hi}");
            Expect("N3 the other placement keeps the template's energy",
                   Surfaces(b).Single(s => s.Mat.ResourceName == "neon_0").Mat.EmissionEnergyMultiplier == baseEnergy, "");
            Expect("N3 one own material per driven surface", sign.Copies == 2, $"{sign.Copies}");
            Expect("N4 the stutter goes dark and comes back", Math.Abs(brokenLo - 0.05) < 2e-3 && brokenHi > 0.95, $"{brokenLo}..{brokenHi}");

            // ---- N5 ----
            var cutSign = SignTubes.Apply(b, 1.0)!;
            var clip = new[] { new P2(-2, -2), new P2(2, -2), new P2(2, 2), new P2(-2, 2) };
            var cut = CutMaterials.Apply(b, clip, null, null, n => n.Transform);
            Expect("N5 the sign is cut", cut is { Fallbacks: 0 } && cut.Entries.Count > 0, $"{cut?.Entries.Count}/{cut?.Fallbacks}");
            double cutLo = 9;
            for (int i = 0; i < 1200; i++)
            {
                cutSign.Tick(1 / 60.0, null, null);
                foreach (var en in cut!.Entries)
                    if (en.Source is null && en.Mesh.Mesh.SurfaceGetMaterial(en.Surface).ResourceName == "neon_flicker_0")
                        cutLo = Math.Min(cutLo, ((ShaderMaterial)en.Material).GetShaderParameter("emission_energy").AsDouble() / baseEnergy);
            }
            Expect("N5 the cut copy stutters through its uniform", Math.Abs(cutLo - 0.05) < 2e-3 && cutSign.Copies == 0, $"{cutLo} {cutSign.Copies}");

            // ---- N6 ----
            int lamps() => pool.Lamps.Count(l => l.Visible);
            Expect("N6 the sign's light holds a slot", lamps() == 1, $"{lamps()}");
            var sw = Bench.BenchSwitches.Apply("no-signs", new Bench.BenchSwitchContext());
            void Frames() { for (int i = 0; i < 60; i++) { sign.Tick(0.02, pool, handle); pool.Tick(0.02, Vector3.Zero, 1, none); } }
            Frames();
            Expect("N6 no-signs: hidden and dark", sw.Applied && !litA.Mesh.Visible && lamps() == 0, $"{sw.Detail} {litA.Mesh.Visible} {lamps()}");
            sw.Restore();
            Frames();
            Expect("N6 restored", litA.Mesh.Visible && lamps() == 1, $"{litA.Mesh.Visible} {lamps()}");
            return $"signs N1..N6 ok (outage {lo:0.00}, stutter {brokenLo:0.00}..{brokenHi:0.00})";
        }
        finally
        {
            SignTubes.Off = was;
            foreach (var t in templates) t.Free();
            root.QueueFree();
        }
    }
}
