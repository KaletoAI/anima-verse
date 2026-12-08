using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using AnimaNative.Figures;
using AnimaNative.Overview;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check channels</c> (part of every <c>--check</c>): the channel guidance of a pair interaction THROUGH THE GODOT
/// GLUE — two real <see cref="Figure"/>s with programmatic skeletons and skins, entered into a
/// <see cref="PairChannelFrame"/>, the entering one's <see cref="SecondaryMotionModifier"/> stepped. The figures, the
/// 90-frame loop and every expected number are the cases of shared/test-vectors/channel_frame.json, which
/// scripts/export_channel_vectors.mjs records from the TypeScript (packages/scene-render: frameLoop.ts, secondaryMotion.ts,
/// chainBend.ts); <c>dotnet test</c> replays the same cases on the core at 1e-8. Here the bones go through Godot's
/// float poses, so the bound is 1e-4 m:
///
///   K1 per case [f1] [f3] [f5] [f6] [f7]: at every recorded frame the chain's joints and tip, each occupant's w, the
///      bend angle and whether the root angle turned — against the vector. ([f4] puts the receiving figure into another
///      interaction: the frame of this client never bends toward a non-member, so it has no counterpart here.)
///   K2 [f2], the same loop with the figures NOT entered (no partner, no bend), against the vector.
///   K3 the docstring's property [f] of the generator, on this client's own frames: while fully engaged and past the
///      opening, the tip's largest distance from the channel's bind axis is smaller guided than unguided (× 0.8 at
///      most; the generator prints 11.68 mm against 16.12 mm). w, that distance and the bend are printed over the loop.
///   K4 the engine steps it: both figures in the tree, the modifier not manual — one snapshot pass, one step and one
///      <see cref="PairChannelFrame.Completed"/> per frame, and the receiving figure's occupants name the entering one.
///   K5 (information) the cost of a frame of the pair, guided against unguided, and the bytes allocated per frame.
/// </summary>
internal partial class ChannelCheckDriver : Node
{
    public Action? Tick;
    public override void _Process(double delta) => Tick?.Invoke();
}

public static class ChannelCheck
{
    private const double PointTol = 1e-4, WeightTol = 1e-3, DegTol = 0.05;

    private static double N(JsonNode? n) => n!.GetValue<double>();

