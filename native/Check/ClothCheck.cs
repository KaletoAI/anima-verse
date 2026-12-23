using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using AnimaNative.Figures;
using AnimaNative.Gltf;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check cloth</c> (part of every <c>--check</c>): the cloth motion (<see cref="ClothMotionModifier"/> over the core
/// <see cref="ClothMotion"/>) on the fixture <c>fixtures/cloth/tube.glb</c> (README "Cloth motion", written by
/// <c>tools/cloth_glb.py</c>): a skinned cylinder body r 0.15 m whose middle band is the hidden <c>body_under</c>, and a
/// silk tube r 0.165 m from y 1.0 to 1.5 on it. All bones keep their bind rotation, so bind space is the figure's
/// space shifted by the root, and the expectations follow from the solver's rules:
///
///   K1 the import: <c>body_under</c> is one surface of 432 faces that no node draws; one piece with its silk block;
///   K2 the option off: nothing is swapped, the hidden body stays hidden;
///   K3 on and near: the piece wears its simulated copy and the hidden body shows;
///   K4 at rest the drape carries its own weight (relative gravity is zero in the bind pose): 2 s of steps move no
///      vertex more than 1 mm; the copy's vertex buffer holds exactly the output;
///   K5 walking +x at 1.5 m/s for 0.67 s the free hem trails (its mean x lies behind the skin's), the held top ring
///      follows the skin, and no vertex enters the body (radius ≥ 0.15 m − 1 mm);
///   K6 3 s after stopping the hem is back within 3 mm median;
///   K7 a 3 m jump in one frame restarts the cloth on the skin (≤ 1 mm);
///   K8 a frozen world steps nothing (the output stays bit-identical);
///   K9 the low tier and a camera past 12 m wear the template again and hide the body under the clothing.
/// </summary>
public static class ClothCheck
{
    private const double Dt = 1.0 / 60;

    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        var glb = File.ReadAllBytes(Path.Combine(fixtures, "cloth", "tube.glb"));
        var world = new Node3D { Name = "ClothWorld" };
        host.AddChild(world);
        bool wasEnabled = ClothMotionModifier.EnabledGlobal;
        var wasCamera = ClothMotionModifier.Camera;
        try
        {
            // ---- K1 the import ----
            var (doc, state, _) = GlbLoader.Parse(GlbLoader.Prepare(glb), "tube.glb");
            var root = GlbLoader.Generate(doc, state, "tube.glb");
            var under = GlbLoader.BodyUnder(state);
            Expect("K1 body_under found", under is not null, "no mesh named body_under");
            Expect("K1 body_under faces", under!.GetSurfaceCount() == 1 && under.SurfaceGetArrayIndexLen(0) == 432 * 3,
                   $"{under.GetSurfaceCount()} surfaces, {under.SurfaceGetArrayIndexLen(0) / 3} faces");
            world.AddChild(root);
            var skel = ClipLibrary.Find<Skeleton3D>(root) ?? throw new InvalidOperationException("cloth: no skeleton");
            Expect("K1 body_under undrawn", !Walk(root).OfType<MeshInstance3D>().Any(m => m.Mesh == under), "a node draws it");
            var mod = ClothMotionModifier.TryCreate(root, skel, under, null, null)
                      ?? throw new InvalidOperationException("cloth: K1 no modifier for a piece with extras.garment.cloth");
            mod.Manual = true;
            mod.Synchronous = true;

            // ---- K2 the option off ----
            ClothMotionModifier.EnabledGlobal = false;
            ClothMotionModifier.Camera = new Vector3(0, 1.3f, 3);
            mod.StepNow(Dt);
            var drawn = mod.Drawn(0);
            Expect("K2 off: template", !mod.Simulating && drawn.Mesh.Mesh == drawn.Template && !mod.BodyUnderShown, "swapped");

            // ---- K3 on and near ----
            ClothMotionModifier.EnabledGlobal = true;
            var watch = Stopwatch.StartNew();
            while (!mod.Built && mod.BuildError is null && watch.Elapsed.TotalSeconds < 30)
            {
                mod.StepNow(Dt);
                await host.ToSignal(host.GetTree(), SceneTree.SignalName.ProcessFrame);
            }
            Expect("K3 built", mod.Built, mod.BuildError ?? "timed out");
            mod.StepNow(Dt);
            drawn = mod.Drawn(0);
            Expect("K3 on: copy", mod.Simulating && drawn.Clone is not null && drawn.Mesh.Mesh == drawn.Clone, "template still drawn");
            Expect("K3 on: hidden body shown", mod.BodyUnderShown, "hidden");
            var piece = mod.Pieces.Single();
            Expect("K1 piece", piece.Name == "garment_clothing_tube" && piece.Fabric == "silk", $"{piece.Name} {piece.Fabric}");
            GD.Print($"[check-cloth] K1 piece {piece.Name}: {piece.Particles} particles, {piece.Held} held, built in {watch.ElapsedMilliseconds} ms");

            // ---- K4 at rest ----
            for (int i = 0; i < 120; i++) mod.StepNow(Dt);
            var (outp, rest) = mod.Output(0);
            double restDev = Enumerable.Range(0, rest.Length).Max(v => Dev(outp, rest, v));
            Near("K4 rest drift (m)", restDev, 0, 1e-3);
            var buffer = RenderingServer.MeshGetSurface(drawn.Clone!.GetRid(), 0)["vertex_data"].AsByteArray();
            double upload = 0;
            for (int v = 0; v < rest.Length; v++)
                for (int k = 0; k < 3; k++)
                    upload = Math.Max(upload, Math.Abs(BitConverter.ToSingle(buffer, drawn.Layout.PosOffset + v * drawn.Layout.PosStride + 4 * k) - outp[3 * v + k]));
            Near("K4 uploaded buffer = output", upload, 0, 1e-6);

            // ---- K5 walking ----
            var hem = Ring(rest, 1.0f);
            var top = Ring(rest, 1.5f);
            double minRadius = double.MaxValue, stepMs = 0;
            for (int i = 0; i < 40; i++)
            {
                root.Position += new Vector3(0.025f, 0, 0);
                var t = Stopwatch.StartNew();
                mod.StepNow(Dt);
                stepMs = Math.Max(stepMs, t.Elapsed.TotalMilliseconds);
                for (int v = 0; v < rest.Length; v++) minRadius = Math.Min(minRadius, Math.Sqrt(outp[3 * v] * outp[3 * v] + outp[3 * v + 2] * outp[3 * v + 2]));
            }
            double trail = hem.Average(v => outp[3 * v] - rest[v].X);
            double topDev = top.Max(v => Dev(outp, rest, v));
            Expect("K5 hem trails", trail < -0.003, $"mean hem dx {trail * 1000:0.0} mm");
            Near("K5 top ring held", topDev, 0, 1e-3);
            Expect("K5 outside the body", minRadius >= 0.149, $"min radius {minRadius:0.0000}");
            GD.Print($"[check-cloth] K5 hem trails {-trail * 1000:0.0} mm, top {topDev * 1000:0.00} mm, min radius {minRadius:0.0000} m, worst step {stepMs:0.0} ms");

            // ---- K6 stopping ----
            for (int i = 0; i < 180; i++) mod.StepNow(Dt);
            var back = hem.Select(v => Dev(outp, rest, v)).OrderBy(d => d).ToList();
            Near("K6 hem back (median, m)", back[back.Count / 2], 0, 3e-3);

            // ---- K7 a jump ----
            for (int i = 0; i < 10; i++) { root.Position += new Vector3(0.025f, 0, 0); mod.StepNow(Dt); }
            root.Position += new Vector3(3, 0, 0);
            mod.StepNow(Dt);
            Near("K7 jump restarts on the skin", Enumerable.Range(0, rest.Length).Max(v => Dev(outp, rest, v)), 0, 1e-3);

            // ---- K8 frozen ----
            for (int i = 0; i < 10; i++) { root.Position += new Vector3(0.025f, 0, 0); mod.StepNow(Dt); }
            var before = (float[])outp.Clone();
            mod.Frozen = true;
            root.Position += new Vector3(0.025f, 0, 0);
            mod.StepNow(Dt);
            mod.Frozen = false;
            Expect("K8 frozen steps nothing", before.SequenceEqual(outp), "moved");

            // ---- K9 far ----
            mod.Far = true;
            mod.StepNow(Dt);
            drawn = mod.Drawn(0);
            Expect("K9 low tier: template", !mod.Simulating && drawn.Mesh.Mesh == drawn.Template && !mod.BodyUnderShown, "still simulated");
            mod.Far = false;
            mod.StepNow(Dt);
            Expect("K9 near again", mod.Simulating, "not simulated");
            ClothMotionModifier.Camera = root.GlobalPosition + new Vector3(0, 1.3f, 20);
            mod.StepNow(Dt);
            Expect("K9 past 12 m: template", !mod.Simulating && mod.Drawn(0).Mesh.Mesh == drawn.Template && !mod.BodyUnderShown, "still simulated");
            mod.Release();
            string real = await RealFigure(world);
            return $"cloth K1–K9 ok (hem trails {-trail * 1000:0.0} mm, worst step {stepMs:0.0} ms){real}";
        }
        finally
        {
            ClothMotionModifier.EnabledGlobal = wasEnabled;
            ClothMotionModifier.Camera = wasCamera;
            world.QueueFree();
        }
    }

    /// <summary>
    /// K10 (information): a real assembled figure named by <c>ANIMA_CLOTH_FIGURE</c> (a full-tier GLB with
    /// <c>extras.garment.cloth</c>): its pieces, the build time and the step time over a 1.5 m/s walk with a turn.
    /// </summary>
    private static async Task<string> RealFigure(Node3D world)
    {
        var path = System.Environment.GetEnvironmentVariable("ANIMA_CLOTH_FIGURE");
        if (string.IsNullOrEmpty(path) || !File.Exists(path)) return "";
        var (doc, state, _) = GlbLoader.Parse(GlbLoader.Prepare(File.ReadAllBytes(path)), Path.GetFileName(path));
        var root = GlbLoader.Generate(doc, state, path);
        world.AddChild(root);
        var skel = ClipLibrary.Find<Skeleton3D>(root) ?? throw new InvalidOperationException("cloth: K10 no skeleton");
        var mod = ClothMotionModifier.TryCreate(root, skel, GlbLoader.BodyUnder(state), null, null)
                  ?? throw new InvalidOperationException("cloth: K10 no cloth piece");
        mod.Manual = true;
        ClothMotionModifier.Camera = new Vector3(0, 1.3f, 3);
        var watch = Stopwatch.StartNew();
        while (!mod.Built && mod.BuildError is null && watch.Elapsed.TotalSeconds < 120)
        {
            mod.StepNow(Dt);
            await world.ToSignal(world.GetTree(), SceneTree.SignalName.ProcessFrame);
        }
        Expect("K10 built", mod.Built, mod.BuildError ?? "timed out");
        long buildMs = watch.ElapsedMilliseconds;
        var main = new List<double>();
        var solve = new List<double>();
        var waits = new List<double>();
        for (int i = 0; i < 240; i++)
        {
            if (i < 120) root.Position += new Vector3(0.025f, 0, 0);
            else if (i < 150) root.RotateY(Mathf.Pi / 30);
            mod.StepNow(Dt);
            main.Add(mod.LastStepMs - mod.LastWaitMs);
            waits.Add(mod.LastWaitMs);
            if (i > 0) solve.Add(mod.LastSolveMs);
            if (i % 30 == 29) ClothMotionModifier.Camera = root.GlobalPosition + new Vector3(0, 1.3f, 3);
            // the game's frame: 1/60 s
            await world.ToSignal(world.GetTree().CreateTimer(Dt), SceneTreeTimer.SignalName.Timeout);
        }
        mod.Finish();
        waits.Sort();
        main.Sort();
        solve.Sort();
        var times = solve;
        foreach (var p in mod.Pieces) GD.Print($"[check-cloth] K10 {p.Name}: {p.Fabric}, {p.Particles} particles, {p.Held} held");
        var line = $"[check-cloth] K10 {Path.GetFileName(path)}: built {buildMs} ms; main thread median {main[main.Count / 2]:0.00} ms, "
                   + $"p95 {main[main.Count * 95 / 100]:0.00} ms (+ waiting p95 {waits[waits.Count * 95 / 100]:0.0} ms); worker solve median {solve[solve.Count / 2]:0.0} ms, p95 {solve[solve.Count * 95 / 100]:0.0} ms; {mod.LateSteps} of 240 frames late; under shown {mod.BodyUnderShown}";
        GD.Print(line);
        mod.Release();
        return $"; K10 main {main[main.Count / 2]:0.00} ms, solve {times[times.Count / 2]:0.0} ms";
    }

    private static double Dev(float[] o, System.Numerics.Vector3[] r, int v)
        => Math.Sqrt(Sq(o[3 * v] - r[v].X) + Sq(o[3 * v + 1] - r[v].Y) + Sq(o[3 * v + 2] - r[v].Z));

    private static double Sq(double x) => x * x;

    private static List<int> Ring(System.Numerics.Vector3[] rest, float y)
        => Enumerable.Range(0, rest.Length).Where(v => Math.Abs(rest[v].Y - y) < 1e-4).ToList();

    private static IEnumerable<Node> Walk(Node n)
    {
        yield return n;
        foreach (var c in n.GetChildren()) foreach (var d in Walk(c)) yield return d;
    }

    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"cloth: {what} FAILED ({detail})");
    }

    private static void Near(string what, double got, double want, double tol)
    {
        Expect(what, double.IsFinite(got) && Math.Abs(got - want) <= tol, $"got {got:0.######}, want {want:0.######} ± {tol}");
        GD.Print($"[check-cloth] {what}: {got:0.######}");
    }
}
