using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using AnimaNative.Figures;
using AnimaNative.Overview;
using AnimaNative.Ui;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// Plan E6 Task 4: a journey plays its travel order (fixtures/travel + the order wire fixtures/orders/travel_route.json:
/// route (0, 0) → (100, 0) in 100 s from motion 100, i.e. 1 m/s along +x). Derived in native/fixtures/README.md,
/// "Travel additions":
/// <list type="bullet">
/// <item>T1/T1b/T2 — the order is read at motion 150, 50 s after it was issued (a late start): the first frame shows the
/// figure on its row pos (−10, −80), 24 frames (0.4 s, PairBlend.BlendS) later it stands on Q = (50.4, 0) though no slot
/// is mounted (the target loc-goal is nowhere, the order is not parked); 60 frames of 1/60 s after the read on (51, 0).
/// The window figure blends the same way onto (50.4, 10).</item>
/// <item>T6c — a window [[45,10,45],[80,10,80]] covers to 100 + 80 = 180; the same id and revision read again at motion 151
/// with the window moved by 1 s covers to 181, and the drawn step across that poll stays ≤ 0.02 m.</item>
/// <item>T6b — a row without the order at order_seq 1 (below the window's seq 2) changes nothing; at order_seq 5 the
/// travel ends and the figure blends in 0.3 s onto its row pos (−30, −80).</item>
/// <item>T6 — revision 2 <c>ended</c> with row pos (52, 0): one arrival, a 0.3 s blend onto (52, 0); the same ended
/// revision again counts nothing.</item>
/// <item>T8 — game_rate 0: the drawn point stands over 2 s (deviation 0); the thaw poll at the motion the server stood
/// on walks on from the same point (the next 1/60 s frame moves 1/60 m).</item>
/// <item>T9 (plan E7 Task 5) — a stranger's window [[0,0,0],[30,0,30]] read at motion 100, then no worldmap poll: at motion
/// 120 (coverage 130 − 120 = 10 s = LeadS) the client asks /play/orders with windows=1 once and merges the fixture's window
/// [[15,0,15],[50,0,50]] (the server's cut at 120); at motion 131 the figure stands on (31, 0) ± 0.05, not held at (30, 0)
/// — the same run without the refresh holds there.</item>
/// <item>T7 (line) — the avatar's own route (0,−80) → (12,−80) → (12,−64), 1 m/s: the line is the densified route (eight
/// points at 4 m, first .3 above the foot, UV √17 per leg); 4.9 s on the same build, at 5 s one rebuild with seven points
/// from (5, −80) at 5/4 + .3 = 1.55; a height revision rebuilds (3.55); past the end no line; the ended order clears
/// the key.</item>
/// </list>
/// </summary>
public static class TravelCheck
{
    private const double Dt = 1.0 / 60;

    private static JsonNode Order(string fixtures, string actor, string id, long seq, int revision = 1, string status = "approaching",
                                  string? waypoints = null, string? window = null, double started = 100)
    {
        var o = JsonNode.Parse(File.ReadAllText(Path.Combine(fixtures, "orders", "travel_route.json")))!;
        o["order_id"] = id; o["seq"] = seq; o["revision"] = revision; o["status"] = status;
        o["actors"]![0]!["name"] = actor;
        var travel = new JsonObject { ["started_at_s"] = started };
        if (window is not null) travel["window"] = JsonNode.Parse(window);
        else { travel["waypoints"] = JsonNode.Parse(waypoints ?? "[[0,0,0],[100,0,100]]"); travel["cross_motion_s"] = 198; }
        o["travel"] = travel;
        return o;
    }

