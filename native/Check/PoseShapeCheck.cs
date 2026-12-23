using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using AnimaNative.Figures;
using AnimaNative.Gltf;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check poseshapes</c> (part of every <c>--check</c>): the pose shapes of draped garments (<see cref="PoseShapeDriver"/>
/// over the core <see cref="PoseShapes"/>, docs/schnittstellen-3d.md § A3a) on the fixture
/// <c>fixtures/poseshapes/figure.glb</c> (README "Pose shapes", written by <c>tools/pose_shapes_glb.py</c>). The expected
/// weights are the closed forms of scripts/smoke_pose_shapes.mjs: G = exp(−π²), A = exp(−π²/1.21). A deformed vertex is
/// computed from the imported arrays the way the renderer does it (blend shapes, then the skin):
///
///   P1 the import: names in order, every target position = base + the generator's delta, the garments' target normals =
///      the base normals (POSITION-only targets), the body's mouth normals = the turned ones;
///   P2 the binding: the skirt drives "sit" alone ("other" is in no payload, "kneel" is not on the mesh), the top drives
///      both arm targets with ONE group (arm_r names joints the rig lacks), the body is not bound;
///   P3 the bind pose: sit G / (1 + 2G), arms_down_l A / (1 + A), arms_down_r 0;
///   P4 sitting, the hips leaned 30° about X, the figure turned 90° and moved: sit w = 1 / (1 + G + G²), and every skirt
///      vertex p stands at h + Rx(30°)(p + (0, 0, 0.2 (1 − p.y)) w − h), h = (0, 1, 0);
///   P5 the left arm down: arms_down_l u = 1 / (1 + A), and every vertex p of the top at p + (u (p.y − 1.2) / 3, 0, 0);
///   P6 an unchanged pose writes no weight, a slow one only in steps of 1e-4 and without drift; a frame allocates nothing;
///   P7 the body's own mouth_open keeps the value its owner gave it;
///   P8 with the cloth motion: a simulated piece wears a copy without blend shapes and hangs on its DRAPE (≤ 1 mm, no
///      morph on top of the solver's result); with the simulation off the template has its weights again;
///   P9 a Figure has the weights from SetBody on and drives them in UpdateFigure, on the low tier too (the server grafts a
///      template garment's full fit, morphs included, onto the decimated body); a model swap binds the new body, a body
///      without shapes has no driver;
///   P10 the underwater ghost, an instance of its own, takes the same weights, and none while its source is simulated.
/// </summary>
public static class PoseShapeCheck
{
    private static readonly double G = Math.Exp(-Math.PI * Math.PI), A = Math.Exp(-Math.PI * Math.PI / 1.21);
    private static readonly double SitRest = G / (1 + 2 * G), SitFull = 1 / (1 + G + G * G), ArmRest = A / (1 + A), ArmFull = 1 / (1 + A);
    private const double Dt = 1.0 / 60;

    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        var glb = File.ReadAllBytes(Path.Combine(fixtures, "poseshapes", "figure.glb"));
        var world = new Node3D { Name = "PoseShapeWorld" };
        host.AddChild(world);
        bool wasEnabled = ClothMotionModifier.EnabledGlobal;
        var wasCamera = ClothMotionModifier.Camera;
        try
        {
            var (root, skel) = Load(glb, "figure.glb");
            world.AddChild(root);
            var body = Mesh(root, "Body");
            var skirt = Mesh(root, "garment_clothing_skirt");
            var top = Mesh(root, "garment_clothing_top");

            // ---- P1 the import ----
            Import(skirt, new[] { "other", "sit" }, new Func<Vector3, Vector3>[] { _ => new(0, 0.5f, 0), SitDelta });
            Import(top, new[] { "arms_down_l", "arms_down_r" }, new Func<Vector3, Vector3>[] { ArmDelta, p => -ArmDelta(p) });
            Import(body, new[] { MouthOpen.Target }, new Func<Vector3, Vector3>[] { p => new(0, 0, p.Y >= 1.6f - 1e-4f ? 0.02f : 0) },
                   (p, n) => p.Y >= 1.6f - 1e-4f ? (n + Vector3.Up).Normalized() : n);

            // ---- P2 the binding ----
            var driver = PoseShapeDriver.TryCreate(root, skel, null) ?? throw new InvalidOperationException("poseshapes: P2 no driver");
            Expect("P2 two garments", driver.Count == 2 && driver.Garment(0).Mesh == skirt && driver.Garment(1).Mesh == top, $"{driver.Count}");
            Expect("P2 the skirt drives sit", driver.Garment(0).Blend.Names.SequenceEqual(new[] { "sit" }) && driver.Garment(0).Blend.Morphs[0] == 1,
                   string.Join(",", driver.Garment(0).Blend.Names));
            Expect("P2 the top drives both arms with one group", driver.Garment(1).Blend.Names.Length == 2 && driver.Garment(1).Blend.Groups == 1,
                   $"{driver.Garment(1).Blend.Groups} groups");

            // ---- P3 the bind pose ----
            driver.Update();
            Weights("P3", skirt, 0, SitRest);
            Weights("P3", top, ArmRest, 0);

            // ---- P4 sitting ----
            root.Transform = new Transform3D(new Basis(Vector3.Up, Mathf.Pi / 2), new Vector3(3, 0.5f, -2));
            Sit(skel, 30);
            driver.Update();
            Weights("P4", skirt, 0, SitFull);
            Weights("P4", top, ArmRest, 0);
            var h = Vector3.Up;
            var lean = new Basis(Vector3.Right, Mathf.Pi / 6);
            double sit = Deformed(skirt, skel, p => h + lean * (p + SitDelta(p) * (float)SitFull - h));
            Near("P4 deformed skirt (m)", sit, 0, 1e-5);
            Near("P4 the hem moved (m)", Deformed(skirt, skel, p => h + lean * (p - h)), 0.1 * SitFull, 1e-5);

            // ---- P5 the arm down ----
            skel.ResetBonePoses();
            Turn(skel, "LeftArm", Vector3.Back, -90);
            driver.Update();
            Weights("P5", skirt, 0, SitRest);
            Weights("P5", top, ArmFull, 0);
            Near("P5 deformed top (m)", Deformed(top, skel, p => p + ArmDelta(p) * (float)ArmFull), 0, 1e-5);

            // ---- P7 the mouth, P6 nothing changed ----
            body.SetBlendShapeValue(0, 0.4f);
            int writes = driver.Writes;
            driver.Update();
            Expect("P6 an unchanged pose writes nothing", driver.Writes == writes, $"{driver.Writes - writes} writes");
            int arm = Bone(skel, "LeftArm");
            var armPose = skel.GetBonePoseRotation(arm);
            long allocated = 0;
            var clock = new Stopwatch();
            for (int i = 0; i < 400; i++)
            {
                skel.SetBonePoseRotation(arm, armPose * new Quaternion(Vector3.Right, 0.001f * (i % 7)) * new Quaternion(Vector3.Up, 0.001f * i));
                if (i == 200) { allocated = GC.GetAllocatedBytesForCurrentThread(); clock.Start(); }
                driver.Update();
            }
            clock.Stop();
            allocated = GC.GetAllocatedBytesForCurrentThread() - allocated;
            Expect("P6 a frame allocates nothing", allocated == 0, $"{allocated} bytes in 200 frames");
            Expect("P6 a changed pose writes", driver.Writes > writes, "no write");
            double us = clock.Elapsed.TotalMilliseconds * 1000 / 200;
            Expect("P7 the mouth keeps its value", body.GetBlendShapeValue(0) == 0.4f, $"{body.GetBlendShapeValue(0)}");

            // P6 a slow turn: fewer writes than frames, what is drawn never 1e-4 behind what the pose asks for
            int slowWrites = driver.Writes;
            double behind = 0;
            for (int i = 0; i < 400; i++)
            {
                skel.SetBonePoseRotation(arm, armPose * new Quaternion(Vector3.Right, Mathf.DegToRad(0.05f * i)));
                driver.Update();
                var b = driver.Garment(1).Blend;
                for (int k = 0; k < b.Morphs.Length; k++) behind = Math.Max(behind, Math.Abs(top.GetBlendShapeValue(b.Morphs[k]) - b.Weights[k]));
            }
            Expect("P6 a slow change does not drift", behind < 1.001e-4 && driver.Writes - slowWrites < 400, $"{behind} behind, {driver.Writes - slowWrites} writes");

            // ---- P8 the cloth motion ----
            skel.ResetBonePoses();
            root.Transform = Transform3D.Identity;
            var cloth = ClothMotionModifier.TryCreate(root, skel, null, null, null) ?? throw new InvalidOperationException("poseshapes: P8 no cloth piece");
            cloth.Manual = cloth.Synchronous = true;
            ClothMotionModifier.EnabledGlobal = true;
            ClothMotionModifier.Camera = new Vector3(0, 1.3f, 3);
            Sit(skel, 0);
            driver.Update();
            Weights("P8 before", skirt, 0, SitFull);
            var watch = Stopwatch.StartNew();
            while (!cloth.Built && cloth.BuildError is null && watch.Elapsed.TotalSeconds < 30)
            {
                cloth.StepNow(Dt);
                await host.ToSignal(host.GetTree(), SceneTree.SignalName.ProcessFrame);
            }
            Expect("P8 built", cloth.Built, cloth.BuildError ?? "timed out");
            for (int i = 0; i < 30; i++) { driver.Update(); cloth.StepNow(Dt); }
            Expect("P8 simulated: a copy without blend shapes", cloth.Simulating && skirt.Mesh != cloth.Drawn(0).Template && skirt.GetBlendShapeCount() == 0,
                   $"{skirt.GetBlendShapeCount()} blend shapes");
            var (solved, drape) = cloth.Output(0);
            Near("P8 the cloth hangs on its drape (m)", Enumerable.Range(0, drape.Length).Max(v =>
                new Vector3(solved[3 * v] - drape[v].X, solved[3 * v + 1] - drape[v].Y, solved[3 * v + 2] - drape[v].Z).Length()), 0, 1e-3);
            ClothMotionModifier.EnabledGlobal = false;
            cloth.StepNow(Dt);
            Expect("P8 off: the template", !cloth.Simulating && skirt.GetBlendShapeCount() == 2, $"{skirt.GetBlendShapeCount()} blend shapes");
            Expect("P8 off: the engine dropped the weights", skirt.GetBlendShapeValue(1) == 0, $"{skirt.GetBlendShapeValue(1)}");
            driver.Update();   // the same pose: written again although no weight changed
            Weights("P8 after", skirt, 0, SitFull);
            // as the figure wires them: the template comes back with its weights at once, before the next Update
            cloth.PoseShapes = driver;
            ClothMotionModifier.EnabledGlobal = true;
            cloth.StepNow(Dt);
            driver.Update();
            Expect("P8 simulated again", cloth.Simulating && skirt.GetBlendShapeCount() == 0, $"{skirt.GetBlendShapeCount()} blend shapes");
            ClothMotionModifier.EnabledGlobal = false;
            cloth.StepNow(Dt);
            Weights("P8 back in the same frame", skirt, 0, SitFull);
            cloth.Release();

            // ---- P9 the figure ----
            var fig = new Figure("PoseShapes") { SecondaryManual = true, Procedural = false };
            world.AddChild(fig);
            var first = Wear(fig, glb);
            var firstSkirt = Mesh(first.Root, "garment_clothing_skirt");
            Weights("P9 before the first UpdateFigure", firstSkirt, 0, SitRest);
            Expect("P9 the figure bound its garments", fig.PoseShapes?.Count == 2 && fig.ClothMotion?.PoseShapes == fig.PoseShapes, $"{fig.PoseShapes?.Count}");
            Sit(first.Skel, 0);
            fig.UpdateFigure(Dt);
            Weights("P9 UpdateFigure", firstSkirt, 0, SitFull);
            fig.LoadedTier = FigureTier.Low;
            var second = Wear(fig, glb);
            var secondSkirt = Mesh(second.Root, "garment_clothing_skirt");
            fig.UpdateFigure(Dt);
            Weights("P9 the new body, low tier", secondSkirt, 0, SitRest);
            Weights("P9 the old body is left alone", firstSkirt, 0, SitFull);

            // ---- P10 the ghost ----
            fig.SetSubmerged(0.8);
            var ghost = fig.Ghost!.Parts.Single(g => g.GetParent() == secondSkirt);
            fig.UpdateFigure(Dt);
            Weights("P10 a new ghost", ghost, 0, SitRest);
            Sit(second.Skel, 0);
            fig.UpdateFigure(Dt);
            Weights("P10 the ghost follows", ghost, 0, SitFull);
            var figCloth = fig.ClothMotion!;
            figCloth.Manual = figCloth.Synchronous = true;
            fig.LoadedTier = FigureTier.Full;
            ClothMotionModifier.EnabledGlobal = true;
            watch.Restart();
            while (!figCloth.Simulating && figCloth.BuildError is null && watch.Elapsed.TotalSeconds < 30)
            {
                fig.UpdateFigure(Dt);
                figCloth.StepNow(Dt);
                await host.ToSignal(host.GetTree(), SceneTree.SignalName.ProcessFrame);
            }
            Expect("P10 simulated", figCloth.Simulating && ghost.GetBlendShapeCount() == 2, figCloth.BuildError ?? "timed out");
            Weights("P10 the source is simulated: no weight in the same frame", ghost, 0, 0);
            fig.UpdateFigure(Dt);
            Weights("P10 nor in the next one", ghost, 0, 0);
            ClothMotionModifier.EnabledGlobal = false;
            figCloth.StepNow(Dt);
            Weights("P10 the template is back", secondSkirt, 0, SitFull);
            Weights("P10 the ghost with it", ghost, 0, SitFull);
            fig.SetSubmerged(null);
            Wear(fig, File.ReadAllBytes(Path.Combine(fixtures, "cloth", "tube.glb")));
            Expect("P9 a body without shapes has no driver", fig.PoseShapes is null, "a driver");
            fig.UpdateFigure(Dt);

            string real = Real(world);
            return $"pose shapes P1–P10 ok (skirt {sit * 1e6:0.0} µm off the hand value, {us:0.0} µs per figure and frame, 0 bytes){real}";
        }
        finally
        {
            ClothMotionModifier.EnabledGlobal = wasEnabled;
            ClothMotionModifier.Camera = wasCamera;
            world.QueueFree();
        }
    }

    /// <summary>P11 (information): a served figure GLB named by <c>ANIMA_POSE_FIGURE</c>: its garments, the weights with both
    /// thighs turned −60° and both upper arms 50° about their own X, and the time per frame.</summary>
    private static string Real(Node3D world)
    {
        var path = System.Environment.GetEnvironmentVariable("ANIMA_POSE_FIGURE");
        if (string.IsNullOrEmpty(path) || !File.Exists(path)) return "";
        var (root, skel) = Load(File.ReadAllBytes(path), Path.GetFileName(path));
        world.AddChild(root);
        var driver = PoseShapeDriver.TryCreate(root, skel, null);
        if (driver is null) return "; P11 no pose shapes";
        foreach (var (name, deg) in new[] { ("LeftUpLeg", -60f), ("RightUpLeg", -60f), ("LeftArm", 50f), ("RightArm", 50f) })
        {
            int b = Bone(skel, name);
            skel.SetBonePoseRotation(b, skel.GetBonePoseRotation(b) * new Quaternion(Vector3.Right, Mathf.DegToRad(deg)));
        }
        driver.Update();
        for (int i = 0; i < driver.Count; i++)
        {
            var (mesh, blend) = driver.Garment(i);
            GD.Print($"[check-poseshapes] P11 {mesh.Name}: " + string.Join(" ", blend.Names.Select((n, k) => $"{n}={blend.Weights[k].ToString("0.0000000", System.Globalization.CultureInfo.InvariantCulture)}")));
        }
        var clock = Stopwatch.StartNew();
        for (int i = 0; i < 500; i++) driver.Update();
        return $"; P11 {driver.Count} garments, {clock.Elapsed.TotalMilliseconds * 2:0.0} µs per frame";
    }

    private static (Node3D Root, Skeleton3D Skel) Load(byte[] glb, string label)
    {
        var (doc, state, _) = GlbLoader.Parse(GlbLoader.Prepare(glb), label);
        var root = GlbLoader.Generate(doc, state, label);
        return (root, ClipLibrary.Find<Skeleton3D>(root) ?? throw new InvalidOperationException($"poseshapes: {label} has no skeleton"));
    }

    private static (Node3D Root, Skeleton3D Skel) Wear(Figure fig, byte[] glb)
    {
        // a figure wears a duplicate of the template's scene (FigureManager.Instantiate)
        var (template, _) = Load(glb, "figure");
        var root = (Node3D)template.Duplicate();
        template.Free();
        var skel = ClipLibrary.Find<Skeleton3D>(root)!;
        var body = new Node3D { Name = "Body" };
        body.AddChild(root);
        fig.SetBody(body, true, skel, null);
        return (root, skel);
    }

    private static Vector3 SitDelta(Vector3 p) => new(0, 0, 0.2f * (1 - p.Y));
    private static Vector3 ArmDelta(Vector3 p) => new((p.Y - 1.2f) / 3, 0, 0);

    /// <summary>Both thighs level, both shins down, the hips leaned about X: turns about MODEL axes.</summary>
    private static void Sit(Skeleton3D skel, float leanDeg)
    {
        Turn(skel, "Hips", Vector3.Right, leanDeg);
        foreach (var side in new[] { "Left", "Right" }) { Turn(skel, side + "UpLeg", Vector3.Right, -90); Turn(skel, side + "Leg", Vector3.Right, 90); }
    }

    /// <summary>Turn a joint about a model axis from its rest: rest · B⁻¹ · Q · B, B the joint's bind rotation in the model.</summary>
    private static void Turn(Skeleton3D skel, string name, Vector3 axis, float deg)
    {
        int b = Bone(skel, name);
        var bind = skel.GetBoneGlobalRest(b).Basis.GetRotationQuaternion();
        skel.SetBonePoseRotation(b, skel.GetBoneRest(b).Basis.GetRotationQuaternion() * bind.Inverse() * new Quaternion(axis, Mathf.DegToRad(deg)) * bind);
    }

    private static int Bone(Skeleton3D skel, string name)
    {
        for (int i = 0; i < skel.GetBoneCount(); i++) if (BoneNames.Norm(skel.GetBoneName(i)) == name.ToLowerInvariant()) return i;
        throw new InvalidOperationException($"poseshapes: no joint {name}");
    }

    private static void Import(MeshInstance3D mi, string[] names, Func<Vector3, Vector3>[] deltas, Func<Vector3, Vector3, Vector3>? normal = null)
    {
        var mesh = (ArrayMesh)mi.Mesh;
        var got = Enumerable.Range(0, mesh.GetBlendShapeCount()).Select(i => mesh.GetBlendShapeName(i).ToString()).ToArray();
        Expect($"P1 {mi.Name} names", got.SequenceEqual(names), string.Join(",", got));
        Expect($"P1 {mi.Name} mode", mesh.BlendShapeMode == Godot.Mesh.BlendShapeMode.Normalized, $"{mesh.BlendShapeMode}");
        var arrays = mesh.SurfaceGetArrays(0);
        var p = arrays[(int)Godot.Mesh.ArrayType.Vertex].AsVector3Array();
        var n = arrays[(int)Godot.Mesh.ArrayType.Normal].AsVector3Array();
        var shapes = mesh.SurfaceGetBlendShapeArrays(0);
        double off = 0, turned = 0;
        for (int t = 0; t < names.Length; t++)
        {
            var tp = shapes[t][(int)Godot.Mesh.ArrayType.Vertex].AsVector3Array();
            var tn = shapes[t][(int)Godot.Mesh.ArrayType.Normal].AsVector3Array();
            Expect($"P1 {mi.Name} {names[t]} vertex count", tp.Length == p.Length && tn.Length == p.Length, $"{tp.Length} of {p.Length}");
            for (int v = 0; v < p.Length; v++)
            {
                off = Math.Max(off, tp[v].DistanceTo(p[v] + deltas[t](p[v])));
                turned = Math.Max(turned, tn[v].DistanceTo(normal?.Invoke(p[v], n[v]) ?? n[v]));
            }
        }
        Near($"P1 {mi.Name} target positions (m)", off, 0, 1e-6);
        Near($"P1 {mi.Name} target normals", turned, 0, 1e-4);   // 16-bit octahedral
    }

    /// <summary>The largest distance (m) of a vertex as the renderer draws it — (1 − Σw) · base + Σ w · target, weights up to
    /// 1e-4 skipped as the engine's skinning shader does, then the skin — from <paramref name="want"/> of its bind position.</summary>
    private static double Deformed(MeshInstance3D mi, Skeleton3D skel, Func<Vector3, Vector3> want)
    {
        var mesh = (ArrayMesh)mi.Mesh;
        var arrays = mesh.SurfaceGetArrays(0);
        var p = arrays[(int)Godot.Mesh.ArrayType.Vertex].AsVector3Array();
        var bones = arrays[(int)Godot.Mesh.ArrayType.Bones].AsInt32Array();
        var weights = arrays[(int)Godot.Mesh.ArrayType.Weights].AsFloat32Array();
        var shapes = mesh.SurfaceGetBlendShapeArrays(0).Select(s => s[(int)Godot.Mesh.ArrayType.Vertex].AsVector3Array()).ToArray();
        var skin = mi.Skin;
        int slots = bones.Length / p.Length;
        double worst = 0;
        for (int v = 0; v < p.Length; v++)
        {
            var sum = Vector3.Zero;
            float total = 0;
            for (int t = 0; t < shapes.Length; t++)
            {
                float w = mi.GetBlendShapeValue(t);
                if (Math.Abs(w) <= 1e-4f) continue;
                sum += w * shapes[t][v];
                total += w;
            }
            var bind = (1 - total) * p[v] + sum;
            var at = Vector3.Zero;
            for (int k = 0; k < slots; k++)
            {
                float w = weights[v * slots + k];
                if (w == 0) continue;
                int b = bones[v * slots + k];
                string name = skin.GetBindName(b);
                at += w * (skel.GetBoneGlobalPose(name.Length > 0 ? skel.FindBone(name) : skin.GetBindBone(b)) * skin.GetBindPose(b) * bind);
            }
            worst = Math.Max(worst, at.DistanceTo(want(p[v])));
        }
        return worst;
    }

    private static void Weights(string what, MeshInstance3D mi, params double[] want)
    {
        for (int i = 0; i < want.Length; i++) Near($"{what}: {mi.Name} weight {i}", mi.GetBlendShapeValue(i), want[i], 1e-6);
    }

    private static MeshInstance3D Mesh(Node root, string name) => Walk(root).OfType<MeshInstance3D>().Single(m => m.Name == name);

    private static IEnumerable<Node> Walk(Node n)
    {
        yield return n;
        foreach (var c in n.GetChildren()) foreach (var d in Walk(c)) yield return d;
    }

    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"poseshapes: {what} FAILED ({detail})");
    }

    private static void Near(string what, double got, double want, double tol)
    {
        Expect(what, double.IsFinite(got) && Math.Abs(got - want) <= tol, $"got {got:0.#########}, want {want:0.#########} ± {tol}");
        GD.Print($"[check-poseshapes] {what}: {got:0.#########}");
    }
}