    private sealed class Pair
    {
        public required Figure A, B;
        public required Skeleton3D SkelA, SkelB;
        public required SecondaryMotionModifier Mod;
        public required PairChannelFrame Frame;
        public required PairPlay PlayA, PlayB;
        public ClipContact? Contact;
        public bool Entered;
    }

    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        var file = JsonNode.Parse(File.ReadAllText(Path.Combine(fixtures, "../../shared/test-vectors/channel_frame.json")))!;
        var cases = (JsonArray)file["cases"]!;
        JsonNode Case(string tag) => cases.First(c => c!["label"]!.GetValue<string>().StartsWith(tag, StringComparison.Ordinal))!;
        var world = new Node3D { Name = "ChannelWorld" };
        host.AddChild(world);
        try
        {
            // ---- K1 / K2: the vector cases through the glue ----
            double worstPoint = 0;
            var guidedRows = new List<(int Frame, double W, V3 Tip, double Deg)>();
            var freeTips = new List<V3>();
            foreach (var tag in new[] { "[f1]", "[f2]", "[f3]", "[f5]", "[f6]", "[f7]" })
            {
                var c = Case(tag);
                var d = c["args"]![0]!;
                var expect = ((JsonArray)c["expect"]!["frames"]!).ToDictionary(f => (int)N(f!["frame"]), f => f!);
                var pair = Make(world, d, tag.Trim('[', ']'));
                int k = 0;
                foreach (var f in (JsonArray)d["frames"]!)
                {
                    k++;
                    Step(pair, f!, manual: true);
                    var chain = pair.Mod.Motion.OpChains()[0];
                    var tip = chain.Point(chain.Segments);
                    var occupants = pair.Mod.Motion.ChannelOccupants();
                    var bend = pair.A.PairEntry is { Live: true, Bends.Count: > 0 } e ? e.Bends[0] : null;
                    if (tag == "[f1]") guidedRows.Add((k, occupants.Count > 0 ? occupants[0].W : 0, tip, bend?.Deg ?? 0));
                    if (tag == "[f2]") freeTips.Add(tip);
                    if (!expect.TryGetValue(k, out var want)) continue;
                    var points = (JsonArray)want["points"]!;
                    Expect($"K1 {tag} frame {k}: chain points", points.Count == chain.Segments + 1, $"{chain.Segments + 1} against {points.Count}");
                    for (int i = 0; i < points.Count; i++)
                    {
                        var p = chain.Point(i);
                        double diff = Math.Max(Math.Abs(p.X - N(points[i]![0])), Math.Max(Math.Abs(p.Y - N(points[i]![1])), Math.Abs(p.Z - N(points[i]![2]))));
                        worstPoint = Math.Max(worstPoint, diff);
                        Expect($"K1 {tag} frame {k}: point {i}", diff <= PointTol, $"off by {diff:0.#######} m");
                    }
                    var wantOcc = (JsonArray)want["occupants"]!;
                    Expect($"K1 {tag} frame {k}: occupants", occupants.Count == wantOcc.Count, $"{occupants.Count} against {wantOcc.Count}");
                    for (int i = 0; i < wantOcc.Count; i++)
                    {
                        Expect($"K1 {tag} frame {k}: occupant {i} channel", occupants[i].Channel == wantOcc[i]!["channel"]!.GetValue<string>(), occupants[i].Channel);
                        Expect($"K1 {tag} frame {k}: occupant {i} w", Math.Abs(occupants[i].W - N(wantOcc[i]!["w"])) <= WeightTol, $"{occupants[i].W:0.####} against {N(wantOcc[i]!["w"]):0.####}");
                        Expect($"K1 {tag} frame {k}: occupant {i} k", Math.Abs(occupants[i].K - N(wantOcc[i]!["k"])) <= 1e-3, $"{occupants[i].K:0.####} against {N(wantOcc[i]!["k"]):0.####}");
                    }
                    double wantDeg = want["bend"]?["deg"] is { } wd ? N(wd) : 0;
                    Expect($"K1 {tag} frame {k}: bend", Math.Abs((bend?.Deg ?? 0) - wantDeg) <= DegTol, $"{bend?.Deg ?? 0:0.###}° against {wantDeg:0.###}°");
                    Expect($"K1 {tag} frame {k}: root angle", (pair.A.PairEntry?.RootTurned ?? false) == want["rootTurned"]!.GetValue<bool>(), "differs");
                }
                Free(pair);
            }

            // ---- K3: guided against unguided ----
            var axisO = new V3(0.014, 1.008, 0.2);
            double Lateral(V3 p) => Math.Sqrt((p.X - axisO.X) * (p.X - axisO.X) + (p.Y - axisO.Y) * (p.Y - axisO.Y));
            double worstGuided = 0, worstFree = 0, maxDeg = 0;
            bool full = false;
            foreach (var (frame, w, tip, deg) in guidedRows)
            {
                maxDeg = Math.Max(maxDeg, deg);
                if (frame % 6 == 0) GD.Print($"[check-channels] frame {frame,2}: w {w:0.000}  tip off the axis {Lateral(tip) * 1000,6:0.00} mm (unguided {Lateral(freeTips[frame - 1]) * 1000,6:0.00} mm)  bend {deg,6:0.00}°");
                if (w != 1 || !(tip.Z > 0.2)) continue;
                full = true;
                worstGuided = Math.Max(worstGuided, Lateral(tip));
                worstFree = Math.Max(worstFree, Lateral(freeTips[frame - 1]));
            }
            Expect("K3 the engagement reaches w = 1 past the opening", full, "never");
            Expect("K3 guided < 0.8 × unguided", worstGuided < worstFree * 0.8, $"guided {worstGuided * 1000:0.00} mm, unguided {worstFree * 1000:0.00} mm");

            // ---- K4: the engine steps it ----
            var live = Make(world, Case("[f1]")["args"]![0]!, "live");
            int completed = 0;
            live.Frame.Completed += () => completed++;
            live.A.SecondaryManual = false;
            var loop = (JsonArray)Case("[f1]")["args"]![0]!["frames"]!;
            long takes0 = 0, takes = 0;
            int steps0 = 0, steps = 0, completed0 = 0, done = 0, frames = 30;
            string? from = null;
            // The figures are posed where the game poses them: in a node's _Process (FigureManager's), so the skeleton
            // updates of the frame run in the one message-queue flush after it.
            int ticked = 0;
            var driver = new ChannelCheckDriver
            {
                Tick = () =>
                {
                    foreach (var (who, _) in live.Frame.OccupantsOf("live-B")) from = who;   // last frame's, before Begin
                    // Counted from the first posed frame to the tick after the last one: what the engine did for them.
                    if (ticked == 0) (takes0, steps0, completed0) = (live.Frame.Takes, live.Mod.Steps, completed);
                    if (ticked == frames) (takes, steps, done) = (live.Frame.Takes - takes0, live.Mod.Steps - steps0, completed - completed0);
                    if (ticked < frames) Step(live, loop[ticked]!, manual: false);
                    ticked++;
                },
            };
            world.AddChild(driver);
            while (ticked <= frames) await host.ToSignal(host.GetTree(), SceneTree.SignalName.ProcessFrame);
            driver.QueueFree();
            Expect("K4 one snapshot pass per frame", takes == frames, $"{takes} passes in {frames} frames");
            Expect("K4 one step per frame", steps == frames, $"{steps} steps in {frames} frames");
            Expect("K4 one Completed per frame", done == frames, $"{done} in {frames} frames");
            Expect("K4 the receiving figure's occupants name the entering figure", from == "live-A", from ?? "none");
            Expect("K4 the exact skin matrices of the chain are pushed", live.Mod.PushedBinds >= 3, $"{live.Mod.PushedBinds}");
            Free(live);

            // ---- K5: cost ----
            var (guidedUs, guidedBytes) = Cost(world, Case("[f1]")["args"]![0]!, "cost-g");
            var (freeUs, freeBytes) = Cost(world, Case("[f2]")["args"]![0]!, "cost-u");
            var report = $"channels K1..K4 ok (5 guided cases + the unguided one against the TypeScript vectors, worst point {worstPoint * 1e6:0.0} µm; "
                         + $"tip off the axis guided {worstGuided * 1000:0.00} mm < unguided {worstFree * 1000:0.00} mm, bend ≤ {maxDeg:0.0}°; engine-stepped {steps}×); "
                         + $"pair frame {guidedUs:0.0} µs guided / {freeUs:0.0} µs unguided, {guidedBytes:0} B / {freeBytes:0} B allocated per frame";
            GD.Print($"[check-channels] {report}");
            return report;
        }
        finally
        {
            world.QueueFree();
        }
    }

    /// <summary>One frame of the pair: both figures posed, entered (unless the case runs without partners), updated;
    /// then the entering figure's modifier stepped by hand (<paramref name="manual"/>) or left to the engine.</summary>
    private static void Step(Pair p, JsonNode f, bool manual)
    {
        double dt = N(f["dt"]);
        p.Frame.Begin();
        foreach (var e in (JsonArray?)f["entering"]?["move"] ?? new JsonArray())
            p.SkelA.SetBonePosePosition((int)N(e![0]), new Vector3((float)N(e[1]), (float)N(e[2]), (float)N(e[3])));
        foreach (var e in (JsonArray?)f["receiving"]?["pose"] ?? new JsonArray())
            p.SkelB.SetBonePoseRotation((int)N(e![0]), new Quaternion((float)N(e[1]), (float)N(e[2]), (float)N(e[3]), (float)N(e[4])));
        if (p.Entered)
        {
            p.A.EnterPairFrame(p.Frame, p.PlayA, p.Contact);
            p.B.EnterPairFrame(p.Frame, p.PlayB, p.Contact);
        }
        p.A.UpdateFigure(dt);
        p.B.UpdateFigure(dt);
        if (manual) p.Mod.StepNow(dt);
    }

    /// <summary>The 90-frame loop three times on fresh figures: µs and allocated bytes per frame of the last two runs
    /// (pose writes, the figures' updates and the step — everything a pair adds to a frame, measured together).</summary>
    private static (double Us, double Bytes) Cost(Node3D world, JsonNode d, string name)
    {
        var pair = Make(world, d, name);
        var frames = ((JsonArray)d["frames"]!).Select(f => f!).ToArray();
        foreach (var f in frames) Step(pair, f, manual: true);
        long bytes0 = GC.GetAllocatedBytesForCurrentThread();
        var watch = Stopwatch.StartNew();
        for (int run = 0; run < 2; run++)
            foreach (var f in frames) Step(pair, f, manual: true);
        watch.Stop();
        long bytes = GC.GetAllocatedBytesForCurrentThread() - bytes0;
        Free(pair);
        return (watch.Elapsed.TotalMilliseconds * 1000 / (2 * frames.Length), (double)bytes / (2 * frames.Length));
    }

    private static void Free(Pair p)
    {
        p.A.QueueFree();
        p.B.QueueFree();
    }

    /// <summary>The case's two figures: skeletons from its bones (bind = rest), one skinned point surface each (the
    /// case's bind positions, four influences per vertex, one bind per bone in bone order), its collision payloads and
    /// the entering figure's motion; the contact data of a clip that declares the case's one relation.</summary>
    private static Pair Make(Node3D world, JsonNode d, string name)
    {
        var (a, skelA) = MakeFigure(world, d["entering"]!, name + "-A");
        var (b, skelB) = MakeFigure(world, d["receiving"]!, name + "-B");
        string target = d["target"]!.GetValue<string>();
        bool entered = d["partners"] is null || d["partners"]!.GetValue<bool>();
        var limits = ChainBend.LimitsOf(JsonDocument.Parse(d["limits"]!.ToJsonString()).RootElement);
        var root = d["rootAngle"] is { } ra ? ChainBend.RootAngleOf(JsonDocument.Parse(ra.ToJsonString()).RootElement) : default;
        string ia = d["interaction"]!["entering"]!["id"]!.GetValue<string>(), kind = d["interaction"]!["entering"]!["kind"]!.GetValue<string>();
        return new Pair
        {
            A = a, B = b, SkelA = skelA, SkelB = skelB, Frame = new PairChannelFrame(), Entered = entered,
            Mod = a.Secondary ?? throw new InvalidOperationException($"channels: {name} built no motion"),
            PlayA = new PairPlay { Id = ia, Clip = kind + "__a", Kind = kind, Role = "a" },
            PlayB = new PairPlay { Id = ia, Clip = kind + "__b", Kind = kind, Role = "b" },
            Contact = new ClipContact(new[] { new ContactRelation("a", "b", target) }, limits, root),
        };
    }

    private static (Figure, Skeleton3D) MakeFigure(Node3D world, JsonNode d, string name)
    {
        var bones = (JsonArray)d["bones"]!;
        var skel = new Skeleton3D { Name = "Skeleton3D" };
        var bindWorld = new Transform3D[bones.Count];
        var skin = new Skin();
        for (int i = 0; i < bones.Count; i++)
        {
            // Godot refuses ':' in a bone name; the importer writes '_' and BoneNames.Norm reads both.
            string bone = bones[i]!["name"]!.GetValue<string>().Replace(':', '_');
            skel.AddBone(bone);
            int parent = bones[i]!["parent"] is { } pn ? (int)N(pn) : -1;
            if (parent >= 0) skel.SetBoneParent(i, parent);
            var m = ((JsonArray)bones[i]!["matrix"]!).Select(x => (float)N(x)).ToArray();
            var rest = new Transform3D(new Basis(new Vector3(m[0], m[1], m[2]), new Vector3(m[4], m[5], m[6]), new Vector3(m[8], m[9], m[10])),
                                       new Vector3(m[12], m[13], m[14]));
            skel.SetBoneRest(i, rest);
            skel.SetBonePosePosition(i, rest.Origin);
            skel.SetBonePoseRotation(i, rest.Basis.GetRotationQuaternion());
            skel.SetBonePoseScale(i, rest.Basis.Scale);
            bindWorld[i] = parent >= 0 ? bindWorld[parent] * rest : rest;
            skin.AddNamedBind(bone, bindWorld[i].AffineInverse());
        }
        var positions = ((JsonArray)d["positions"]!).Select(x => (float)N(x)).ToArray();
        var arrays = new Godot.Collections.Array();
        arrays.Resize((int)Mesh.ArrayType.Max);
        arrays[(int)Mesh.ArrayType.Vertex] = Enumerable.Range(0, positions.Length / 3).Select(v => new Vector3(positions[v * 3], positions[v * 3 + 1], positions[v * 3 + 2])).ToArray();
        arrays[(int)Mesh.ArrayType.Bones] = ((JsonArray)d["indices"]!).Select(x => (int)N(x)).ToArray();
        arrays[(int)Mesh.ArrayType.Weights] = ((JsonArray)d["weights"]!).Select(x => (float)N(x)).ToArray();
        var mesh = new ArrayMesh();
        mesh.AddSurfaceFromArrays(Mesh.PrimitiveType.Points, arrays);
        var mi = new MeshInstance3D { Name = "Body", Mesh = mesh, Skin = skin };
        skel.AddChild(mi);
        mi.Skeleton = new NodePath("..");
        var root = new Node3D { Name = "Model" };
        root.AddChild(skel);
        var fig = new Figure(name)
        {
            SecondaryManual = true, Procedural = false,
            Motion = d["motion"] is { } motion ? MotionPayload.Parse(JsonDocument.Parse(motion.ToJsonString()).RootElement) : null,
            Collision = d["collision"] is { } col ? CollisionPayload.Parse(JsonDocument.Parse(col.ToJsonString()).RootElement) : null,
        };
        world.AddChild(fig);
        fig.SetYaw(0);
        var body = new Node3D { Name = "Body" };
        body.AddChild(root);
        fig.SetBody(body, true, skel, null);
        return (fig, skel);
    }

    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"channels: {what} FAILED ({detail})");
    }
}