    private static JsonObject Row(JsonNode map, string name) => map["characters"]!.AsArray().First(c => c!["name"]!.GetValue<string>() == name)!.AsObject();

    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        var source = new FixtureSource(Path.Combine(fixtures, "travel"), fixtures);
        using var hf = await source.GetHeightfieldAsync();
        var height = new WorldHeight(HeightfieldOverview.Parse(hf.RootElement));
        var world = new Node3D { Name = "TravelWorld" };
        host.AddChild(world);
        var mgr = new FigureManager(source, height, _ => { }, strict: true)
        { AutoTick = false, GroundYAt = (_, _) => 0, Slots = () => new Dictionary<string, LocationSlot>(), FootprintIdAt = (_, _) => "" };
        world.AddChild(mgr);
        try
        {
            using var first = await source.GetWorldMapAsync();
            var map = JsonNode.Parse(first.RootElement.GetRawText())!;
            map.AsObject().Remove("_nativeReceipt");
            async Task Poll(double motion, long orderSeq, Action<JsonNode> edit)
            {
                map["motion_now"] = motion; map["order_seq"] = orderSeq;
                edit(map);
                using var doc = JsonDocument.Parse(map.ToJsonString());
                await mgr.Apply(doc.RootElement);
            }
            void Frames(int n) { for (int i = 0; i < n; i++) mgr.Tick(Dt); }

            // T1 / T1b / T2
            await Poll(150, 2, m =>
            {
                Row(m, "Timeless Traveller")["order"] = Order(fixtures, "Timeless Traveller", "trip-check", 1);
                Row(m, "Frozen Traveller")["order"] = Order(fixtures, "Frozen Traveller", "trip-window", 2, window: "[[45,10,45],[80,10,80]]");
            });
            var t = mgr.Figures["Timeless Traveller"];
            var w = mgr.Figures["Frozen Traveller"];
            mgr.Tick(0);
            Expect("T1b plays without the target mounted", mgr.HasLiveTravel("Timeless Traveller") && t.Travelling && mgr.HasLiveTravel("Frozen Traveller"));
            // Both orders are read 50 s late (issued at 100): each blends from its shown row pos onto Q over 0.4 s.
            Near("T1 late start X on the row pos", t.Position.X, -10, .01); Near("T1 late start Z on the row pos", t.Position.Z, -80, .01);
            Frames(24);
            Near("T1 X on Q", t.Position.X, 50.4, .01); Near("T1 Z on Q", t.Position.Z, 0, .01);
            Near("T6c window X on Q", w.Position.X, 50.4, .01); Near("T6c window Z on Q", w.Position.Z, 10, .01);
            Frames(36);
            Near("T2 row pos ignored, X walks on", t.Position.X, 51, .01); Near("T2 Z stays", t.Position.Z, 0, .01);
            var wp = mgr.OrderPlayerOf("Frozen Traveller")!;
            Near("T6c first window covers to 180", wp.Track!.CoveredUntilS, 180, 1e-9);

            // T6c: the same id and revision with the window moved by the 1 s between the reads.
            var before = w.Position;
            await Poll(151, 2, m => Row(m, "Frozen Traveller")["order"] = Order(fixtures, "Frozen Traveller", "trip-window", 2, window: "[[46,10,46],[81,10,81]]"));
            mgr.Tick(Dt);
            Near("T6c merge grows the coverage", wp.Track!.CoveredUntilS, 181, 1e-9);
            Expect("T6c step across the poll <= .02", w.Position.DistanceTo(before) <= .02f);

            // T6b: a row without the order ends it only when order_seq covers the order's seq.
            await Poll(151 + Dt, 1, m => Row(m, "Frozen Traveller").Remove("order"));
            mgr.Tick(Dt);
            Expect("T6b an older row changes nothing", mgr.HasLiveTravel("Frozen Traveller"));
            await Poll(151 + 2 * Dt, 5, _ => { });
            Frames(30);
            Expect("T6b the row without order ends the travel", !mgr.HasLiveTravel("Frozen Traveller"));
            Near("T6b blend onto the row pos X", w.Position.X, -30, .01); Near("T6b blend onto the row pos Z", w.Position.Z, -80, .01);

            // T8: the world freeze stands the drawn point; the thaw walks on from it.
            double motion = 151 + 32 * Dt;
            await Poll(motion, 5, m => m["game_rate"] = 0);
            mgr.Tick(Dt);
            var frozenAt = t.Position;
            Frames(120);
            Near("T8 frozen stands", t.Position.DistanceTo(frozenAt), 0, 1e-6);
            await Poll(motion, 5, m => m["game_rate"] = 1);
            mgr.Tick(Dt);
            Near("T8 thaw walks on from the same point", t.Position.X - frozenAt.X, Dt, .002);

            // T6: the ended revision, one arrival, a blend onto the row's place.
            await Poll(motion + Dt, 5, m =>
            {
                var r = Row(m, "Timeless Traveller");
                r["order"] = Order(fixtures, "Timeless Traveller", "trip-check", 3, revision: 2, status: "ended");
                r["pos"] = new JsonObject { ["x"] = 52, ["z"] = 0 };
            });
            Frames(30);
            Expect("T6 ended ends the travel", !mgr.HasLiveTravel("Timeless Traveller"));
            Expect("T6 arrival counted", mgr.Stats.Arrive == 1);
            Near("T6 blend onto the row X", t.Position.X, 52, .01); Near("T6 blend onto the row Z", t.Position.Z, 0, .01);
            await Poll(motion + 32 * Dt, 5, _ => { });
            Frames(10);
            Expect("T6 arrival counted once", mgr.Stats.Arrive == 1);
            var perf = new PerfProbe().Frame(true, .3, world)!;
            Expect("perf probe receives the manager counters", perf["sync"]!["arrive"]!.GetValue<int>() == 1 && perf["sync"]!["travBack"] is null);

            await CheckLine(host, fixtures);
            string passing = await CheckPassing(host, fixtures);
            string fast = await CheckFastSegment(host, fixtures);
            string party = await CheckParty(host, fixtures);
            string refresh = await CheckWindowRefresh(host, fixtures);
            string freeLeader = await CheckFreeLeader(host, fixtures);
            return passing + " " + fast + " " + party + " " + refresh + " " + freeLeader + " travel T1 late (-10,-80)~>Q=(50.4,0)->(51,0) T6c covered 180->181 T6b seq 1 kept, 5 ended T8 freeze 0 thaw 1/60 T6 arrive=1 "
                 + "line=8->7 builds=1->2->3 dash=.9/.6 vectors=64";
        }
        finally { world.QueueFree(); }
    }

    /// <summary>
    /// T9 (plan E7 Task 5, decision 4; derived in native/fixtures/README.md, "Travel additions"): "Frozen Traveller" walks
    /// the route (0, 0) → (100, 0) at 1 m/s from motion 100 under a stranger's window. Read at motion 100 its window is
    /// [[0,0,0],[30,0,30]] (τ = 0: lo = max(0, −5) = 0, hi = 30; eta 130, 30 s ahead — not cut at the route end), and no
    /// worldmap poll follows. Every frame the window refresh is asked as <c>MainSync</c> asks it: at route time 20
    /// (coverage 130 − 120 = 10 s ≤ <see cref="AnimaNative.Orders.TravelWindowRefresh.LeadS"/>) exactly one <c>windows=1</c> pull goes out with
    /// since = 1 (the seq seen); the fixture's <c>travel/orders.json</c> answers what the server cuts at motion 120,
    /// [[15,0,15],[50,0,50]] (eta 150, <c>motion_now</c> 120), and no second request follows (coverage 150 − 120 = 30 s).
    /// At route time 31 the figure stands on (31, 0) ± 0.05 — the same run without the refresh holds at the window's end
    /// (30, 0) ± 0.05.
    /// </summary>
    private static async Task<string> CheckWindowRefresh(Node3D host, string fixtures)
    {
        const string N = "Frozen Traveller";
        async Task<(Vector3 At, double AskedAt, List<bool> Windows, List<long> Since, double Covered)> Run(bool refreshing)
        {
            var source = new FixtureSource(Path.Combine(fixtures, "travel"), fixtures);
            using var hf = await source.GetHeightfieldAsync();
            var height = new WorldHeight(HeightfieldOverview.Parse(hf.RootElement));
            var mgr = new FigureManager(source, height, _ => { }, strict: true)
            { AutoTick = false, GroundYAt = (_, _) => 0, Slots = () => new Dictionary<string, LocationSlot>(), FootprintIdAt = (_, _) => "" };
            host.AddChild(mgr);
            try
            {
                using var first = await source.GetWorldMapAsync();
                var map = JsonNode.Parse(first.RootElement.GetRawText())!;
                map.AsObject().Remove("_nativeReceipt");
                map["motion_now"] = 100; map["order_seq"] = 1;
                var chars = map["characters"]!.AsArray();
                for (int i = chars.Count - 1; i >= 0; i--)
                    if (chars[i]!["name"]!.GetValue<string>() != N) chars.RemoveAt(i);
                var row = Row(map, N);
                row["travel"] = null;
                row["pos"] = new JsonObject { ["x"] = 0, ["z"] = 0 };
                var order = Order(fixtures, N, "trip-refresh", 1, window: "[[0,0,0],[30,0,30]]");
                order["eta_motion_s"] = 130; order["flip_motion_s"] = 130; order["deadline_motion_s"] = 130;
                row["order"] = order;
                using (var doc = JsonDocument.Parse(map.ToJsonString())) await mgr.Apply(doc.RootElement);
                mgr.Tick(0);
                var refresh = new AnimaNative.Orders.TravelWindowRefresh();
                double askedAt = double.NaN;
                while (mgr.MotionNow < 131 - 1e-9)
                {
                    mgr.Tick(Dt);
                    if (refreshing && refresh.Due(mgr.MotionNow, mgr.Clock, mgr.WindowCoverage(), mgr.WorldFrozen))
                    {
                        if (double.IsNaN(askedAt)) askedAt = mgr.MotionNow;
                        refresh.Requested(mgr.Clock);
                        await mgr.PullOrdersAsync(windows: true);
                    }
                }
                mgr.Tick(0);
                return (mgr.Figures[N].Position, askedAt, source.OrdersWindows, source.OrdersSince,
                        mgr.OrderPlayerOf(N)!.Track!.CoveredUntilS);
            }
            finally { mgr.QueueFree(); }
        }
        var asked = await Run(refreshing: true);
        Expect($"T9 one windows=1 request (got {string.Join(",", asked.Windows)})", asked.Windows.SequenceEqual(new[] { true }));
        Expect($"T9 asked since the seq seen, 1 (got {string.Join(",", asked.Since)})", asked.Since.SequenceEqual(new long[] { 1 }));
        Near("T9 asked at route time 20", asked.AskedAt - 100, 20, 2 * Dt);
        Near("T9 the merged window covers to 150", asked.Covered, 150, 1e-9);
        Near("T9 walks on past the first window X", asked.At.X, 31, .05); Near("T9 Z", asked.At.Z, 0, .05);
        var held = await Run(refreshing: false);
        Expect("T9 control: no request without the refresh", held.Windows.Count == 0);
        Near("T9 control: without the refresh it holds at the window's end X", held.At.X, 30, .05);
        return $"refresh asked@{asked.AskedAt - 100:0.00} x={asked.At.X:0.00} (held {held.At.X:0.00})";
    }

    /// <summary>
    /// Task 43 / plan E6 Task 4: the avatar's own route (0,−80) → (12,−80) → (12,−64) at 1 m/s densifies to eight points at
    /// 4 m spacing. Bed = x/4 puts the first point .3 m above the foot and gives the first UV distance √(4² + 1²) = √17.
    /// The line comes from the travel order's track; the checks inspect the manager's own mesh and material.
    /// </summary>
    private static async Task CheckLine(Node3D host, string fixtures)
    {
        var source = new FixtureSource(Path.Combine(fixtures, "travel"), fixtures);
        using var hf = await source.GetHeightfieldAsync();
        var height = new WorldHeight(HeightfieldOverview.Parse(hf.RootElement));
        double raise = 0;
        var mgr = new FigureManager(source, height, _ => { }, strict: true)
        { AutoTick = false, GroundYAt = (x, _) => x / 4 + raise, Slots = () => new Dictionary<string, LocationSlot>(), FootprintIdAt = (_, _) => "" };
        host.AddChild(mgr);
        try
        {
            using var map = await source.GetWorldMapAsync();
            var changed = JsonNode.Parse(map.RootElement.GetRawText())!;
            changed.AsObject().Remove("_nativeReceipt");
            changed["avatar"] = "Timeless Traveller";
            changed["motion_now"] = 100; changed["order_seq"] = 1;
            var row = Row(changed, "Timeless Traveller");
            row["order"] = Order(fixtures, "Timeless Traveller", "trip-line", 1, waypoints: "[[0,-80,0],[12,-80,12],[12,-64,28]]");
            using (var doc = JsonDocument.Parse(changed.ToJsonString())) await mgr.Apply(doc.RootElement);
            mgr.Tick(0);
            var f = mgr.Figures["Timeless Traveller"];
            var line = f.TravelLine;
            Expect("avatar has a dashed travel line", line?.Mesh is not null);
            var geometry = line!.Mesh!;
            using var arrays = geometry.SurfaceGetArrays(0);
            var points = arrays[(int)Mesh.ArrayType.Vertex].AsVector3Array();
            var uv = arrays[(int)Mesh.ArrayType.TexUV].AsVector2Array();
            Expect("densified line point count", points.Length == 8);
            Near("line starts at foot X", points[0].X, 0, .0001);
            Near("line starts at foot Z", points[0].Z, -80, .0001);
            Near("line ground plus .3", points[0].Y, .3, .0001);
            Near("UV starts at zero", uv[0].X, 0);
            Near("UV uses cumulative 3D distance", uv[1].X, Math.Sqrt(17), .0001);
            Near("UV includes bend distance", uv[^1].X, 3 * Math.Sqrt(17) + 16, .0001);
            Expect("route line has the shared shader material", line.MaterialOverride is ShaderMaterial);
            var material = (ShaderMaterial)line.MaterialOverride!;
            Expect("line shader compiles with three uniforms", material.Shader.GetShaderUniformList().Count == 3);
            Near("browser dash metres", material.GetShaderParameter("dash_size").AsDouble(), .9, .0001);
            Near("browser gap metres", material.GetShaderParameter("gap_size").AsDouble(), .6, .0001);
            Expect("one initial line build", f.TravelLineBuilds == 1);
            mgr.Tick(4.9);
            Expect("within bucket reuses buffer", f.TravelLine == line && f.TravelLineBuilds == 1);
            mgr.Tick(.1);
            Expect("bucket rollover rebuilds once", f.TravelLine != line && f.TravelLineBuilds == 2);
            Expect("old line hidden and queued by owner", !line.Visible && line.IsQueuedForDeletion());
            var trimmed = f.TravelLine!.Mesh!.SurfaceGetArrays(0)[(int)Mesh.ArrayType.Vertex].AsVector3Array();
            Expect("trimmed point count", trimmed.Length == 7);
            Near("trimmed first point is the walked point X", trimmed[0].X, 5, .0001);
            Near("trimmed first point is the walked point Z", trimmed[0].Z, -80, .0001);
            Near("trimmed first point is terrain plus .3", trimmed[0].Y, 1.55, .0001);
            raise = 2;
            height.Reset(height.Overview);
            mgr.Tick(0);
            Expect("height revision rebuilds within same bucket", f.TravelLineBuilds == 3);
            var raised = f.TravelLine!.Mesh!.SurfaceGetArrays(0)[(int)Mesh.ArrayType.Vertex].AsVector3Array();
            Near("new relief resampled", raised[0].Y, 3.55, .0001);
            mgr.Tick(24);
            Expect("terminal single point has no line", f.TravelLine is null && f.TravelLineBuilds == 3);
            row["order"] = Order(fixtures, "Timeless Traveller", "trip-line", 2, revision: 2, status: "ended", waypoints: "[[0,-80,0],[12,-80,12],[12,-64,28]]");
            changed["motion_now"] = 129; changed["order_seq"] = 2;
            using (var ended = JsonDocument.Parse(changed.ToJsonString())) await mgr.Apply(ended.RootElement);
            mgr.Tick(Dt);
            Expect("the ended order clears the travel line key", f.TravelLine is null && f.TravelKey == "");
            await host.ToSignal(host.GetTree(), SceneTree.SignalName.ProcessFrame);
            await host.ToSignal(host.GetTree(), SceneTree.SignalName.ProcessFrame);
            Expect("replaced line freed", !GodotObject.IsInstanceValid(line));
            Expect("replaced mesh disposed, shared material kept", GodotObject.IsInstanceValid(material) && !GodotObject.IsInstanceValid(geometry));
        }
        finally { mgr.QueueFree(); }
    }

    /// <summary>
    /// T4 (review fix round 1), end to end through the navigation server: the open-air map (<c>LocationNav.CreateOutdoor</c>)
    /// carries the traveller as a moving agent and a figure standing out in the open (no order, no location, no footprint)
    /// as a static one (decision 7). "Timeless Traveller" walks (0, 0) → (100, 0) at 1 m/s from motion 100, accepted at
    /// motion 150 on Q = (50, 0); "Arrival Traveller" stands on (60, 0) exactly on the route. Hand-derived bounds:
    /// <list type="bullet">
    /// <item>both are human (radius 0.25 each): the drawn point passes x = 60 with |z| ≥ 0.5 − 0.05 = 0.45 and |z| ≤ 3
    /// (<c>TravelRefine.LateralMaxM</c>). Along it cannot slow down: RVO's head-on answer only brakes, which
