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
///      most; the generator prints 7.89 mm against 16.12 mm). w, that distance and the bend are printed over the loop.
///   K4 the engine steps it: both figures in the tree, the modifier not manual — one snapshot pass, one step and one
///      <see cref="PairChannelFrame.Completed"/> per frame, and the receiving figure's occupants name the entering one.
///   K5 (information) the cost of a frame of the pair, guided against unguided, and the bytes allocated per frame.
///
/// THE SURFACE (stage 2: <see cref="FigureSurface"/> — mouthOpen.ts, channelOpening.ts, channelReadout.ts and their
/// consumers in figureRuntime.ts / frameLoop.ts), on a loop of 150 frames in which the entering figure comes from
/// 0.05 m behind its place, advances 0.21 m and goes back (so the part is out, in, and out again), the receiving
/// figure's legs breathing as in the vector loop:
///   K6 the opening: the receiving figure gets a 9 × 9 triangle patch of 8 mm in the channel's opening plane, skinned
///      like the channel's ring. Per frame after the surface pass: a frame that recomputed carries, in the BYTES
///      UPLOADED to the clone's vertex buffer and skinned with Godot's own bind poses, every vertex where
///      <see cref="ChannelOpening.Displace"/> puts it (≤ 1e-5 m; the rule itself is vector-checked against the
///      TypeScript at 1e-6 in dotnet test); the hole — the smallest distance of a patch vertex from the chain's axis
///      — is at least the chain's thinnest radius × w there (no vertex inside the chain), and never more than the skip tolerance behind
///      on a frame that was not recomputed; at most one bind or recompute per frame (the budget); the clone is on the
///      mesh exactly while the channel is occupied, and at the end the template is back, unchanged. The readout
///      reports arrive under the scene id with the entering and the receiving figure's names.
///   K7 the mouth: the receiving figure has a built mouth channel (open_height 0.06), a jaw bone and the morph
///      <c>mouth_open</c>. The value is 0 at the start, equals max(mouthOpenFor(r·w), approach · mouthOpenFor(r)) of
///      this frame's occupants on every frame (by hand from the occupant rows), reaches mouthOpenFor(r) at w = 1 and
///      is 0 again at the end; the frame after, the morph carries it and the jaw is rest · turn(+X, value · 30°) —
///      over the pose a clip wrote, which is left alone while the value is 0 (and gets the rest once on the way
///      back). A body with neither jaw nor morph reports no mouth.
///   K8 (information) the cost of the surface pass: µs per frame on the small patch and on a dense one (64 × 64
///      vertices, all of them candidates), the one-off bind, the bytes uploaded.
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
        // The figures and expectations are the shared vectors: in the dev tree <repo>/shared/test-vectors, in a package
        // built by native/package.sh the copy it puts beside the fixtures (both are fixtures/../../shared/test-vectors).
        string vectors = Path.GetFullPath(Path.Combine(fixtures, "../../shared/test-vectors/channel_frame.json"));
        if (!File.Exists(vectors))
            throw new InvalidOperationException($"channels: the check replays shared/test-vectors/channel_frame.json, which is missing at {vectors} — "
                + "run it from the dev tree (native/) or from a package built by native/package.sh, which ships the vector files the checks read");
        var file = JsonNode.Parse(File.ReadAllText(vectors))!;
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
            // ---- K6 / K7 / K8: the surface ----
            string surface = Surface(world, Case("[f1]")["args"]![0]!, Case("[f5]")["args"]![0]!);
            var report = $"channels K1..K4 ok (5 guided cases + the unguided one against the TypeScript vectors, worst point {worstPoint * 1e6:0.0} µm; "
                         + $"tip off the axis guided {worstGuided * 1000:0.00} mm < unguided {worstFree * 1000:0.00} mm, bend ≤ {maxDeg:0.0}°; engine-stepped {steps}×); "
                         + $"pair frame {guidedUs:0.0} µs guided / {freeUs:0.0} µs unguided, {guidedBytes:0} B / {freeBytes:0} B allocated per frame; {surface}";
            GD.Print($"[check-channels] {report}");
            return report;
        }
        finally
        {
            world.QueueFree();
        }
    }

    // ---- the surface (K6 … K8) -----------------------------------------------------------------------------------

    /// <summary>The surface loop: the entering figure's hips from z −0.05 to +0.16 and back, the receiving legs breathing.</summary>
    private static JsonNode[] SurfaceLoop(int n = 150)
    {
        var frames = new JsonNode[n];
        for (int i = 0; i < n; i++)
        {
            double z = -0.05 + 0.105 * (1 - Math.Cos(2 * Math.PI * i / n)), a = 6 * Math.Sin(2 * Math.PI * i / 45) * Math.PI / 180;
            // (parsed back: the readers take every number as a double)
            frames[i] = JsonNode.Parse(new JsonObject
            {
                ["dt"] = 1.0 / 60,
                ["entering"] = new JsonObject { ["move"] = new JsonArray(new JsonArray(0, 0, 1, z)) },
                ["receiving"] = new JsonObject { ["pose"] = new JsonArray(new JsonArray(1, Math.Sin(a / 2), 0, 0, Math.Cos(a / 2)),
                                                                           new JsonArray(2, Math.Sin(a / 4), 0, 0, Math.Cos(a / 4))) },
            }.ToJsonString())!;
        }
        return frames;
    }

    /// <summary>A square triangle patch of <paramref name="n"/> × <paramref name="n"/> vertices, <paramref name="step"/>
    /// apart, in the plane z = <paramref name="c"/>.Z about c, facing −z, every vertex skinned by <paramref name="bones"/> /
    /// <paramref name="weights"/> (four influences).</summary>
    private static JsonObject Patch(V3 c, int n, double step, int[] bones, double[] weights, bool morph)
    {
        JsonArray pos = new(), nrm = new(), idx = new(), w = new(), tri = new();
        double half = (n - 1) / 2.0;
        for (int j = 0; j < n; j++)
        for (int i = 0; i < n; i++)
        {
            pos.Add(c.X + (i - half) * step); pos.Add(c.Y + (j - half) * step); pos.Add(c.Z);
            nrm.Add(0); nrm.Add(0); nrm.Add(-1);
            foreach (int b in bones) idx.Add(b);
            foreach (double x in weights) w.Add(x);
        }
        for (int j = 0; j < n - 1; j++)
        for (int i = 0; i < n - 1; i++)
        {
            int a = j * n + i, b = a + 1, cc = a + n, d = cc + 1;
            foreach (int v in new[] { a, cc, b, b, cc, d }) tri.Add(v);
        }
        return new JsonObject { ["positions"] = pos, ["normals"] = nrm, ["indices"] = idx, ["weights"] = w, ["triangles"] = tri, ["morph"] = morph };
    }

    /// <summary>The receiving figure without a head: no mouth beside the declared channel (the vector fixture's head
    /// stands where the chain passes, so its mouth would open on the same patch), and no head capsule.</summary>
    private static void Bare(JsonNode d)
    {
        var bones = (JsonArray)d["receiving"]!["bones"]!;
        for (int i = 3; i < bones.Count; i++) bones[i]!["name"] = "Aux" + i;
        var capsules = (JsonArray)d["receiving"]!["collision"]!["capsules"]!;
        for (int i = capsules.Count - 1; i >= 0; i--) if (capsules[i]!["id"]!.GetValue<string>() == "head") capsules.RemoveAt(i);
    }

    private static double SegmentDistance(V3 p, V3 a, V3 b) => PartnerContact.SegmentDistance(p, a, b);

    /// <summary>The skinned world position of every vertex of an inspected surface.</summary>
    private static V3[] Skinned(float[] pos, OpeningMesh m)
    {
        var world = new V3[m.VertexCount];
        for (int v = 0; v < world.Length; v++)
        {
            double x = 0, y = 0, z = 0;
            for (int j = 0; j < m.Slots; j++)
            {
                double w = m.SkinWeight[m.Slots * v + j];
                if (!(w > 0)) continue;
                var q = m.BindToWorld[m.SkinIndex[m.Slots * v + j]].Apply(pos[3 * v], pos[3 * v + 1], pos[3 * v + 2]);
                x += w * q.X; y += w * q.Y; z += w * q.Z;
            }
            world[v] = new V3(x, y, z);
        }
        return world;
    }

    private static string Surface(Node3D world, JsonNode f1, JsonNode f5)
    {
        var loop = SurfaceLoop();
        const string Scene = "scene-1";

        // ---- K6: the opening ----
        var d = JsonNode.Parse(f1.ToJsonString())!;
        d["receiving"]!["patch"] = Patch(new V3(0.014, 1.008, 0.2), 9, 0.008, new[] { 1, 2, 0, 0 }, new[] { 0.5, 0.3, 0.2, 0 }, false);
        Bare(d);
        var pair = Make(world, JsonNode.Parse(d.ToJsonString())!, "open");
        pair.PlayA.SceneId = Scene; pair.PlayB.SceneId = Scene;
        var reports = new List<(double At, string Scene, List<ReadoutReportRow> Rows)>();
        double clock = 0;
        pair.Frame.Clock = () => clock;
        pair.Frame.ReadoutSink = (scene, rows) => reports.Add((clock, scene, new List<ReadoutReportRow>(rows)));
        int occupied = 0, applied = 0, shownFrames = 0, binds = 0;
        double worstVertex = 0, widest = 0, tightest = double.PositiveInfinity;
        float[]? last = null;
        bool wasBound = false;
        for (int k = 0; k < loop.Length; k++)
        {
            clock = k * 1000.0 / 60;
            Step(pair, loop[k], manual: true);
            pair.Frame.RunSurface();
            var surface = pair.B.Surface ?? throw new InvalidOperationException("channels: K6 the receiving figure has no surface");
            if (k == 0) Expect("K6 a body without jaw and morph has no mouth", surface.MouthValue is null, $"{surface.MouthValue}");
            var segments = new List<OpeningSegment>();
            double w = 0;
            foreach (var (from, occ) in pair.Frame.OccupantsOf("open-B"))
            {
                Expect($"K6 frame {k}: the occupant is the entering figure in the declared channel", from == "open-A" && occ.Channel == "pkg:chan", $"{from} in {occ.Channel}");
                w = occ.W;
                if (occ.W > 0) foreach (var s in occ.Segments) segments.Add(new OpeningSegment(s.A, s.B, s.R * occ.W));
            }
            surface.Openings.TryGetValue("pkg:chan", out var state);
            Expect($"K6 frame {k}: the channel has an opening state exactly while a chain is engaged in it", (state is not null) == (segments.Count > 0), $"w {w}");
            var seen = surface.Inspect();
            if (state is null)
            {
                if (seen is { } rest)
                {
                    Expect($"K6 frame {k}: the template is back on the mesh", !rest.Shown, "the clone is still shown");
                    for (int i = 0; i < rest.Positions.Length; i++)
                        Expect($"K6 frame {k}: the surface is at rest", rest.Positions[i] == rest.Mesh.RestPos[i], $"vertex {i / 3} at {rest.Positions[i]} against {rest.Mesh.RestPos[i]}");
                }
                last = null;
                continue;
            }
            occupied++;
            double radius = 0;
            foreach (var s in segments) radius = Math.Max(radius, s.R);
            Expect($"K6 frame {k}: the state's radius is the thickest link × w", Math.Abs(state.Radius - radius) < 1e-12, $"{state.Radius} against {radius}");
            if (seen is not { } now) { Expect($"K6 frame {k}: only the bind frame has no surface yet", !wasBound, "no surface"); continue; }
            // one bind or one recompute per frame: the frame that binds does not apply
            if (!wasBound) { binds++; wasBound = true; Expect($"K6 frame {k}: the frame that binds does not recompute (budget 1)", !state.Applied, "both"); }
            var ch = pair.B.PairEntry!.Channels.Binding!.Channels.First(c => c.Id == "pkg:chan");
            var grown = ch with { R = state.ChannelR };
            var at = Skinned(now.Positions, now.Mesh);
            if (state.Applied)
            {
                applied++;
                var bind = Skinned(now.Mesh.RestPos, now.Mesh);
                for (int v = 0; v < at.Length; v++)
                {
                    ChannelOpening.Displace(bind[v], grown, segments, default, out var push);
                    var want = bind[v] + push;
                    double off = Math.Sqrt((at[v].X - want.X) * (at[v].X - want.X) + (at[v].Y - want.Y) * (at[v].Y - want.Y) + (at[v].Z - want.Z) * (at[v].Z - want.Z));
                    worstVertex = Math.Max(worstVertex, off);
                    Expect($"K6 frame {k}: vertex {v} of the uploaded surface is where the rule puts it", off <= 1e-5, $"off by {off * 1e6:0.0} µm");
                }
                last = now.Positions;
            }
            else if (last is not null)
                for (int i = 0; i < last.Length; i++)
                    Expect($"K6 frame {k}: a frame that is not recomputed keeps the surface", now.Positions[i] == last[i], $"vertex {i / 3} changed");
            if (now.Shown) shownFrames++;
            if (last is null) continue;
            Expect($"K6 frame {k}: the clone is on the mesh while the channel is open", now.Shown, "the template is shown");
            double hole = double.PositiveInfinity;
            foreach (var p in at) foreach (var s in segments) hole = Math.Min(hole, SegmentDistance(p, s.A, s.B));
            // Every vertex ends r + margin from the link NEAREST BY ITS SURFACE (the rule, checked above vertex by vertex).
            // Against the chain as a whole — its links' radii step down toward the tip and it is bent, so a vertex
            // pushed off one link may come nearer to the next — the bound that holds is: no vertex inside the
            // chain's thinnest radius × w.
            double thinnest = double.PositiveInfinity;
            foreach (var s in segments) thinnest = Math.Min(thinnest, s.R);
            double wantHole = thinnest;
            if (state.Applied) Expect($"K6 frame {k}: no vertex lies inside the chain's thinnest radius × w", hole >= wantHole - 1e-5, $"{hole * 1000:0.000} mm against {wantHole * 1000:0.000} mm");
            // not recomputed = nothing moved more than OPENING_SKIP_M (a segment end, its radius, a bone): the hole lags by at most their sum
            Expect($"K6 frame {k}: the hole follows the chain within the skip tolerance", hole >= wantHole - 3 * ChannelOpening.SkipM - 1e-5, $"{hole * 1000:0.000} mm against {wantHole * 1000:0.000} mm");
            if (w == 1) { tightest = Math.Min(tightest, hole); widest = Math.Max(widest, hole); }
            if (k % 10 == 0) GD.Print($"[check-channels] surface frame {k,3}: w {w:0.000}  chain radius × w {thinnest * 1000,5:0.00}…{radius * 1000,5:0.00} mm  hole {hole * 1000,5:0.00} mm  {(state.Applied ? "recomputed" : "kept")}");
        }
        Expect("K6 the chain was engaged for part of the loop", occupied > 30 && occupied < loop.Length - 30, $"{occupied} of {loop.Length} frames");
        Expect("K6 the opening was recomputed while the chain moved, and skipped while it did not", applied > 10 && applied < occupied, $"{applied} recomputes in {occupied} occupied frames");
        Expect("K6 one bind", binds == 1, $"{binds}");
        Expect("K6 at w = 1 the hole holds the chain's thinnest radius", tightest >= 0.013 - 3 * ChannelOpening.SkipM, $"{tightest * 1000:0.00} mm");
        var end = pair.B.Surface!.Inspect()!.Value;
        Expect("K6 at the end the template is back", !end.Shown && pair.B.Surface.Openings.Count == 0, "still open");
        clock += 2000;
        Step(pair, loop[^1], manual: true);
        pair.Frame.RunSurface();
        Expect("K6 readout reports arrived", reports.Count >= 2, $"{reports.Count}");
        foreach (var (reportAt, scene, rows) in reports)
        {
            Expect("K6 a report names its scene", scene == Scene, scene);
            foreach (var r in rows)
                Expect("K6 a report row names receiver, channel and entering figure and carries the channel", r.Receiver == "open-B" && r.Channel == "pkg:chan" && r.Entering == "open-A"
                       && Math.Abs(r.DepthM - 0.1) < 1e-3 && Math.Abs(r.RestRadiusM - 0.02) < 1e-9 && r.InsertionOfDepth > 0 && r.InsertionOfDepth < 2 && r.PartRadiusM > 0 && r.PartRadiusM <= 0.015 + 1e-9,
                       PairReadouts.Body(scene, rows));
        }
        double firstReport = reports[0].At;
        Expect("K6 the first report comes one interval after the chain engaged", firstReport >= 1000 && firstReport < 2500, $"{firstReport:0} ms");
        int uploads = pair.B.Surface.Uploads, uploadBytes = pair.B.Surface.LastUploadBytes;
        Free(pair);

        // ---- K7: the mouth ----
        var m = JsonNode.Parse(f5.ToJsonString())!;
        var rb = (JsonArray)m["receiving"]!["bones"]!;
        int jaw = rb.Count;
        rb.Add(new JsonObject { ["name"] = "mixamorig:Jaw", ["parent"] = 3, ["matrix"] = new JsonArray(1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, -0.02, -0.05, 1) });
        const double OpenHeight = 0.06;
        m["receiving"]!["collision"]!["channels"] = new JsonArray(new JsonObject
        {
            ["id"] = "mouth", ["kind"] = "channel", ["a"] = "mixamorig:Head", ["b"] = "mixamorig:Head", ["a_pos"] = new JsonArray(0.004, 1.0, 0.22),
            ["b_pos"] = new JsonArray(0.004, 1.0, 0.32), ["r"] = 0.02, ["cone_deg"] = 35, ["funnel"] = 0.03, ["accepts"] = new JsonArray("attached_part"),
            ["min_length"] = 0, ["compress_min"] = 0.6, ["suppress"] = new JsonArray(), ["open_height"] = OpenHeight,
        });
        m["receiving"]!["patch"] = Patch(new V3(0.004, 1.0, 0.22), 5, 0.01, new[] { 3, 0, 0, 0 }, new[] { 1.0, 0, 0, 0 }, true);
        m["target"] = "mouth";
        var mouth = Make(world, JsonNode.Parse(m.ToJsonString())!, "mouth");
        var skin = mouth.SkelB.GetChild<MeshInstance3D>(1);
        var anim = new Quaternion(new Vector3(0, 0, 1), 0.2f);
        double prev = 0, before = 0, peak = 0, full = 0;
        bool sawFull = false, sawApproach = false;
        for (int k = 0; k < loop.Length + 3; k++)
        {
            // what a clip's jaw track writes this frame, before the figure's update
            mouth.SkelB.SetBonePoseRotation(jaw, anim);
            Step(mouth, loop[Math.Min(k, loop.Length - 1)], manual: true);
            // phase A of this frame posed the mouth of the LAST surface pass
            var q = mouth.SkelB.GetBonePoseRotation(jaw);
            var wantQ = prev > 0 ? new Quaternion(new Vector3(1, 0, 0), (float)(prev * MouthOpen.JawOpenDeg * Math.PI / 180))
                : before > 0 ? Quaternion.Identity : anim;
            Expect($"K7 frame {k}: the jaw is {(prev > 0 ? "rest · turn(+X, value · 30°)" : before > 0 ? "back at its rest" : "the clip's")}",
                   Math.Abs(q.X - wantQ.X) < 1e-6 && Math.Abs(q.Y - wantQ.Y) < 1e-6 && Math.Abs(q.Z - wantQ.Z) < 1e-6 && Math.Abs(q.W - wantQ.W) < 1e-6, $"{q} against {wantQ} (value {prev:0.0000})");
            Expect($"K7 frame {k}: the morph carries the value", Math.Abs(skin.GetBlendShapeValue(0) - (float)prev) < 1e-7, $"{skin.GetBlendShapeValue(0)} against {prev}");
            mouth.Frame.RunSurface();
            double value = mouth.B.Surface!.MouthValue ?? throw new InvalidOperationException("channels: K7 the body has a jaw and a morph but no mouth");
            // by hand from this frame's occupant rows (figureRuntime.ts driveMouth)
            double want = 0;
            foreach (var (_, occ) in mouth.Frame.OccupantsOf("mouth-B"))
            {
                if (occ.Channel != "mouth") continue;
                double r = 0;
                foreach (var s in occ.Segments) r = Math.Max(r, s.R);
                double engaged = r * occ.W > 0 ? Math.Min(1, (2 * r * occ.W + 0.004) / OpenHeight) : 0;
                double approaching = occ.Approach * Math.Min(1, (2 * r + 0.004) / OpenHeight);
                want = Math.Max(want, Math.Max(engaged, approaching));
                if (occ.W == 1) { sawFull = true; full = Math.Min(1, (2 * r + 0.004) / OpenHeight); Expect($"K7 frame {k}: fully engaged, the mouth is open for the whole part", Math.Abs(value - full) < 1e-12, $"{value} against {full}"); }
                if (occ.W == 0 && occ.Approach > 0) sawApproach = true;
            }
            Expect($"K7 frame {k}: the value is the larger of the engaged and the approaching one", Math.Abs(value - want) < 1e-12, $"{value} against {want}");
            if (k == 0) Expect("K7 the mouth starts closed", value == 0, $"{value}");
            if (k % 10 == 0) GD.Print($"[check-channels] mouth frame {k,3}: value {value:0.000}  jaw {2 * Math.Acos(Math.Min(1, Math.Abs(q.W))) * 180 / Math.PI,5:0.00}°");
            peak = Math.Max(peak, value);
            before = prev;
            prev = value;
        }
        Expect("K7 the part approached before it engaged, and engaged fully", sawApproach && sawFull, $"approach {sawApproach}, w = 1 {sawFull}");
        Expect("K7 the mouth opened as far as the part needs", Math.Abs(peak - full) < 1e-12 && full > 0.3 && full < 1, $"peak {peak:0.000}, the part needs {full:0.000}");
        Expect("K7 the mouth is closed again and the jaw is the clip's", prev == 0 && before == 0, $"{prev}");
        Free(mouth);

        // ---- K8: cost ----
        string Cost(int n, double step)
        {
            var c = JsonNode.Parse(f1.ToJsonString())!;
            Bare(c);
            c["receiving"]!["patch"] = Patch(new V3(0.014, 1.008, 0.2), n, step, new[] { 1, 2, 0, 0 }, new[] { 0.5, 0.3, 0.2, 0 }, false);
            var p = Make(world, JsonNode.Parse(c.ToJsonString())!, "cost-s" + n);
            p.PlayA.SceneId = Scene; p.PlayB.SceneId = Scene;
            p.Frame.ReadoutSink = (_, _) => { };
            double total = 0, worst = 0, bindMs = 0;
            int frames = 0;
            long bytes = 0;
            var watch = new Stopwatch();
            for (int run = 0; run < 2; run++)
                for (int k = 0; k < loop.Length; k++)
                {
                    Step(p, loop[k], manual: true);
                    bool bound = p.B.Surface is { } s0 && s0.Inspect() is not null;
                    long b0 = GC.GetAllocatedBytesForCurrentThread();
                    watch.Restart();
                    p.Frame.RunSurface();
                    watch.Stop();
                    double us = watch.Elapsed.TotalMilliseconds * 1000;
                    if (!bound && p.B.Surface?.Inspect() is not null) { bindMs = us / 1000; continue; }
                    if (run == 0) continue;
                    bytes += GC.GetAllocatedBytesForCurrentThread() - b0;
                    total += us; worst = Math.Max(worst, us); frames++;
                }
            string text = $"{n * n} vertices: {total / frames:0.0} µs/frame (worst {worst:0} µs), bind {bindMs:0.00} ms once, {bytes / frames} B/frame, upload {p.B.Surface!.LastUploadBytes} B";
            Free(p);
            return text;
        }
        string small = Cost(9, 0.008), dense = Cost(64, 0.002);
        return $"surface K6..K7 ok (opening: {applied} recomputes in {occupied} occupied frames of {loop.Length}, worst vertex {worstVertex * 1e6:0.00} µm off the rule, "
               + $"at w = 1 the hole is {tightest * 1000:0.00}…{widest * 1000:0.00} mm about a chain of 13…15 mm, {uploads} uploads of {uploadBytes} B, "
               + $"{reports.Count} readout reports; mouth 0 → {peak:0.000} → 0, jaw and morph follow one frame later); surface pass {small}; {dense}";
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

    internal static (Figure, Skeleton3D) MakeFigure(Node3D world, JsonNode d, string name)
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
        if (d["patch"] is { } patch)
        {
            // A skinned triangle surface (the channel opening displaces it), optionally with the morph of the open mouth.
            float[] F(string k) => ((JsonArray)patch[k]!).Select(x => (float)N(x)).ToArray();
            var pp = F("positions");
            var pn = F("normals");
            var pa = new Godot.Collections.Array();
            pa.Resize((int)Mesh.ArrayType.Max);
            pa[(int)Mesh.ArrayType.Vertex] = Enumerable.Range(0, pp.Length / 3).Select(v => new Vector3(pp[v * 3], pp[v * 3 + 1], pp[v * 3 + 2])).ToArray();
            pa[(int)Mesh.ArrayType.Normal] = Enumerable.Range(0, pn.Length / 3).Select(v => new Vector3(pn[v * 3], pn[v * 3 + 1], pn[v * 3 + 2])).ToArray();
            pa[(int)Mesh.ArrayType.Index] = ((JsonArray)patch["triangles"]!).Select(x => (int)N(x)).ToArray();
            pa[(int)Mesh.ArrayType.Bones] = ((JsonArray)patch["indices"]!).Select(x => (int)N(x)).ToArray();
            pa[(int)Mesh.ArrayType.Weights] = F("weights");
            var pm = new ArrayMesh();
            var shapes = new Godot.Collections.Array<Godot.Collections.Array>();
            if (patch["morph"]!.GetValue<bool>())
            {
                pm.AddBlendShape(MouthOpen.Target);
                pm.BlendShapeMode = Mesh.BlendShapeMode.Relative;
                var shape = new Godot.Collections.Array();
                shape.Resize((int)Mesh.ArrayType.Max);
                shape[(int)Mesh.ArrayType.Vertex] = Enumerable.Range(0, pp.Length / 3).Select(_ => new Vector3(0, -0.005f, 0)).ToArray();
                shape[(int)Mesh.ArrayType.Normal] = new Vector3[pp.Length / 3];
                shapes.Add(shape);
            }
            pm.AddSurfaceFromArrays(Mesh.PrimitiveType.Triangles, pa, shapes);
            var pi = new MeshInstance3D { Name = "Skin", Mesh = pm, Skin = skin };
            skel.AddChild(pi);
            pi.Skeleton = new NodePath("..");
        }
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