/// <c>TravelRefine</c> turns into a step aside at the desired speed (1 m/s) once the agent is within RVO's horizon
/// (1 s); the centres may come a little closer than 0.5 on the way in (measured 0.446–0.462 m), never closer than one
/// radius (0.25);</item>
    /// <item>along nothing changes: at every frame x = Q.x (the answer's longitudinal share is dropped, spec 5h);</item>
    /// <item>after the answer stops deviating, l returns at 0.5 m/s: from the largest |l| reached after x = 60, one second
    /// later |l| = max(0, peak − 0.5) ± 0.05 (two seconds: max(0, peak − 1.0) — with the radius sum 0.5 the peak is below
    /// 1 m, so that is 0).</item>
    /// </list>
    /// Real physics frames between the ticks (as OrderCheck R8): the navigation server answers there.
    /// </summary>
    private static async Task<string> CheckPassing(Node3D host, string fixtures)
    {
        var source = new FixtureSource(Path.Combine(fixtures, "travel"), fixtures);
        using var hf = await source.GetHeightfieldAsync();
        var height = new WorldHeight(HeightfieldOverview.Parse(hf.RootElement));
        var outdoor = LocationNav.CreateOutdoor();
        var mgr = new FigureManager(source, height, _ => { }, strict: true)
        {
            // No GroundYAt: the traveller and the standing figure both stand on the heightfield, so their agents overlap in
            // height (2D avoidance ignores agents whose vertical ranges do not overlap).
            AutoTick = false, Slots = () => new Dictionary<string, LocationSlot>(),
            FootprintIdAt = (_, _) => "", OutdoorNav = () => outdoor,
        };
        host.AddChild(mgr);
        try
        {
            using var first = await source.GetWorldMapAsync();
            var map = JsonNode.Parse(first.RootElement.GetRawText())!;
            map.AsObject().Remove("_nativeReceipt");
            map["motion_now"] = 150; map["order_seq"] = 2;
            foreach (var c in map["characters"]!.AsArray()) c!["travel"] = null;
            Row(map, "Timeless Traveller")["order"] = Order(fixtures, "Timeless Traveller", "trip-pass", 1);
            // Its row stands on Q(150) = (50, 0): the late start (issued at 100) has nothing to blend (plan E7 Task 4).
            Row(map, "Timeless Traveller")["pos"] = new JsonObject { ["x"] = 50, ["z"] = 0 };
            Row(map, "Arrival Traveller")["pos"] = new JsonObject { ["x"] = 60, ["z"] = 0 };
            using (var doc = JsonDocument.Parse(map.ToJsonString())) await mgr.Apply(doc.RootElement);
            mgr.Tick(0);
            var t = mgr.Figures["Timeless Traveller"];
            var standing = mgr.Figures["Arrival Traveller"];
            var player = mgr.OrderPlayerOf("Timeless Traveller")!;
            Near("T4 the standing figure on the route X", standing.Position.X, 60, 1e-6);
            Near("T4 the standing figure on the route Z", standing.Position.Z, 0, 1e-6);
            double minGap = double.PositiveInfinity, zAtPass = double.NaN, peak = 0, peakAt = double.NaN, maxAlong = 0;
            bool agentsSeen = false;
            var offsets = new List<(double T, double L)>();
            double t0 = mgr.Clock;
            while (mgr.Clock - t0 < 16 - 1e-9)
            {
                await host.ToSignal(host.GetTree(), SceneTree.SignalName.PhysicsFrame);
                double xBefore = t.Position.X;
                mgr.Tick(Dt);
                var p = t.Position;
                double el = mgr.Clock - t0;
                agentsSeen |= mgr.HasAgentOn("Timeless Traveller", outdoor) && mgr.HasAgentOn("Arrival Traveller", outdoor);
                minGap = Math.Min(minGap, Math.Sqrt((p.X - 60) * (p.X - 60) + p.Z * p.Z));
                maxAlong = Math.Max(maxAlong, Math.Abs(p.X - (50 + el)));
                if (xBefore < 60 && p.X >= 60) zAtPass = Math.Abs(p.Z);
                double l = Math.Abs(player.TravelOffset);
                offsets.Add((el, l));
                // The return starts after the last frame past the figure in which l did not fall (the answer still
                // deviated: RVO keeps a little push while the bodies clear each other).
                if (p.X >= 60 && l > 0 && offsets.Count >= 2 && l >= offsets[^2].L - 1e-12) { peak = l; peakAt = el; }
            }
            Expect("T4 both are agents of the open-air map (the standing one static)", agentsSeen);
            GD.Print($"[travel] T4 |z| at x=60 {zAtPass:0.###} m, min gap {minGap:0.###} m, return from l {peak:0.###} m at {peakAt:0.###} s");
            Expect($"T4 passes with |z| >= .45 (got {zAtPass:0.###})", zAtPass >= .45 && zAtPass <= 3);
            Expect($"T4 the centres never closer than one radius (got {minGap:0.###})", minGap >= .25);
            // 1e-4: the figure's position is a float Vector3 (at x = 60 one ulp is 3.8e-6).
            Expect($"T4 along stays on Q (largest |x - Q.x| {maxAlong:0.#######})", maxAlong <= 1e-4);
            double LAt(double when) => offsets.First(o => o.T >= when - 1e-9).L;
            Near("T4 one second into the return l fell by .5", LAt(peakAt + 1), Math.Max(0, peak - .5), .05);
            Near("T4 two seconds into the return l fell by 1.0 (or to 0)", LAt(peakAt + 2), Math.Max(0, peak - 1), .05);
            return $"passing |z|={zAtPass:0.###} gap={minGap:0.###} peak={peak:0.###}";
        }
        finally
        {
            mgr.ReleaseAvoidance();
            mgr.QueueFree();
            outdoor.Free();
        }
    }

    /// <summary>
    /// Task 4 review fix round 2: a travel segment faster than the order's nominal speed (terrain speed_factor 1.2 — the
    /// shipped type "path") with no other agent anywhere. Route (0, 0) → (120, 0) in 100 s from motion 100, order speed
    /// 1 m/s: the desired velocity is (1.2, 0). With max_speed = the nominal 1 m/s RVO caps its answer at (1, 0); along
    /// −0.2 &lt; −0.05 and across 0 would read as braking and step the traveller aside at 1.2 m/s — l = 3 after 2.5 s, without
    /// anyone near (fails on 8487ed541). With max_speed = max(nominal, |desired|) = 1.2 the answer is the desired velocity
    /// (deviation 0 ≤ 0.05), so l stays 0: over 5 s |l| = 0 and |z| ≤ 1e-4 (float positions), x follows 60 + 1.2 · t.
    /// </summary>
    private static async Task<string> CheckFastSegment(Node3D host, string fixtures)
    {
        var source = new FixtureSource(Path.Combine(fixtures, "travel"), fixtures);
        using var hf = await source.GetHeightfieldAsync();
        var height = new WorldHeight(HeightfieldOverview.Parse(hf.RootElement));
        var outdoor = LocationNav.CreateOutdoor();
        var mgr = new FigureManager(source, height, _ => { }, strict: true)
        {
            AutoTick = false, Slots = () => new Dictionary<string, LocationSlot>(),
            FootprintIdAt = (_, _) => "", OutdoorNav = () => outdoor,
        };
        host.AddChild(mgr);
        try
        {
            using var first = await source.GetWorldMapAsync();
            var map = JsonNode.Parse(first.RootElement.GetRawText())!;
            map.AsObject().Remove("_nativeReceipt");
            map["motion_now"] = 150; map["order_seq"] = 2;
            // The traveller alone: no other row, so no other agent.
            var chars = map["characters"]!.AsArray();
            for (int i = chars.Count - 1; i >= 0; i--)
                if (chars[i]!["name"]!.GetValue<string>() != "Timeless Traveller") chars.RemoveAt(i);
            Row(map, "Timeless Traveller")["travel"] = null;
            Row(map, "Timeless Traveller")["order"] = Order(fixtures, "Timeless Traveller", "trip-fast", 1, waypoints: "[[0,0,0],[120,0,100]]");
            // Its row stands on Q(150) = (60, 0): the late start (issued at 100) has nothing to blend (plan E7 Task 4).
            Row(map, "Timeless Traveller")["pos"] = new JsonObject { ["x"] = 60, ["z"] = 0 };
            using (var doc = JsonDocument.Parse(map.ToJsonString())) await mgr.Apply(doc.RootElement);
            mgr.Tick(0);
            var t = mgr.Figures["Timeless Traveller"];
            var player = mgr.OrderPlayerOf("Timeless Traveller")!;
            Near("T4d starts on Q X", t.Position.X, 60, .01);
            double maxL = 0, maxZ = 0, maxAlong = 0;
            bool agentSeen = false;
            double t0 = mgr.Clock;
            while (mgr.Clock - t0 < 5 - 1e-9)
            {
                await host.ToSignal(host.GetTree(), SceneTree.SignalName.PhysicsFrame);
                mgr.Tick(Dt);
                double el = mgr.Clock - t0;
                agentSeen |= mgr.HasAgentOn("Timeless Traveller", outdoor);
                maxL = Math.Max(maxL, Math.Abs(player.TravelOffset));
                maxZ = Math.Max(maxZ, Math.Abs(t.Position.Z));
                maxAlong = Math.Max(maxAlong, Math.Abs(t.Position.X - (60 + 1.2 * el)));
            }
            Expect("T4d the traveller is an agent of the open-air map", agentSeen);
            Expect($"T4d a faster segment with no one near keeps l = 0 (largest |l| {maxL:0.###})", maxL == 0);
            Expect($"T4d stays on the route (largest |z| {maxZ:0.#######})", maxZ <= 1e-4);
            Expect($"T4d along follows Q at 1.2 m/s (largest |x - Q.x| {maxAlong:0.#######})", maxAlong <= 1e-4);
            return "fast-segment l=0";
        }
        finally
        {
            mgr.ReleaseAvoidance();
            mgr.QueueFree();
            outdoor.Free();
        }
    }

    /// <summary>
    /// Plan E6 Task 5 (decision 10): a party follower walks in formation behind its leader while the leader plays a live
    /// travel order (fixtures/travel/party.json swapped into the travel world; no open-air map, so no avoidance — the
    /// formation alone). Slot i stands <c>back = 1.2 · (i // 2 + 1)</c> m back on the leader's trail and <c>side = ±0.6</c>
    /// along its left normal (−dz, dx)/|d|. Derived in native/fixtures/README.md, "Party formation":
    /// <list type="bullet">
    /// <item>F1 — the leader on (0, 0) → (100, 0) at 1 m/s from motion 100, accepted at 150 on (50, 0); 20 s of 1/60 s frames.
    /// Left normal of +x is (0, 1): from 3 s on, A stands 1.2 ± 0.1 behind and +0.6 ± 0.1 to the side, B 1.2 ± 0.1 behind
    /// and −0.6 ± 0.1; a follower is never closer than 0.8 m to the leader (the slot lies √(1.2² + 0.6²) = 1.34 m off).</item>
    /// <item>F2 — route (0, 0) → (50, 0) → (50, 30), 1 m/s from motion 100, accepted at 140 on (40, 0), 25 s: the leader
    /// turns left at (50, 0). A follower keeps to the trail — its distance to the route polyline never exceeds |side| + 0.3
    /// = 0.9 m (a short cut across the corner would leave it: the chord from (40, ±0.6) to (50.6, 10) passes 4.7 m off) —
    /// and at the end (leader on (50, 15), heading +z, left normal (−1, 0)) A stands on (49.4, 13.8), B on (50.6, 13.8)
    /// ± 0.1.</item>
    /// <item>F3 — B's row 18.8 m behind its slot ((30, −0.6), the slot (48.8, −0.6)): farther than FollowTrail.SnapM 10 m, it
    /// blends onto the slot in PairBlend.BlendS 0.4 s — after 12 frames (0.2 s) more than 5 m from its row point (a walk
    /// at the catch-up cap 1 + 1 = 2 m/s would have made 0.4 m), after 24 frames on the slot ± 0.05.</item>
    /// <item>F4 — after F1 (motion 170): the leader's revision ended, the followers' rows on (65, ±2) with their follow:
    /// no formation, a 0.3 s blend onto the row points (deviation 0 ± 0.01); the leader's row without order on (80, 0)
    /// (it walks freely): still no formation, the followers stay on their row points for 2 s (deviation 0); a new journey
    /// of the leader: the formation again, 3 s later A on (x − 1.2, +0.6) and B on (x − 1.2, −0.6) ± 0.1.</item>
    /// <item>F5 (review fix round 1, K1) — F1 again with the open-air map (every figure is an avoidance agent of it, the
    /// manager ticked once per physics frame so RVO answers arrive): with no one but the party near, the three move in
    /// step (equal velocities, no collision course), RVO's answer equals the desired velocity and adds no deviation, so
    /// F1's numbers hold unchanged — from 3 s on 1.2 ± 0.1 behind and ±0.6 ± 0.1 aside, the leader 20 m on to (70, 0)
    /// ± 0.01. (The answer used to replace the whole step and was reported back as the next desired velocity: the
    /// follower kept the speed of its first answer.)</item>
    /// <item>F6 (review fix round 1, I1) — B's row 6 m behind its slot ((42.8, −0.6), the slot (48.8, −0.6)); 6 &lt; SnapM, so
    /// it walks. The leader walks +x at v = 1 m/s; B may close at most 1 m/s relative to its slot, so its whole speed is
    /// v + 1 = 2 m/s (first frame: FollowStep min(6 / 0.5, 1 + 1) = 2; then the slot's 1 m/s carried plus min(d / 0.5, 1)
    /// = 1 m/s closing, d ≥ 5 m). After 60 frames (1 s): B on (44.8, −0.6) ± 0.02, its gap to the slot 5 ± 0.02, and no
    /// frame faster than 2 m/s (+ 1e-3). (Carrying plus FollowStep used to make 3 m/s: B on 45.8.)</item>
    /// </list>
    /// </summary>
    private static async Task<string> CheckParty(Node3D host, string fixtures)
    {
        const string L = "Party Leader", A = "Party Follower A", B = "Party Follower B";
        var source = new FixtureSource(Path.Combine(fixtures, "travel"), fixtures);
        using var hf = await source.GetHeightfieldAsync();
        var height = new WorldHeight(HeightfieldOverview.Parse(hf.RootElement));
        using var first = await source.GetWorldMapAsync();
        var rows = JsonNode.Parse(File.ReadAllText(Path.Combine(fixtures, "travel", "party.json")))!["characters"]!;
        FigureManager Manager()
        {
            var mgr = new FigureManager(source, height, _ => { }, strict: true)
            { AutoTick = false, GroundYAt = (_, _) => 0, Slots = () => new Dictionary<string, LocationSlot>(), FootprintIdAt = (_, _) => "" };
            host.AddChild(mgr);
            return mgr;
        }
        JsonNode Map(double motion, long orderSeq)
        {
            var map = JsonNode.Parse(first.RootElement.GetRawText())!;
            map.AsObject().Remove("_nativeReceipt");
            map["characters"] = rows.DeepClone();
            map["motion_now"] = motion; map["order_seq"] = orderSeq;
            return map;
        }
        async Task Apply(FigureManager mgr, JsonNode map)
        {
            using var doc = JsonDocument.Parse(map.ToJsonString());
            await mgr.Apply(doc.RootElement);
        }
        static double PolylineDist(Vector3 p, (double X, double Z)[] line)
        {
            double best = double.PositiveInfinity;
            for (int i = 0; i + 1 < line.Length; i++)
            {
                var (ax, az) = line[i]; var (bx, bz) = line[i + 1];
                double dx = bx - ax, dz = bz - az, len2 = dx * dx + dz * dz;
                double t = Math.Clamp(((p.X - ax) * dx + (p.Z - az) * dz) / len2, 0, 1);
                double ex = p.X - (ax + t * dx), ez = p.Z - (az + t * dz);
                best = Math.Min(best, Math.Sqrt(ex * ex + ez * ez));
            }
            return best;
        }

        // F1 + F4
        var m1 = Manager();
        string f4;
        try
        {
            var map = Map(150, 2);
            Row(map, L)["order"] = Order(fixtures, L, "trip-party", 1);
            await Apply(m1, map);
            var lead = m1.Figures[L]; var fa = m1.Figures[A]; var fb = m1.Figures[B];
            double minGap = double.PositiveInfinity;
            for (int i = 0; i < 1200; i++)
            {
                m1.Tick(Dt);
                minGap = Math.Min(minGap, Math.Min(fa.Position.DistanceTo(lead.Position), fb.Position.DistanceTo(lead.Position)));
                if (i + 1 < 180) continue;
                Near("F1 A 1.2 behind", lead.Position.X - fa.Position.X, 1.2, .1); Near("F1 A +0.6 aside", fa.Position.Z - lead.Position.Z, .6, .1);
                Near("F1 B 1.2 behind", lead.Position.X - fb.Position.X, 1.2, .1); Near("F1 B -0.6 aside", fb.Position.Z - lead.Position.Z, -.6, .1);
            }
            Expect("F1 both in formation", m1.InFormation(A) && m1.InFormation(B));
            Near("F1 the leader walked 20 m", lead.Position.X, 70, .01);
            Expect($"F1 never closer than 0.8 m to the leader (got {minGap:0.###})", minGap >= .8);

            // F4: the leader arrived — the followers are drawn from their rows, not in formation.
            map = Map(170, 3);
            var r = Row(map, L);
            r["order"] = Order(fixtures, L, "trip-party", 3, revision: 2, status: "ended");
            r["pos"] = new JsonObject { ["x"] = 70, ["z"] = 0 };
            Row(map, A)["pos"] = new JsonObject { ["x"] = 65, ["z"] = 2 };
            Row(map, B)["pos"] = new JsonObject { ["x"] = 65, ["z"] = -2 };
            await Apply(m1, map);
            for (int i = 0; i < 20; i++) m1.Tick(Dt);
            Expect("F4 the arrival ends the formation", !m1.InFormation(A) && !m1.InFormation(B) && !m1.HasLiveTravel(L));
            Near("F4 A blends onto its row X", fa.Position.X, 65, .01); Near("F4 A blends onto its row Z", fa.Position.Z, 2, .01);
            Near("F4 B blends onto its row X", fb.Position.X, 65, .01); Near("F4 B blends onto its row Z", fb.Position.Z, -2, .01);
            // The leader walks freely (no travel): the followers stay on their rows.
            map = Map(171, 5);
            Row(map, L)["pos"] = new JsonObject { ["x"] = 80, ["z"] = 0 };
            Row(map, A)["pos"] = new JsonObject { ["x"] = 65, ["z"] = 2 };
            Row(map, B)["pos"] = new JsonObject { ["x"] = 65, ["z"] = -2 };
            await Apply(m1, map);
            double drift = 0;
            for (int i = 0; i < 120; i++)
            {
                m1.Tick(Dt);
                drift = Math.Max(drift, Math.Max(fa.Position.DistanceTo(new Vector3(65, fa.Position.Y, 2)), fb.Position.DistanceTo(new Vector3(65, fb.Position.Y, -2))));
            }
            Expect("F4 a freely walking leader has no formation", !m1.InFormation(A) && !m1.InFormation(B));
            Expect($"F4 the followers stay on their rows (largest deviation {drift:0.######})", drift <= 1e-4);
            Expect("F4 the leader walked off", lead.Position.X > 72);
            // A new journey: the formation again.
            map = Map(200, 6);
            Row(map, L)["pos"] = new JsonObject { ["x"] = 80, ["z"] = 0 };
            Row(map, A)["pos"] = new JsonObject { ["x"] = 65, ["z"] = 2 };
            Row(map, B)["pos"] = new JsonObject { ["x"] = 65, ["z"] = -2 };
            Row(map, L)["order"] = Order(fixtures, L, "trip-party-2", 6, waypoints: "[[80,0,0],[180,0,100]]", started: 200);
            await Apply(m1, map);
            for (int i = 0; i < 180; i++) m1.Tick(Dt);
            Expect("F4 a new journey brings the formation back", m1.InFormation(A) && m1.InFormation(B));
            Near("F4 A behind again", lead.Position.X - fa.Position.X, 1.2, .1); Near("F4 A aside again", fa.Position.Z - lead.Position.Z, .6, .1);
            Near("F4 B behind again", lead.Position.X - fb.Position.X, 1.2, .1); Near("F4 B aside again", fb.Position.Z - lead.Position.Z, -.6, .1);
            f4 = $"F1 gap>={minGap:0.##} F4 rows 0.3 s, free 0, again";
        }
        finally { m1.QueueFree(); }

        // F2: the corner.
        var m2 = Manager();
        double worst = 0;
        try
        {
            var map = Map(140, 2);
            Row(map, L)["pos"] = new JsonObject { ["x"] = 40, ["z"] = 0 };
            Row(map, A)["pos"] = new JsonObject { ["x"] = 38.8, ["z"] = .6 };
            Row(map, B)["pos"] = new JsonObject { ["x"] = 38.8, ["z"] = -.6 };
            Row(map, L)["order"] = Order(fixtures, L, "trip-corner", 1, waypoints: "[[0,0,0],[50,0,50],[50,30,80]]");
            await Apply(m2, map);
            var line = new (double X, double Z)[] { (0, 0), (50, 0), (50, 30) };
            var fa = m2.Figures[A]; var fb = m2.Figures[B]; var lead = m2.Figures[L];
            for (int i = 0; i < 1500; i++)
            {
                m2.Tick(Dt);
                worst = Math.Max(worst, Math.Max(PolylineDist(fa.Position, line), PolylineDist(fb.Position, line)));
            }
            Expect($"F2 the followers keep to the trail (largest distance {worst:0.###} m)", worst <= .9);
            Near("F2 the leader on (50, 15) X", lead.Position.X, 50, .01); Near("F2 the leader on (50, 15) Z", lead.Position.Z, 15, .01);
            Near("F2 A after the turn X", fa.Position.X, 49.4, .1); Near("F2 A after the turn Z", fa.Position.Z, 13.8, .1);
            Near("F2 B after the turn X", fb.Position.X, 50.6, .1); Near("F2 B after the turn Z", fb.Position.Z, 13.8, .1);
        }
        finally { m2.QueueFree(); }

        // F3: a follower far off its slot blends onto it.
        var m3 = Manager();
        try
        {
            var map = Map(150, 2);
            Row(map, B)["pos"] = new JsonObject { ["x"] = 30, ["z"] = -.6 };
            Row(map, L)["order"] = Order(fixtures, L, "trip-snap", 1);
            await Apply(m3, map);
            var fb = m3.Figures[B]; var lead = m3.Figures[L];
            var start = new Vector3(30, fb.Position.Y, -.6f);
            m3.Tick(Dt);
            for (int i = 0; i < 12; i++) m3.Tick(Dt);
            Expect($"F3 blends, not walks (moved {fb.Position.DistanceTo(start):0.##} m in 0.2 s)", fb.Position.DistanceTo(start) > 5);
            for (int i = 0; i < 12; i++) m3.Tick(Dt);
            Near("F3 on the slot X", fb.Position.X, lead.Position.X - 1.2, .05); Near("F3 on the slot Z", fb.Position.Z, -.6, .05);
        }
        finally { m3.QueueFree(); }
        // F5: F1 with the open-air map — the avoidance answer must not lock the follower's speed.
        var outdoor = LocationNav.CreateOutdoor();
        // F5o (final review m1; "o" for the open-air map — the free-leader block has its own F5a): a manager without any figure ticks without asking for the open-air map — its getter creates
        // the map on first use, so a per-frame question re-created it after it was released. 10 ticks, 0 agents → 0 calls
        // (before the fix: one call per tick from the measurement's agent count = 10).
        var m0 = Manager();
        int outdoorAsks = 0;
        m0.OutdoorNav = () => { outdoorAsks++; return outdoor; };
        try
        {
            for (int i = 0; i < 10; i++) m0.Tick(Dt);
            Expect($"F5o no figure, no agent: the open-air map is not asked for ({outdoorAsks} calls in 10 ticks)", outdoorAsks == 0);
        }
        finally { m0.QueueFree(); }
        var m5 = Manager();
        m5.OutdoorNav = () => outdoor;
        bool agents = false;
        try
        {
            var map = Map(150, 2);
            Row(map, L)["order"] = Order(fixtures, L, "trip-party", 1);
            await Apply(m5, map);
            var lead = m5.Figures[L]; var fa = m5.Figures[A]; var fb = m5.Figures[B];
            for (int i = 0; i < 1200; i++)
            {
                await host.ToSignal(host.GetTree(), SceneTree.SignalName.PhysicsFrame);
                m5.Tick(Dt);
                agents |= m5.HasAgentOn(A, outdoor) && m5.HasAgentOn(B, outdoor);
                if (i + 1 < 180) continue;
                Near("F5 A 1.2 behind", lead.Position.X - fa.Position.X, 1.2, .1); Near("F5 A +0.6 aside", fa.Position.Z - lead.Position.Z, .6, .1);
                Near("F5 B 1.2 behind", lead.Position.X - fb.Position.X, 1.2, .1); Near("F5 B -0.6 aside", fb.Position.Z - lead.Position.Z, -.6, .1);
            }
            Expect("F5 the followers are agents of the open-air map", agents);
            Expect("F5 both in formation", m5.InFormation(A) && m5.InFormation(B));
            Near("F5 the leader walked 20 m", lead.Position.X, 70, .01);
        }
        finally
        {
            m5.ReleaseAvoidance();
            m5.QueueFree();
            outdoor.Free();
        }

        // F6: the catch-up cap — at most the leader's speed + 1 m/s.
        var m6 = Manager();
        double fastest = 0;
        try
        {
            var map = Map(150, 2);
            Row(map, B)["pos"] = new JsonObject { ["x"] = 42.8, ["z"] = -.6 };
            Row(map, L)["order"] = Order(fixtures, L, "trip-cap", 1);
            await Apply(m6, map);
            var fb = m6.Figures[B]; var lead = m6.Figures[L];
            Near("F6 B starts on its row", fb.Position.X, 42.8, .01);
            for (int i = 0; i < 60; i++)
            {
                var before = fb.Position;
                m6.Tick(Dt);
                fastest = Math.Max(fastest, new Vector2(fb.Position.X - before.X, fb.Position.Z - before.Z).Length() / Dt);
            }
            Near("F6 B after 1 s X", fb.Position.X, 44.8, .02); Near("F6 B after 1 s Z", fb.Position.Z, -.6, .02);
            Near("F6 the gap to the slot", lead.Position.X - 1.2 - fb.Position.X, 5, .02);
            Expect($"F6 never faster than v + 1 = 2 m/s (fastest {fastest:0.####})", fastest <= 2 + 1e-3);
        }
        finally { m6.QueueFree(); }
        return $"party {f4} F2 worst trail distance {worst:0.##} (limit 0.9) F3 blend 0.4 s F5 open-air F6 fastest {fastest:0.###} m/s";
    }

    /// <summary>
    /// Plan E7 Task 8 (decision 7, review I5/I7, R2 N3): followers walk in formation behind a FREELY walking avatar leader
    /// and settle on the server's points when it stops (fixtures/travel/free_party.json; derived in
    /// native/fixtures/README.md, "Free leader formation"). "Free Leader" L is a foreign avatar (its row carries
    /// <c>pos_report</c>) without an order, "Free Follower A"/"B" (F0/F1) follow it in slot 0/1. The world map is polled
    /// through the client's own <see cref="PollScheduler"/> (<see cref="PollSpec.Worldmap3d"/>, push stream connected:
    /// every 6 s, at least 3 s apart) on the manager's clock; the fixture answers each fetch when the case says so.
    /// <list type="bullet">
    /// <item>free F4 — L glides (0, 0) → (0, 6) at 1.5 m/s (report n 2 <c>stop</c>, applied at 8.25 s): from 1 s into
    /// the glide F0 on (−0.6, z − 1.2), F1 on (0.6, z − 1.2) ± 0.05; the glide ends at t_h ≈ 12.217 s, after the
    /// 6-s fetch of 12.0 s (t_h − 0.217) began.</item>
    /// <item>free F5a/F5c — no answer after the halt: the formation holds on (∓0.6, 4.8) ± 0.05 through t_h + 2 … 3 s and
    /// on to t_h + 8 s; then a 0.3 s blend onto the known rows (∓0.6, −1.2), there ± 1e-3 at t_h + 8.3 s.</item>
    /// <item>free F5d/F5b — the 12.0-s fetch is answered at t_h + 0.5 (L's stop row on its drawn point ⇒ S): fetched
    /// before S, it ends nothing (on the slots at t_h + 2.5); S wakes the poll once: the next fetch starts 3.0 s after the
    /// 12.0-s one (t_h + 2.783), not 6 s; answered at t_h + 3.0 with F0 (−0.6, 4.8), F1 (1.2, 4.8) ⇒ a 0.3 s blend, there
    /// ± 1e-3 at t_h + 3.3.</item>
    /// <item>free F7 — F1's row carries a place: never in the formation, on its row (0.6, −1.2) ± 1e-3; F0 as in F4.</item>
    /// <item>free F6 — L (report <c>tick</c>) jumps to (40, 2.8): a new trail, the followers blend (40 m > SnapM) onto
    /// (39.4, 1.6) / (40.6, 1.6) ± 0.05 within 0.4 s; the old trail would have put them on (38.8, 3.4) / (38.8, 2.2).</item>
    /// </list>
    /// </summary>
    private static async Task<string> CheckFreeLeader(Node3D host, string fixtures)
    {
        const string L = "Free Leader", A = "Free Follower A", B = "Free Follower B";
        // 6 m at 1.5 m/s (the report's time span: a tick report's velocity 6 / 4 = 1.5 m/s); RemoteWalk sets the figure onto
        // the point within 0.05 m: (6 − 0.05) / 1.5 = 3.967 s (README "Free leader formation").
        const double GlideS = 6 / 1.5;
        var source = new FixtureSource(Path.Combine(fixtures, "travel"), fixtures);
        using var hf = await source.GetHeightfieldAsync();
        var height = new WorldHeight(HeightfieldOverview.Parse(hf.RootElement));
        using var first = await source.GetWorldMapAsync();
        var rows = JsonNode.Parse(File.ReadAllText(Path.Combine(fixtures, "travel", "free_party.json")))!["characters"]!;
        static JsonObject R(JsonArray chars, string name) => chars.First(c => c!["name"]!.GetValue<string>() == name)!.AsObject();
        static void Report(JsonArray chars, double x, double z, long n, double atS, string reason)
        {
            var l = R(chars, L);
            l["pos"] = new JsonObject { ["x"] = x, ["z"] = z };
            l["pos_report"] = new JsonObject { ["n"] = n, ["at_s"] = atS, ["reason"] = reason };
        }
        JsonNode Map(Action<JsonArray>? edit = null)
        {
            var map = JsonNode.Parse(first.RootElement.GetRawText())!;
            map.AsObject().Remove("_nativeReceipt");
            var chars = (JsonArray)rows.DeepClone();
            edit?.Invoke(chars);
            map["characters"] = chars;
            map["motion_now"] = 100; map["order_seq"] = 1;
            return map;
        }
        async Task<FreeRun> Start(Action<JsonArray>? initial = null)
        {
            var mgr = new FigureManager(source, height, _ => { }, strict: true)
            { AutoTick = false, GroundYAt = (_, _) => 0, Slots = () => new Dictionary<string, LocationSlot>(), FootprintIdAt = (_, _) => "" };
            host.AddChild(mgr);
            var run = new FreeRun(mgr);
            run.Answer(Map(initial));
            await mgr.FirstPollDone;
            return run;
        }
        static void Slots(FreeRun run, string label, Vector3 a, double ax, double az, Vector3 b, double bx, double bz, double eps)
        {
            Near($"{label} F0 X", a.X, ax, eps); Near($"{label} F0 Z", a.Z, az, eps);
            Near($"{label} F1 X", b.X, bx, eps); Near($"{label} F1 Z", b.Z, bz, eps);
        }

        // The common start: rows on the slots of L (0, 0), L's stop report answers the 6-s fetch at 8.25 s (7.95 s at the
        // 1.4 m/s glide before 2026-12-17: the halt stays just past the 12-s fetch); the glide.
        async Task<(FreeRun Run, double Th)> Glide(bool placedB, double answerAt = 8.25, string reason = "stop", Action<FreeRun>? midGlide = null)
        {
            Action<JsonArray> place = c => { if (placedB) R(c, B)["place"] = new JsonObject { ["id"] = "bench-1", ["slot"] = 0 }; };
            var run = await Start(place);
            var m = run.Mgr;
            var lead = m.Figures[L]; var fa = m.Figures[A]; var fb = m.Figures[B];
            run.Until(answerAt);
            Expect("free the 6-s fetch is in flight", run.Fetches.Count == 2 && run.Pending);
            Near("free the 6-s fetch", run.Fetches[1], 6, 1.5 * Dt);
            run.Answer(Map(c => { place(c); Report(c, 0, 6, 2, 100 + GlideS, reason); }));
            double glideFrom = m.Clock;
            int checkedFrames = 0;
            while (Math.Abs(lead.Position.Z - 6) > 1e-6 && m.Clock - glideFrom < 6)
            {
                run.Step();
                midGlide?.Invoke(run);
                if (placedB)
                {
                    Expect("free F7 the seated follower is not in the formation", !m.InFormation(B));
                    Near("free F7 F1 stays on its row X", fb.Position.X, .6, 1e-3); Near("free F7 F1 stays on its row Z", fb.Position.Z, -1.2, 1e-3);
                }
                if (m.Clock - glideFrom < 1 || reason != "stop") continue;
                checkedFrames++;
                Expect("free F4 F0 in the formation", m.InFormation(A));
                Near("free F4 F0 X", fa.Position.X, lead.Position.X - .6, .05); Near("free F4 F0 Z", fa.Position.Z, lead.Position.Z - 1.2, .05);
                if (placedB) continue;
                Expect("free F4 F1 in the formation", m.InFormation(B));
                Near("free F4 F1 X", fb.Position.X, lead.Position.X + .6, .05); Near("free F4 F1 Z", fb.Position.Z, lead.Position.Z - 1.2, .05);
            }
            if (reason == "stop")
            {
                Expect($"free F4 checked the glide ({checkedFrames} frames)", checkedFrames >= 150);
                Near("free F4 the glide took (6 − 0.05) / 1.5 s", m.Clock - glideFrom, (6 - .05) / 1.5, 2 * Dt);
            }
            return (run, m.Clock);
        }

        // F4 + F5a + F5c: no answer after the halt.
        string a5;
        {
            var (run, th) = await Glide(placedB: false);
            var m = run.Mgr; var fa = m.Figures[A]; var fb = m.Figures[B];
            try
            {
                Expect("free F4 the 12-s fetch began before the halt", run.Fetches.Count == 3 && run.Fetches[2] < th);
                Near("free F4 the 12-s fetch", run.Fetches[2], 12, 1.5 * Dt);
                run.Until(th + 8 - 2 * Dt, () =>
                {
                    Expect("free F5a the halted formation holds", m.InFormation(A) && m.InFormation(B));
                    Slots(run, "free F5a on the formation points", fa.Position, -.6, 4.8, fb.Position, .6, 4.8, .05);
                });
                run.Until(th + 8.3 + 2 * Dt);
                Expect("free F5c the cap ends the formation", !m.InFormation(A) && !m.InFormation(B));
                Slots(run, "free F5c on the known rows", fa.Position, -.6, -1.2, fb.Position, .6, -1.2, 1e-3);
                Expect($"free F5c no answer, no further fetch ({run.Fetches.Count})", run.Fetches.Count == 3);
                a5 = $"t_h={th:0.00}";
            }
            finally { run.Dispose(); }
        }

        // F4 + F5d + F5b: the fetch begun before the halt lands after it, S wakes the poll.
        string d5;
        {
            var (run, th) = await Glide(placedB: false);
            var m = run.Mgr; var fa = m.Figures[A]; var fb = m.Figures[B];
            try
            {
                run.Until(th + .5);
                Expect("free F5d the 12-s fetch is still open", run.Pending && run.Fetches.Count == 3);
                run.Answer(Map(c => Report(c, 0, 6, 2, 100 + GlideS, "stop")));
                run.Until(th + 3, () =>
                {
                    Expect("free F5d an answer fetched before S ends nothing", m.InFormation(A) && m.InFormation(B));
                    Slots(run, "free F5d on the formation points", fa.Position, -.6, 4.8, fb.Position, .6, 4.8, .05);
                });
                Expect($"free F5d S woke one fetch ({run.Fetches.Count})", run.Fetches.Count == 4 && run.Pending);
                Near("free F5d the woken fetch 3.0 s after the last start", run.Fetches[3] - run.Fetches[2], 3, 1.5 * Dt);
                Near("free F5d the woken fetch at t_h + 2.783", run.Fetches[3] - th, 15 - (8.25 + (6 - .05) / 1.5), .1);
                run.Answer(Map(c =>
                {
                    Report(c, 0, 6, 2, 100 + GlideS, "stop");
                    R(c, A)["pos"] = new JsonObject { ["x"] = -.6, ["z"] = 4.8 };
                    R(c, B)["pos"] = new JsonObject { ["x"] = 1.2, ["z"] = 4.8 };
                }));
                run.Until(th + 3.3 + 2 * Dt);
                Expect("free F5b the answer fetched after S ends the formation", !m.InFormation(A) && !m.InFormation(B));
                Slots(run, "free F5b on the new rows", fa.Position, -.6, 4.8, fb.Position, 1.2, 4.8, 1e-3);
                d5 = $"woken +{run.Fetches[3] - run.Fetches[2]:0.00} s";
            }
            finally { run.Dispose(); }
        }

        // F7: the seated follower stays out.
        {
            var (run, _) = await Glide(placedB: true);
            run.Dispose();
        }

        // F6: a jump of the leader starts a new trail.
        string f6;
        {
            double jumpAt = double.NaN;
            Vector3 aBefore = default, bBefore = default;
            var (run, _) = await Glide(placedB: false, answerAt: 10, reason: "tick", midGlide: r =>
            {
                // The 12-s fetch begins 2 s into the glide (L on (0, 3.0)): answered at once with the jump.
                if (!double.IsNaN(jumpAt) || !r.Pending || r.Fetches.Count != 3) return;
                aBefore = r.Mgr.Figures[A].Position; bBefore = r.Mgr.Figures[B].Position;
                Expect("free F6 in formation before the jump", r.Mgr.InFormation(A) && r.Mgr.InFormation(B));
                r.Answer(Map(c => Report(c, 40, 2.8, 3, 100 + GlideS + .5, "tick")));
                jumpAt = r.Mgr.Clock;
            });
            var m = run.Mgr; var fa = m.Figures[A]; var fb = m.Figures[B];
            try
            {
                Expect("free F6 the jump was answered", !double.IsNaN(jumpAt));
                Near("free F6 the leader was set X", m.Figures[L].Position.X, 40, 1e-4);
                run.Until(jumpAt + .2);
                Expect($"free F6 blends, not walks (F0 moved {fa.Position.DistanceTo(aBefore):0.##} m in 0.2 s)",
                       fa.Position.DistanceTo(aBefore) > 5 && fb.Position.DistanceTo(bBefore) > 5);
                run.Until(jumpAt + .4 + 2 * Dt);
                Expect("free F6 still in formation", m.InFormation(A) && m.InFormation(B));
                Slots(run, "free F6 on the new trail's slots", fa.Position, 39.4, 1.6, fb.Position, 40.6, 1.6, .05);
                f6 = $"jump blend {fa.Position.X:0.00}";
            }
            finally { run.Dispose(); }
        }
        return $"free-leader {a5} F5c cap, F5d {d5} F7 seated out F6 {f6}";
    }

    /// <summary>A push stream that is always connected (the 6-s interval) and never pushes.</summary>
    private sealed class ConnectedHub : AnimaNative.Sync.ISyncHub
    {
        public bool Connected => true;
        public int Generation => 0;
        public IDisposable OnTopics(IReadOnlyCollection<string> topics, Action fn) => new Noop();
        public IDisposable OnState(Action fn) => new Noop();
        private sealed class Noop : IDisposable { public void Dispose() { } }
    }

    /// <summary>
    /// One free-leader run: the manager, the client's poll scheduler on the manager's clock (a timer queue pumped every
    /// frame), the fetch starts the fixture saw, and the fetch it has not answered yet. The figures' settle wake signals
    /// the poll the way <c>MainSync</c> does; every answer is applied with the clock its fetch began at.
    /// </summary>
    private sealed class FreeRun : IDisposable
    {
        private const string Key = "c3d-worldmap";
        public readonly FigureManager Mgr;
        private readonly AnimaNative.Sync.TimerQueue _timers;
        private readonly AnimaNative.Sync.PollScheduler _poll;
        private readonly IDisposable _sub;
        public readonly List<double> Fetches = new();
        private TaskCompletionSource<(JsonNode Map, double Started)>? _pending;
        private double _pendingStart;
        public bool Pending => _pending is not null;

        public FreeRun(FigureManager mgr)
        {
            Mgr = mgr;
            _timers = new AnimaNative.Sync.TimerQueue(() => mgr.Clock * 1000);
            _poll = new AnimaNative.Sync.PollScheduler(_timers, new ConnectedHub());
            mgr.SettleWake += () => _poll.Signal(Key);
            _sub = _poll.Subscribe<(JsonNode Map, double Started)>(Key, Fetch, AnimaNative.Sync.PollSpec.Worldmap3d, (got, error) =>
            {
                if (error is not null) throw error;
                using var doc = JsonDocument.Parse(got.Map.ToJsonString());
                Mgr.ApplyPolled(doc.RootElement.Clone(), got.Started);
            });
        }

        private Task<(JsonNode Map, double Started)> Fetch()
        {
            Fetches.Add(Mgr.Clock);
            _pendingStart = Mgr.Clock;
            _pending = new TaskCompletionSource<(JsonNode Map, double Started)>();
            return _pending.Task;
        }

        /// <summary>The fixture answers the open fetch with <paramref name="map"/> (applied at once).</summary>
        public void Answer(JsonNode map)
        {
            var open = _pending ?? throw new Exception("travel free: no fetch to answer");
            _pending = null;
            open.SetResult((map, _pendingStart));
        }

        public void Step()
        {
            Mgr.Tick(Dt);
            _timers.Pump();
            _poll.Tick();
        }

        public void Until(double clock, Action? each = null)
        {
            while (Mgr.Clock < clock - 1e-9) { Step(); each?.Invoke(); }
        }

        public void Dispose()
        {
            _sub.Dispose();
            Mgr.QueueFree();
        }
    }

    private static void Expect(string field, bool ok) { if (!ok) throw new Exception($"travel {field}"); }
    private static void Near(string field, double actual, double expected, double eps = 1e-8)
    {
        if (Math.Abs(actual - expected) > eps) throw new Exception($"travel {field}: {actual:R} expected {expected:R}");
    }
}
