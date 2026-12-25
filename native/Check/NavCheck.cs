using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Embody;
using AnimaNative.Figures;
using AnimaNative.Hud;
using AnimaNative.Nav;
using AnimaNative.Overview;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check nav</c> (part of every <c>--check</c>, plan 2026-11-25-client-ausfuehrung-e2 Task 3): the Godot bake and
/// navigation map of the nav world, built straight from its source — <c>fixtures/nav/scene_loc-nav.json</c> at world
/// (100, 0), yaw 0, plus the three hand boxes (armchair, bed, rug), then the footprint/funnel part F1–F5
/// (<see cref="NavFootprintCheck"/>). Every number is derived by hand in
/// native/fixtures/README.md, section "Nav world" (the derived values and the check sections N0–N8 there); positions
/// are checked within 0.05 m, path lengths within ±0.05 (a navmesh is never compared bit for bit):
///
///   N0 two storey regions, two thresholds, two links, link connection radius 0.6; right after the first Ready the map
///      is not empty: Closest((97, 0, −1)) = (97, 0, −1);
///   N1 each threshold is welded on both sides (two edge connections each);
///   N2 the six closest-point probes, plus one probe 0.05 m inside every wall face: it lands 0.25 m (the agent radius)
///      off that face — the largest deviation is logged as the edge error;
///   N3 both ends of every link lie within the link connection radius of the mesh; the armchair access point is 0.10
///      off the mesh and the last straight piece to it crosses no wall;
///   N4 P1 through the door threshold T0's neck (8.262); N5 P2 up the stairs (19.411, one link point, owner 65536) and back;
///   N6 stairs off → P3 over the lift (14.215, owner 131200, entry (105.2, 0, 3.2)); N7 a lock on r-b closes T0, the
///      avatar's own room is never closed; N7b an unchanged lock or link state changes nothing and keeps Ready;
///   N8 Free() releases the map (the active map count is back to where it was after two physics frames);
///   N14 the clamp on a sloped one-polygon mesh with the avatar above its plane (final review E2, I-1, <see cref="SlopeAsync"/>).
///   N16 the bake does not depend on where the location stands (user report 2026-12-19, <see cref="FarBakeSection"/>):
///      a storey is baked around its rounded floor centre; the same source moved by (−1900, −600) bakes the same
///      polygons at the same (moved) vertices; a storey whose floor is fully covered is a failed bake (it throws).
///
/// Task 4 then builds the same scene as a world through <see cref="WorldBuilder"/> (<c>fixtures/nav/</c>, goto "Navhaus")
/// and lets the real residency path bake it (the check never requests a bake itself):
///
///   N9  the swapped navigation: two measured furniture outlines (± 0.01; the rug has none), the Task 1 fingerprint, P1 8.262 again;
///   N10 an unchanged DeriveStands bakes nothing; the armchair moved 0.5 m → a new map, the old one freed;
///   N11 a bake in flight while the detail unmounts → no navigation, no subscription, active maps back to the start;
///   N17 three equal pieces of furniture with a real GLB → one outline, computed on a worker from the triangles the parse
///       worker read; the old map stands until it is there; each outline covers what the engine's own triangles give;
///   N18 a model another layer loaded first without its triangles still gets them from a worker, whether it is loaded
///       already or on its way; triangles that cannot be read leave the model visible;
///   N12 a lock on r-b keeps NavFor in its frame, closes T0, survives a rebake (T0 of the new map off), unlock opens it;
///   N13 no MapChanged subscription before the first bake or once nothing is pending, the first map swapped on its
///       first MapChanged, StopResidency during a bake unsubscribes and leaves no map.
///
/// Task 6 lets the avatar walk on it (<see cref="AvatarAsync"/>): A0 the ground click, A1 a click walk through the door T0,
/// A2/A2b the furniture clamp, A3 a click into furniture, A4 a lock refuses the click, A5/A5b the stair link ride (accepted /
/// refused), A5c/A5d keys and clicks held during the ride / a walk ended during the request adopts no room, A6 a prop action owns the avatar, A7 keys at 60 Hz through T1 over the plot edge, A8 a click behind the
/// building: the walk order to T1's outer point, then the straight walk with its gates, which stalls at the armchair (review
/// E3 Task 10, I-2; the second-failure end of an order walk is covered by OrderWalkTests). Since plan E3 Task 10
/// every click walk on the navigation is the avatar's local walk order (P1 and P2 are its plans, with the same lengths).
/// </summary>
public static class NavCheck
{
    private const double Tol = 0.05;
    private const int MaxReadyFrames = 120;
    private const ulong Stairs = 65536, Lift = 131200;
    private const double P1Len = 8.262258, P2Len = 19.411350, P3Len = 14.214910;
    private static readonly Vec3 Start = new(97, 0, -1), P1End = new(103, 0, -1), Loft = new(104, 3, 2);

    // The three measured furniture boxes of the README table (world metres).
    private static readonly NavProp[] Boxes =
    {
        NavProp.Box(0, new Vec3(96.6, 0, -2.4), new Vec3(97.4, 0.9, -1.6)),     // armchair
        NavProp.Box(0, new Vec3(103.3, 0, 0.5), new Vec3(104.7, 0.5, 2.5)),     // bed
        NavProp.Box(0, new Vec3(96, 0, 1.25), new Vec3(98, 0.02, 2.75)),        // rug (no obstacle: 0.02 ≤ climb)
    };

    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        var dir = Path.Combine(fixtures, "nav");
        ScenePayload scene;
        using (var doc = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(dir, "scene_loc-nav.json"))))
            scene = ScenePayload.Parse(doc.RootElement);
        var frame = new TileFrame(new Vec3(100, 0, 0), 0);
        var p = NavBakeParams.Current;
        var src = NavSource.Build(scene, frame, PlaceInventory.Compose(scene, frame, null, null), Boxes, true, p);

        // An earlier check's world may have released its location maps in its last frame; the server counts them until
        // its next sync, so the baseline is taken two physics frames later.
        await PhysicsFrames(host, 2);
        int mapsBefore = NavigationServer3D.GetProcessInfo(NavigationServer3D.ProcessInfo.ActiveMaps);

        var storeys = await NavBake.BakeStoreysAsync(src, p, (_, _) => 0);
        var nav = LocationNav.Create(src, storeys, p);
        bool freed = false;
        try
        {
            Expect("N0 not ready before the first iteration", !nav.Ready && nav.ChangedAtIteration == 0, $"{nav.ChangedAtIteration}");
            await AwaitReady(host, nav, "N0");

            // ---- N0 the map ----
            Eq("N0 storey regions", nav.Storeys.Count, 2);
            Eq("N0 thresholds", nav.Thresholds.Count, 2);
            Eq("N0 links", nav.Links.Count, 2);
            Eq("N0 one more active map", NavigationServer3D.GetProcessInfo(NavigationServer3D.ProcessInfo.ActiveMaps), mapsBefore + 1);
            Expect("N0 fingerprint", nav.Fingerprint == src.Fingerprint, nav.Fingerprint);
            Near("N0 link connection radius", NavigationServer3D.MapGetLinkConnectionRadius(nav.Map), 0.6, 1e-6);
            NearV("N0 closest on the first ready map", nav.Closest(Start), Start);

            // ---- N1 thresholds welded ----
            Eq("N1 T0 connections (r-a, r-b)", NavigationServer3D.RegionGetConnectionsCount(nav.Thresholds[0]), 2);
            Eq("N1 T1 connections (r-a, yard)", NavigationServer3D.RegionGetConnectionsCount(nav.Thresholds[1]), 2);

            // ---- N2 probes ----
            NearV("N2 in W5 → r-b", nav.Closest(new Vec3(100.05, 0, 0)), new Vec3(100.35, 0, 0));
            NearV("N2 armchair edge", nav.Closest(new Vec3(97, 0, -1.5)), new Vec3(97, 0, -1.35));
            NearV("N2 on the rug", nav.Closest(new Vec3(97, 0, 2)), new Vec3(97, 0, 2));
            NearV("N2 in the door", nav.Closest(new Vec3(100, 0, 2)), new Vec3(100, 0, 2));
            NearV("N2 in the yard", nav.Closest(new Vec3(97, 0, -5.5)), new Vec3(97, 0, -5.5));
            NearV("N2 beyond the yard", nav.Closest(new Vec3(97, 0, -7.2)), new Vec3(97, 0, -7.05));
            double edgeError = 0;
            foreach (var (w, c, off, along, err) in WallErrors(nav))
            {
                edgeError = Math.Max(edgeError, err);
                Expect($"N2 wall {w.Name} probe lands r off the face", err <= Tol && Math.Abs(along) <= Tol && Math.Abs(c.Y - w.Probe.Y) <= Tol,
                       $"closest {Fmt(c)}, off the face {off:0.####}");
            }
            GD.Print($"[check-nav] edge_error max={edgeError:0.####}");

            // ---- N3 links on the mesh, armchair access ----
            foreach (var (owner, rid) in nav.Links)
            {
                var a = V(NavigationServer3D.LinkGetStartPosition(rid));
                var b = V(NavigationServer3D.LinkGetEndPosition(rid));
                Expect($"N3 link {owner} start on the mesh", Dist(a, nav.Closest(a)) <= 0.6, $"{Fmt(a)} → {Fmt(nav.Closest(a))}");
                Expect($"N3 link {owner} end on the mesh", Dist(b, nav.Closest(b)) <= 0.6, $"{Fmt(b)} → {Fmt(nav.Closest(b))}");
            }
            var access = new Vec3(97, 0, -1.45);
            var onMesh = nav.Closest(access);
            double gap = Dist(access, onMesh);
            Expect("N3 armchair access gap 0.10 ≤ 0.4", Math.Abs(gap - 0.10) <= Tol && gap <= 0.4, $"{gap:0.####} from {Fmt(onMesh)}");
            var walls = Collide.WallSegments(scene, 0, new P2(100, 0));
            Expect("N3 last piece crosses no wall", !walls.Any(s => Crosses(onMesh.X, onMesh.Z, access.X, access.Z, s)), Fmt(onMesh));

            var (p1, p2, p3) = await PathSectionsAsync(host, nav);

            // ---- N8 free ----
            nav.Free();
            freed = true;
            for (int i = 0; i < 2; i++) await host.ToSignal(host.GetTree(), SceneTree.SignalName.PhysicsFrame);
            int mapsAfter = NavigationServer3D.GetProcessInfo(NavigationServer3D.ProcessInfo.ActiveMaps);
            Eq("N8 active maps back", mapsAfter, mapsBefore);

            var slopePart = await SlopeAsync(host);
            var farPart = FarBakeSection(scene, p);
            var worldPart = await WorldAsync(host, fixtures);
            var avatarPart = await AvatarAsync(host, fixtures);
            var footprintPart = await NavFootprintCheck.RunAsync(host, fixtures);
            return $"nav regions={nav.Storeys.Count} thresholds={nav.Thresholds.Count} links={nav.Links.Count} p1={p1.Length:0.###} "
                   + $"p2={p2.Length:0.###} p3={p3.Length:0.###} edge_error={edgeError:0.###} maps={mapsAfter}; {slopePart}; {farPart}; {worldPart}; {avatarPart}; {footprintPart}";
        }
        finally
        {
            if (!freed) nav.Free();
        }
    }

    /// <summary>
    /// N16 (user report 2026-12-19: the pawnshop at x ≈ −1784, yaw 176.3°, baked no polygon — Godot's 2D baker works in
    /// float32, about 0.1 mm there, and its convex partition refused the nearly coincident edges of a planter at the plot's
    /// edge; the same source baked fine around the origin at every yaw).
    ///   N16a the bake origin of a hand floor [(−1790.4, −575.6) … (−1779.2, −566.1)]: centre (−1784.8, −570.85) rounded
    ///        to whole metres = (−1785, −571);
    ///   N16b the nav world (frame (100, 0), the three boxes) and the same source moved by (−1900, −600) — frame
    ///        (−1800, −600), boxes moved alike — bake per storey the same polygon count, and every vertex moved back lies
    ///        within 2.5e-4 m of the near one (float32 at 1900 m is 1.2e-4 per step; the bake input around the rounded
    ///        origin is the same in both);
    ///   N16c a box over the whole of storey 0 ([−1000, 1000]², 0…2.5 m) leaves storey 0 with floors and no polygon: the
    ///        bake throws "storey level 0: the bake produced no walkable polygon" instead of handing on an empty storey.
    /// </summary>
    private static string FarBakeSection(ScenePayload scene, NavBakeParams p)
    {
        var hand = new NavStoreySource(0, 0, false, Array.Empty<P2[]>(),
            new[] { new NavFloor(new[] { new P2(-1790.4, -575.6), new P2(-1779.2, -575.6), new P2(-1779.2, -566.1), new P2(-1790.4, -566.1) },
                                 Array.Empty<P2[]>()) },
            Array.Empty<NavObstacle>());
        var origin = NavBake.OriginOf(hand);
        Near("N16a origin x", origin.X, -1785, 0);
        Near("N16a origin z", origin.Z, -571, 0);

        const double dx = -1900, dz = -600;
        var nearFrame = new TileFrame(new Vec3(100, 0, 0), 0);
        var farFrame = new TileFrame(new Vec3(100 + dx, 0, dz), 0);
        var farBoxes = Boxes.Select(b => b with { Outline = b.Outline.Select(q => new P2(q.X + dx, q.Z + dz)).ToArray() }).ToArray();
        var near = NavBake.BakeStoreys(NavSource.Build(scene, nearFrame, PlaceInventory.Compose(scene, nearFrame, null, null), Boxes, true, p), p, null, out _);
        var far = NavBake.BakeStoreys(NavSource.Build(scene, farFrame, PlaceInventory.Compose(scene, farFrame, null, null), farBoxes, true, p), p, null, out _);
        Eq("N16b storeys", far.Length, near.Length);
        double worst = 0;
        for (int i = 0; i < near.Length; i++)
        {
            Eq($"N16b storey {i} polygons", far[i].GetPolygonCount(), near[i].GetPolygonCount());
            var nv = near[i].GetVertices();
            var fv = far[i].GetVertices();
            Eq($"N16b storey {i} vertices", fv.Length, nv.Length);
            for (int k = 0; k < nv.Length; k++)
                worst = Math.Max(worst, Math.Max(Math.Abs(fv[k].X - dx - nv[k].X), Math.Abs(fv[k].Z - dz - nv[k].Z)));
        }
        Expect("N16b moved vertices", worst <= 2.5e-4, $"largest deviation {worst:0.#######} m");

        var cover = Boxes.Append(NavProp.Box(0, new Vec3(-1000, 0, -1000), new Vec3(1000, 2.5, 1000))).ToArray();
        string? refused = null;
        try { NavBake.BakeStoreys(NavSource.Build(scene, nearFrame, PlaceInventory.Compose(scene, nearFrame, null, null), cover, true, p), p, null, out _); }
        catch (InvalidOperationException e) { refused = e.Message; }
        Expect("N16c covered storey refused", refused == "storey level 0: the bake produced no walkable polygon", refused ?? "no exception");
        return $"far N16 polygons={string.Join("/", near.Select(m => m.GetPolygonCount()))} moved_max={worst:0.#######}";
    }

    /// <summary>
    /// N4–N7b on a ready map of the nav world (shared by <c>--check nav</c> and <c>--check navcompare</c>); throws at the
    /// first failed expectation and leaves the map with the stairs on and no lock.
    /// </summary>
    private static async Task<(NavPath P1, NavPath P2, NavPath P3)> PathSectionsAsync(Node host, LocationNav nav)
    {
        // ---- N4 P1 ----
        var p1 = nav.Query(Start, P1End);
        Near("N4 P1 length", p1.Length, P1Len, Tol);
        Expect("N4 P1 through T0's neck corners", Has(p1, new Vec3(99.9, 0, 1.8)) && Has(p1, new Vec3(100.1, 0, 1.8)), Pts(p1));
        Expect("N4 P1 no link", p1.Owners.All(o => o == 0), Pts(p1));

        // ---- N5 P2 and back ----
        var p2 = nav.Query(Start, Loft);
        Near("N5 P2 length", p2.Length, P2Len, Tol);
        Expect("N5 P2 one link point, the stairs", p2.Owners.Count(o => o != 0) == 1 && p2.Owners.Single(o => o != 0) == Stairs, Pts(p2));
        NearV("N5 P2 ends in the loft", p2.Points[^1], Loft);
        var back = nav.Query(Loft, Start);
        Near("N5 way back length", back.Length, P2Len, Tol);
        Expect("N5 way back over the stairs", back.Owners.Count(o => o != 0) == 1 && back.Owners.Single(o => o != 0) == Stairs, Pts(back));

        // ---- N6 stairs off → the lift ----
        Expect("N6 stairs off changes the map", nav.SetLinkEnabled(Stairs, false), "");
        await AwaitReady(host, nav, "N6 off");
        var p3 = nav.Query(Start, Loft);
        Near("N6 P3 length", p3.Length, P3Len, Tol);
        Expect("N6 P3 over the lift", p3.Owners.Count(o => o != 0) == 1 && p3.Owners.Single(o => o != 0) == Lift, Pts(p3));
        int entry = p3.Owners.ToList().FindIndex(o => o == Lift);
        NearV("N6 lift entry point", p3.Points[entry], new Vec3(105.2, 0.0, 3.2));
        Expect("N6 stairs on again", nav.SetLinkEnabled(Stairs, true), "");
        await AwaitReady(host, nav, "N6 on");

        // ---- N7 locks ----
        var lockB = new Dictionary<string, string> { ["r-b"] = "" };
        Expect("N7 lock r-b from r-a closes T0", nav.ApplyLocks(lockB, "r-a"), "");
        await AwaitReady(host, nav, "N7 locked");
        Expect("N7 T0 off, T1 on", !NavigationServer3D.RegionGetEnabled(nav.Thresholds[0]) && NavigationServer3D.RegionGetEnabled(nav.Thresholds[1]), $"T0 {NavigationServer3D.RegionGetEnabled(nav.Thresholds[0])} T1 {NavigationServer3D.RegionGetEnabled(nav.Thresholds[1])} ");
        var locked = nav.Query(Start, P1End);
        Expect("N7 P1 ends ≥ 0.5 short of the target", locked.Points.Count == 0 || Dist(locked.Points[^1], P1End) >= 0.5, Pts(locked));
        Expect("N7 unlock opens T0", nav.ApplyLocks(null, "r-a"), "");
        await AwaitReady(host, nav, "N7 unlocked");
        Near("N7 P1 length again", nav.Query(Start, P1End).Length, P1Len, Tol);
        Expect("N7 own room stays open", !nav.ApplyLocks(lockB, "r-b") && NavigationServer3D.RegionGetEnabled(nav.Thresholds[0]), "");
        // Lock and unlock within one frame (the server's getters still answer the old state): both are changes,
        // and the region ends up on.
        Expect("N7 lock + unlock in one frame", nav.ApplyLocks(lockB, "r-a") && nav.ApplyLocks(null, "r-a"), "");
        await AwaitReady(host, nav, "N7 lock + unlock");
        Expect("N7 T0 on after lock + unlock", NavigationServer3D.RegionGetEnabled(nav.Thresholds[0]), "");
        Near("N7 P1 length after lock + unlock", nav.Query(Start, P1End).Length, P1Len, Tol);

        // ---- N7b no change, no wait ----
        nav.ApplyLocks(null, "r-a");
        ulong changedAt = nav.ChangedAtIteration;
        Expect("N7b same locks twice → false", !nav.ApplyLocks(null, "r-a"), "");
        Expect("N7b ChangedAtIteration kept, Ready stays", nav.ChangedAtIteration == changedAt && nav.Ready, $"{nav.ChangedAtIteration} vs {changedAt}");
        Expect("N7b enabled link on again → false", !nav.SetLinkEnabled(Stairs, true) && nav.Ready, "");
        return (p1, p2, p3);
    }

    /// <summary>N2 wall probes: the closest point, its offset from the face, its drift along it, |offset − r|.</summary>
    private static IEnumerable<(WallProbe W, Vec3 C, double Off, double Along, double Err)> WallErrors(LocationNav nav)
    {
        foreach (var w in WallProbes)
        {
            var c = nav.Closest(w.Probe);
            double off = w.Axis == 'x' ? (c.X - w.Face) * w.Inward : (c.Z - w.Face) * w.Inward;
            double along = w.Axis == 'x' ? c.Z - w.Probe.Z : c.X - w.Probe.X;
            yield return (w, c, off, along, Math.Abs(off - 0.25));
        }
    }

// ---- navcompare: the bake measured (plan E2 Task 5, decision 9) --------------------------------------------

    /// <summary>
    /// <c>--check navcompare</c> (never part of the full <c>--check</c>; plan E2 Task 5 measured the polygon bake against the
    /// voxel bake with it, docs/superpowers/measurements/2026-11-25-client-ausfuehrung-e2-navmesh.md, and it stays as the
    /// measurement of the winner for E7): per fixture the median of five SYNCHRONOUS bakes — the time inside Godot's bake
    /// calls only, never "request to callback" of the async bake, whose callback arrives with the server sync on the main
    /// thread (review W7) — the polygon count over all storeys, the largest N2 wall-probe edge error and N4–N7 passed (nav
    /// world only), and the connection count of the first threshold region on the ready map. The other fixtures are
    /// placed at (0, 0, 0), yaw 0, without furniture boxes: they are time and polygon probes, not path evidence. One line
    /// per fixture: <c>[navcompare] fixture=… mode=polygon ms=… polys=… edge_err=… paths=ok|fail thresholds_welded=…</c>.
    /// </summary>
    public static async Task<string> RunCompareAsync(Node3D host, string fixtures)
    {
        var rows = new (string Fixture, string File, TileFrame Frame, NavProp[] Boxes)[]
        {
            ("nav", "nav/scene_loc-nav.json", new TileFrame(new Vec3(100, 0, 0), 0), Boxes),
            ("walk", "walk/scene_loc-hall.json", new TileFrame(new Vec3(0, 0, 0), 0), Array.Empty<NavProp>()),
            ("embody", "embody/scene_loc-hall.json", new TileFrame(new Vec3(0, 0, 0), 0), Array.Empty<NavProp>()),
            ("storeys", "storeys/scene_loc-tower.json", new TileFrame(new Vec3(0, 0, 0), 0), Array.Empty<NavProp>()),
        };
        var p = NavBakeParams.Current;
        double total = 0;
        string edgeNav = "-", pathsNav = "-";
        foreach (var (name, path, frame, boxes) in rows)
        {
            ScenePayload scene;
            using (var doc = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(fixtures, path))))
                scene = ScenePayload.Parse(doc.RootElement);
            var src = NavSource.Build(scene, frame, PlaceInventory.Compose(scene, frame, null, null), boxes, true, p);
            var times = new double[5];
            NavigationMesh[] meshes = Array.Empty<NavigationMesh>();
            for (int i = 0; i < times.Length; i++) meshes = NavBake.BakeStoreys(src, p, null, out times[i]);
            Array.Sort(times);
            double ms = times[times.Length / 2];
            total += ms;
            int polys = meshes.Sum(m => m.GetPolygonCount());

            var nav = LocationNav.Create(src, meshes, p);
            try
            {
                await AwaitReady(host, nav, $"navcompare {name}");
                int welded = nav.Thresholds.Count == 0 ? 0
                    : NavigationServer3D.RegionGetConnectionsCount(nav.Thresholds[nav.Thresholds.Keys.Min()]);
                string edge = "-", paths = "-";
                if (name == "nav")
                {
                    edge = WallErrors(nav).Max(e => e.Err).ToString("0.####", System.Globalization.CultureInfo.InvariantCulture);
                    try
                    {
                        await PathSectionsAsync(host, nav);
                        paths = "ok";
                    }
                    catch (InvalidOperationException e)
                    {
                        paths = "fail";
                        GD.Print($"[navcompare] fixture={name} paths failed: {e.Message}");
                    }
                    (edgeNav, pathsNav) = (edge, paths);
                }
                GD.Print(FormattableString.Invariant(
                    $"[navcompare] fixture={name} mode=polygon ms={ms:0.###} polys={polys} edge_err={edge} paths={paths} thresholds_welded={welded}"));
            }
            finally
            {
                nav.Free();
            }
        }
        await PhysicsFrames(host, 2);
        return FormattableString.Invariant($"navcompare fixtures={rows.Length} ms_total={total:0.###} edge_err={edgeNav} paths={pathsNav}");
    }

    // ---- N9–N13: the bake on the real mount path (Task 4) ------------------------------------------------------

    /// <summary>
    /// The nav world built through <see cref="WorldBuilder"/> (as <c>WalkCheck</c> does): the slot turns near on the real
    /// residency path, which is where the bake is requested — the check never calls <c>RequestNavBake</c> itself. Every
    /// expected number is the hand derivation of native/fixtures/README.md, section "Nav world" (N9–N13 there).
    /// </summary>
    private static async Task<string> WorldAsync(Node3D host, string fixtures)
    {
        var dir = Path.Combine(fixtures, "nav");
        var source = new FixtureSource(dir, fixtures);
        var world = new Node3D { Name = "NavWorld" };
        host.AddChild(world);
        // N17: a large outline waits for the check's word before it goes to the worker.
        var held = new List<Task<PropFootprint.Result?>>();
        var builder = new WorldBuilder(source, line => GD.Print("[check-nav] " + line), strict: true)
        {
            Outlines = new PropOutlines(work => { var t = new Task<PropFootprint.Result?>(work); held.Add(t); return t; }),
        };
        int mapsBefore = ActiveMaps();
        try
        {
            // ---- N13 (first half) no subscription before the first bake ----
            Expect("N13 not subscribed to MapChanged before the first bake", !builder.NavMapChangedSubscribed, "");
            await builder.BuildAsync(world, "Navhaus");
            var slot = builder.Slots["loc-nav"];
            Expect("N9 the slot is near after the build", slot.Ring == Ring.Near, $"{slot.Ring}");
            slot.Fade.Snap(1);
            var nav = await AwaitNav(host, builder, slot, null, "N9");
            Eq("N13 swapped on the first MapChanged of the new map", builder.NavArmCalls, 1);
            Expect("N13 unsubscribed once no map is pending", !builder.NavMapChangedSubscribed, "");

            // ---- N9 the baked navigation of the mount ----
            // The footprints: one rectangle each for the armchair and the bed (their band parts y 0.25…0.9 / 0.25…0.5), none
            // for the rug (its top 0.02 is below the band) — README "Nav world", N9.
            var boxes = builder.NavProps(slot);
            Eq("N9 two furniture outlines", boxes.Count, 2);
            foreach (var (want, top) in new[] { (Boxes[0], 0.9), (Boxes[1], 0.5) })
                Expect($"N9 outline {OutlineText(want)} measured",
                       boxes.Any(b => b.Level == want.Level && SameBounds(b.Outline, want.Outline, 0.01)
                                      && Math.Abs(b.BottomY - 0.25) <= 0.01 && Math.Abs(b.TopY - top) <= 0.01),
                       string.Join(" ", boxes.Select(OutlineText)));
            var scene = slot.Scene!;
            var frame = new TileFrame(new Vec3(100, 0, 0), 0);
            var p = NavBakeParams.Current;
            // The same boxes = the measured ones: they match the table within 0.01 but are float measurements, and the
            // fingerprint hashes the exact numbers ("R" format).
            var src = NavSource.Build(scene, frame, PlaceInventory.Compose(scene, frame, null, null), boxes, true, p);
            Expect("N9 fingerprint = the Task 1 source with the same boxes", nav.Fingerprint == src.Fingerprint,
                   $"{nav.Fingerprint} vs {src.Fingerprint}");
            Near("N9 P1 over NavFor", nav.Query(Start, P1End).Length, P1Len, Tol);

            // ---- N10 unchanged → same map; the armchair moved → a new map, the old one freed ----
            var map0 = nav.Map;
            builder.DeriveStands(slot);
            Expect("N10 unchanged source → nothing baked, nothing pending", !builder.NavBaking(slot) && !builder.NavMapChangedSubscribed, "");
            await PhysicsFrames(host, 3);
            Expect("N10 unchanged source → the same map", builder.NavFor(slot)?.Map == map0, "");
            var chair = Armchair(slot);
            int mapsMid = ActiveMaps();
            chair.Node!.Position += new Vector3(0.5f, 0, 0);
            builder.DeriveStands(slot);
            var moved = builder.NavProps(slot).Where(b => b.TopY > 0.8).ToList();
            Expect("N10 the armchair outline moved by 0.5", moved.Count == 1 && Math.Abs(moved[0].Outline.Min(q => q.X) - 97.1) <= 0.01
                                                                      && Math.Abs(moved[0].Outline.Max(q => q.X) - 97.9) <= 0.01,
                   string.Join(" ", moved.Select(OutlineText)));
            var nav2 = await AwaitNav(host, builder, slot, map0, "N10");
            Expect("N10 a new fingerprint", nav2.Fingerprint != nav.Fingerprint, "");
            await PhysicsFrames(host, 2);
            Eq("N10 the old map freed (active maps unchanged)", ActiveMaps(), mapsMid);

            // ---- N12 locks survive a rebake ----
            var lockB = new LockState(new Dictionary<string, string> { ["r-b"] = "" }, "loc-nav", new Dictionary<string, string>(), "r-a");
            builder.SetLocks(lockB);
            Expect("N12 NavFor keeps the same map in the frame of SetLocks", ReferenceEquals(builder.NavFor(slot), nav2), "");
            await AwaitReady(host, nav2, "N12 locked");
            Expect("N12 T0 off", !NavigationServer3D.RegionGetEnabled(nav2.Thresholds[0]), "");
            chair.Node!.Position -= new Vector3(0.5f, 0, 0);
            builder.DeriveStands(slot);
            var nav3 = await AwaitNav(host, builder, slot, nav2.Map, "N12 rebake");
            Expect("N12 the rebake is the first source again (cache)", nav3.Fingerprint == src.Fingerprint, "");
            Expect("N12 T0 of the new map still off", !NavigationServer3D.RegionGetEnabled(nav3.Thresholds[0])
                   && NavigationServer3D.RegionGetEnabled(nav3.Thresholds[1]), "");
            var locked = nav3.Query(Start, P1End);
            Expect("N12 P1 ends ≥ 0.5 short of the target", locked.Points.Count == 0 || Dist(locked.Points[^1], P1End) >= 0.5, Pts(locked));
            builder.SetLocks(LockState.None);
            await AwaitReady(host, nav3, "N12 unlocked");
            Expect("N12 no lock → T0 on", NavigationServer3D.RegionGetEnabled(nav3.Thresholds[0]), "");
            Near("N12 P1 again", nav3.Query(Start, P1End).Length, P1Len, Tol);

            // ---- N15 blocker boxes touching the slot outline AABB [94..106]×[-7..4] join NavProps and trigger a rebake ----
            // N15b barriers: yard-tape-in (inside_places true) joins as its raw polygon, yard-tape-out (inside_places false)
            // does not. N15c walk_bounds z ≥ -6.5: its south edge meets the outline AABB grown by 1.2 → one outside band.
            source.TerrainFile = "terrain_blockers.json";
            var blockerGround = await AnimaNative.Ground.GroundSurfaces.LoadAsync(source, builder.Height!, 100, 0, _ => { }, water: false);
            builder.ReplaceGround(blockerGround);
            var propsWithBlockers = builder.NavProps(slot);
            Eq("N15 furniture 2 + yard-crate + yard-tape-in + one walk_bounds band (far-crate, yard-tape-out excluded)", propsWithBlockers.Count, 5);
            var yardCrate = propsWithBlockers[2];
            Expect("N15 yard-crate level 0 band [0, 3] and world corners [96.5..97.5]×[-6..-5]",
                   yardCrate.Level == 0 && Math.Abs(yardCrate.BottomY) <= 1e-9 && Math.Abs(yardCrate.TopY - 3.0) <= 1e-9
                   && SameBounds(yardCrate.Outline, new[] { new P2(96.5, -6), new P2(97.5, -6), new P2(97.5, -5), new P2(96.5, -5) }, 1e-6),
                   OutlineText(yardCrate));
            var tapeIn = propsWithBlockers[3];
            Expect("N15b yard-tape-in (inside_places) level 0 band [0, 3] and raw polygon [101.5..102.5]×[-6..-5]",
                   tapeIn.Level == 0 && Math.Abs(tapeIn.BottomY) <= 1e-9 && Math.Abs(tapeIn.TopY - 3.0) <= 1e-9
                   && SameBounds(tapeIn.Outline, new[] { new P2(101.5, -6), new P2(102.5, -6), new P2(102.5, -5), new P2(101.5, -5) }, 1e-9),
                   OutlineText(tapeIn));
            Expect("N15b yard-tape-out (no inside_places) is no NavProp",
                   !propsWithBlockers.Any(b => SameBounds(b.Outline, new[] { new P2(103.5, -6), new P2(104.5, -5) }, 1e-6)),
                   string.Join(" ", propsWithBlockers.Select(OutlineText)));
            var band = propsWithBlockers[4];
            Expect("N15c walk_bounds band: level 0, top edge z = -6.5, reaching past [92.8..107.2] and below -8.2",
                   band.Level == 0 && Math.Abs(band.Outline.Max(q => q.Z) + 6.5) <= 1e-9 && band.Outline.Min(q => q.Z) <= -8.2
                   && band.Outline.Min(q => q.X) <= 92.8 && band.Outline.Max(q => q.X) >= 107.2,
                   OutlineText(band));
            var navBlock = await AwaitNav(host, builder, slot, nav3.Map, "N15 blockers");
            Expect("N15 fingerprint changed with blocker NavProp", navBlock.Fingerprint != nav3.Fingerprint, navBlock.Fingerprint);
            double cratePush = Dist(new Vec3(97, 0, -5.5), navBlock.Closest(new Vec3(97, 0, -5.5)));
            Near("N15 yard-crate carved out of yard navmesh (0.5 + r 0.25 = 0.75)", cratePush, 0.75, Tol);
            double tapeInPush = Dist(new Vec3(102, 0, -5.5), navBlock.Closest(new Vec3(102, 0, -5.5)));
            Near("N15b yard-tape-in carved out of yard navmesh (0.5 + r 0.25 = 0.75)", tapeInPush, 0.75, Tol);
            double tapeOutPush = Dist(new Vec3(104, 0, -5.5), navBlock.Closest(new Vec3(104, 0, -5.5)));
            Near("N15b yard-tape-out leaves the yard navmesh (0)", tapeOutPush, 0, Tol);
            var boundsProbe = navBlock.Closest(new Vec3(99, 0, -7.0));
            NearV("N15c beyond walk_bounds: (99, -7.0) → (99, -6.25) (edge -6.5 + r 0.25)", boundsProbe, new Vec3(99, 0, -6.25));
            source.TerrainFile = "terrain.json";
            var origGround = await AnimaNative.Ground.GroundSurfaces.LoadAsync(source, builder.Height!, 100, 0, _ => { }, water: false);
            builder.ReplaceGround(origGround);
            var navRestored = await AwaitNav(host, builder, slot, navBlock.Map, "N15 restore");
            Expect("N15 restored ground hits original fingerprint", navRestored.Fingerprint == src.Fingerprint && builder.NavProps(slot).Count == 2, "");
            await PhysicsFrames(host, 2);
            Eq("N15 active maps unchanged after ground swap round-trip", ActiveMaps(), mapsMid);

            // ---- N17 real models: one outline per model, on a worker ----
            var navModels = await ModelOutlinesAsync(host, builder, slot, navRestored, held);
            Expect("N17 the stand-in box again → the original fingerprint", navModels.Fingerprint == src.Fingerprint, "");
            await PhysicsFrames(host, 2);
            Eq("N17 active maps unchanged", ActiveMaps(), mapsMid);
            await LateFacesAsync(source);

            // ---- N11 a bake in flight while the detail unmounts (the residency way down) ----
            // The way down is queued first (the driver steps in a continuation), then the armchair moves and a bake starts
            // while the slot is still near; the unmount runs before that bake's result arrives.
            int dropped = builder.NavBakesDropped;
            builder.SetOpen("loc-nav", false);
            using (var away = StreamMap(dir, avatar: false))
            {
                builder.SetStreamView(away.RootElement, new[] { (400.0, 0.0) });
                builder.TickStreamRings();
                Expect("N11 still near in the frame of the request", slot.Ring == Ring.Near, $"{slot.Ring}");
                chair.Node!.Position += new Vector3(0.25f, 0, 0);
                builder.DeriveStands(slot);
                Expect("N11 a bake is running", builder.NavBaking(slot), "");
                await builder.WhenResidencyIdle();
            }
            Expect("N11 the slot went far", slot.Ring == Ring.Far, $"{slot.Ring}");
            await PhysicsFrames(host, 60);
            Expect("N11 no navigation after the unmount", slot.Nav is null && builder.NavFor(slot) is null && !builder.NavBaking(slot), "");
            Expect("N11 unsubscribed", !builder.NavMapChangedSubscribed, "");
            Eq("N11 the running bake's result was dropped", builder.NavBakesDropped, dropped + 1);
            Eq("N11 active maps back to the start", ActiveMaps(), mapsBefore);

            // ---- N13 (second half) StopResidency during a running bake ----
            using (var home = StreamMap(dir, avatar: true))
            {
                builder.SetStreamView(home.RootElement, new[] { (97.0, -1.0) });
                builder.TickStreamRings();
                await builder.WhenResidencyIdle();
            }
            Expect("N13 the slot is near again", slot.Ring == Ring.Near, $"{slot.Ring}");
            var chair2 = Armchair(slot);
            chair2.Node!.Position += new Vector3(0.35f, 0, 0);
            builder.DeriveStands(slot);
            Expect("N13 a bake is running", builder.NavBaking(slot), "");
            builder.StopResidency();
            Expect("N13 StopResidency unsubscribes and drops the navigation", !builder.NavMapChangedSubscribed && slot.Nav is null, "");
            await PhysicsFrames(host, 60);
            Expect("N13 the stopped bake left nothing", !builder.NavMapChangedSubscribed && builder.NavFor(slot) is null, "");
            Eq("N13 the running bake's result was dropped", builder.NavBakesDropped, dropped + 2);
            Eq("N13 active maps back to the start", ActiveMaps(), mapsBefore);

            return $"world arms={builder.NavArmCalls} maps={ActiveMaps()}";
        }
        finally
        {
            builder.StopResidency();
            builder.Models?.FreeAll();
            world.QueueFree();
        }
    }

    /// <summary>
    /// N17: the armchair's box becomes a real GLB (0.9 m high) and two more stand beside it, turned by 90° and 37°. Hand
    /// derivation: native/fixtures/README.md, section "Nav world". Returns the navigation after the box is back.
    /// </summary>
    private static async Task<LocationNav> ModelOutlinesAsync(Node3D host, WorldBuilder builder, LocationSlot slot, LocationNav nav,
                                                                List<Task<PropFootprint.Result?>> held)
    {
        const string url = "/assets/props/broadleaf/model.glb?tier=low";
        var chair = Armchair(slot);
        var box = chair.Node!;
        var parent = (Node3D)box.GetParent();
        var template = await builder.Models!.GetAsync(url, faces: true) ?? throw new InvalidOperationException("nav N17: no model");
        parent.RemoveChild(box);
        var stands = new[] { (Dx: 0f, Dz: 0f, Yaw: 0f), (Dx: -1.5f, Dz: 0f, Yaw: 90f), (Dx: 0f, Dz: 4.5f, Yaw: 37f) };
        var recs = new List<PlacedModel>();
        foreach (var (dx, dz, yaw) in stands)
        {
            var node = ModelPlacement.Place(ModelCache.Instance(template), chair.Spec);
            node.Position += new Vector3(dx, 0, dz);
            node.GetNode<Node3D>("Yaw").Transform = new Transform3D(new Basis(Vector3.Up, Mathf.DegToRad(yaw)), Vector3.Zero);
            parent.AddChild(node);
            if (recs.Count == 0) chair.Node = node;
            else slot.Placements.Add(new PlacedModel { Spec = chair.Spec, Parent = parent, Node = node });
            recs.Add(recs.Count == 0 ? chair : slot.Placements[^1]);
        }
        builder.DeriveStands(slot);
        Eq("N17 three equal models → one computation, on the worker", held.Count, 1);
        var footprints = slot.NavFootprints.Where(f => ReferenceEquals(f.Spec, chair.Spec)).ToList();
        Eq("N17 three placements measured", footprints.Count, 3);
        Expect("N17 the triangles come from the parse worker, none read back from the engine",
               slot.OwnFaces.Count == 2, $"{slot.OwnFaces.Count} own meshes (want the bed's and the rug's box)");
        await PhysicsFrames(host, 5);
        Expect("N17 no bake before the outline is there, the old map stands", !builder.NavBaking(slot) && builder.NavFor(slot) == nav, "");
        held[0].Start(TaskScheduler.Default);
        var nav2 = await AwaitNav(host, builder, slot, nav.Map, "N17 models");
        Expect("N17 a new fingerprint", nav2.Fingerprint != nav.Fingerprint, "");

        int cells = 0;
        for (int i = 0; i < 3; i++)
        {
            var node = recs[i].Node!;
            var tris = new List<Vec3>();
            EngineFaces(node, node.GlobalTransform, tris);
            Expect($"N17 stand {i}: the engine gives the same number of triangles", tris.Count / 3 == template.Counts.Indices / 3,
                   $"{tris.Count / 3} vs {template.Counts.Indices / 3}");
            var x = node.GetNode<Node3D>("Yaw").GlobalTransform.Basis.X;
            var want = PropFootprint.Of(tris, new P2(x.X, x.Z), 0.25, 1.8)!;
            var got = footprints[i].Footprint!;
            Expect($"N17 stand {i} heights", Math.Abs(got.BottomY - want.BottomY) <= 0.002 && Math.Abs(got.TopY - want.TopY) <= 0.002,
                   $"{got.BottomY:0.####}…{got.TopY:0.####} vs {want.BottomY:0.####}…{want.TopY:0.####}");
            for (double px = node.GlobalPosition.X - 1; px <= node.GlobalPosition.X + 1; px += 0.04)
                for (double pz = node.GlobalPosition.Z - 1; pz <= node.GlobalPosition.Z + 1; pz += 0.04)
                {
                    var at = new P2(px, pz);
                    bool inWant = Covers(want, at, 0), inGot = Covers(got, at, 0);
                    if (inWant) cells++;
                    Expect($"N17 stand {i} covers the same ground to one raster cell at ({px:0.##}, {pz:0.##})",
                           (!inWant || Covers(got, at, PropFootprint.CellM)) && (!inGot || Covers(want, at, PropFootprint.CellM)), "");
                }
        }
        Expect("N17 the comparison saw furniture", cells > 0, "");

        slot.Placements.Remove(recs[1]);
        slot.Placements.Remove(recs[2]);
        foreach (var rec in recs) { parent.RemoveChild(rec.Node!); rec.Node!.QueueFree(); }
        parent.AddChild(box);
        chair.Node = box;
        builder.DeriveStands(slot);
        return await AwaitNav(host, builder, slot, nav2.Map, "N17 restore");
    }

    /// <summary>
    /// N18: the location asks for a model a world prop or an item loaded first. The template (and its mesh) stays the same,
    /// its triangles are as many as the file's indices / 3. A reader that throws: the model is loaded, no failure is counted.
    /// </summary>
    private static async Task LateFacesAsync(Api.IWorldSource source)
    {
        const string url = "/assets/props/broadleaf/model.glb?tier=low";
        static int Triangles(ModelCache cache, Node node) => (node is MeshInstance3D { Mesh: { } mesh } ? cache.FacesOf(mesh)?.Triangles ?? 0 : 0)
                                                             + node.GetChildren().Sum(c => Triangles(cache, c));
        var done = new ModelCache(source, _ => { });
        var first = (await done.GetAsync(url))!;
        Eq("N18 no triangles unless someone asks", Triangles(done, first.Root), 0);
        var late = await done.GetAsync(url, faces: true);
        Expect("N18 the same template", ReferenceEquals(first, late) && done.Loaded == 1, "");
        Eq("N18 the triangles of a loaded model", Triangles(done, first.Root), first.Counts.Indices / 3);
        done.FreeAll();

        var running = new ModelCache(source, _ => { });
        var visible = running.GetAsync(url);
        var both = await Task.WhenAll(visible, running.GetAsync(url, faces: true));
        Expect("N18 on its way: one load", ReferenceEquals(both[0], both[1]) && running.Loaded == 1, "");
        Eq("N18 the triangles of a model on its way", Triangles(running, both[0]!.Root), both[0]!.Counts.Indices / 3);
        running.FreeAll();

        foreach (bool lateAsk in new[] { false, true })
        {
            var lines = new List<string>();
            var broken = new ModelCache(source, lines.Add) { ReadFaces = _ => throw new InvalidOperationException("no arrays") };
            if (lateAsk) await broken.GetAsync(url);
            var shown = await broken.GetAsync(url, faces: true);
            Expect("N18 unreadable triangles leave the model", shown is not null && broken.Failed == 0 && broken.Loaded == 1, "");
            Eq("N18 and no triangles", Triangles(broken, shown!.Root), 0);
            Expect("N18 one line says so", lines.Count == 1 && lines[0].Contains("no arrays"), string.Join(" | ", lines));
            broken.FreeAll();
        }
    }

    /// <summary>The mesh triangles under a node as the engine holds them, in the frame <paramref name="xf"/> maps into.</summary>
    private static void EngineFaces(Node node, Transform3D xf, List<Vec3> tris)
    {
        if (node is MeshInstance3D { Mesh: { } mesh })
            foreach (var f in mesh.GetFaces()) tris.Add(V(xf * f));
        foreach (var child in node.GetChildren())
            if (child is Node3D c) EngineFaces(c, xf * c.Transform, tris);
    }

    /// <summary>The point lies in one of the counter-clockwise rectangles, each grown by <paramref name="grow"/>.</summary>
    private static bool Covers(PropFootprint.Result r, P2 p, double grow) => r.Outlines.Any(o =>
    {
        for (int i = 0; i < o.Length; i++)
        {
            P2 a = o[i], b = o[(i + 1) % o.Length];
            double len = Math.Sqrt((b.X - a.X) * (b.X - a.X) + (b.Z - a.Z) * (b.Z - a.Z));
            if (((b.X - a.X) * (p.Z - a.Z) - (b.Z - a.Z) * (p.X - a.X)) / len < -grow) return false;
        }
        return true;
    });

// ---- A0–A7: the avatar walks on the navigation (Task 6) -------------------------------------------------------

    /// <summary>
    /// The nav world with the avatar "Nia Nav" walking on the swapped navigation (plan E2 Task 6), set up like
    /// <c>EmbodyRoomsCheck</c>: a real <see cref="FigureManager"/>, <see cref="PlayerSteering"/> in r-a, a real
    /// <see cref="AvatarRoomsController"/> whose clock stays at 0 (no walk-in room request ever falls due, so the only
    /// enter-room call is the link ride's), <c>AvatarLinkRide = rooms.OrderLinkRide</c> (plan E3 Task 10: a click walk is
    /// the avatar's local walk order and rides its links like every order walk). A frame is
    /// <c>steering.Step(dt, keys, yaw) + manager.Tick(dt) + rooms.Tick()</c> at dt 0.25 for the keys (A2) and 1/60 for the
    /// click walks and A7 (the order walks 1.5 m/s · dt per frame, and its clamp holds only steps well below 0.3 m). Every
    /// number is the hand derivation of native/fixtures/README.md, section "Nav world" (A0–A8 there).
    /// </summary>
    private static async Task<string> AvatarAsync(Node3D host, string fixtures)
    {
        var dir = Path.Combine(fixtures, "nav");
        var source = new FixtureSource(dir, fixtures);
        var world = new Node3D { Name = "NavAvatarWorld" };
        host.AddChild(world);
        var builder = new WorldBuilder(source, _ => { }, strict: true);
        var hud = new HudOverlay();
        AvatarRoomsController? rooms = null;
        try
        {
            await builder.BuildAsync(world, "Navhaus");
            var slot = builder.Slots["loc-nav"];
            builder.SetOpen("loc-nav", true);
            slot.Fade.Snap(1);
            var nav = await AwaitNav(host, builder, slot, null, "A");
            int o1 = await OverlayAsync(host, builder, nav);
            var manager = new FigureManager(source, builder.Height!, _ => { }, strict: true)
            {
                AutoTick = false, ClipFit = ClipFitMode.OnDemandSync, Slots = () => builder.Slots,
                GroundMoveAt = builder.FigureGroundMove, GroundYAt = builder.FigureGroundY,
            };
            world.AddChild(manager);
            await manager.InitAsync();
            manager.SetProcess(false);
            using var map = await source.GetWorldMapAsync();
            await manager.Apply(map.RootElement);
            await manager.EnsurePool();
            var f = manager.Figures[manager.AvatarName];
            var steering = new PlayerSteering(manager, builder) { RoomId = "r-a" };
            steering.SetActive(true);
            double now = 0;
            rooms = new AvatarRoomsController(manager, builder, steering, source, hud, () => "loc-nav", () => now);
            rooms.SetActive(true);
            hud.SetState("mode", "embodied");
            manager.AvatarLinkRide = rooms.OrderLinkRide;
            const double ClickDt = 1.0 / 60;
            const double Stairs5Arrive = AnimaNative.Orders.OrderWalk.LinkArriveM;
            var none = new HashSet<string>();
            var w = new HashSet<string> { "w" };
            var s = new HashSet<string> { "s" };
            void At(double x, double z, string room = "r-a")
            {
                steering.CancelRoute();
                steering.RoomId = room;
                manager.SnapPlayerTo(f.CharacterName, new((float)x, (float)builder.PlayerFloorY(slot, room, x, z), (float)z));
            }
            void Frame(IReadOnlySet<string> keys, double dt = 0.25, double yaw = 0)
            {
                steering.Step(dt, keys, yaw);
                manager.Tick(dt);
                rooms.Tick();
            }
            Vec3 Pos() => new(f.Position.X, f.Position.Y, f.Position.Z);
            AnimaNative.Orders.OrderPlayer? Walker() => manager.OrderPlayerOf(manager.AvatarName);
            double Horizontal(Vec3 a, Vec3 b) => Math.Sqrt((a.X - b.X) * (a.X - b.X) + (a.Z - b.Z) * (a.Z - b.Z));
            void NearP(string what, P2? got, double x, double z, double tol)
                => Expect(what, got is { } g && Math.Abs(g.X - x) <= tol && Math.Abs(g.Z - z) <= tol, got is { } h ? $"got ({h.X:0.###}, {h.Z:0.###})" : "got null");

            // ---- A0 the ground click over the wiring ----
            var rayO = new Vec3(98, 10, 5);
            var rayD = new Vec3(0, -10, -6);
            At(97, -1);
            builder.SetLevel("loc-nav", 0);
            Expect("A0 a ground click on storey 0 walks", Main.TryGroundWalk(builder, steering, Pos(), rayO, rayD), "");
            NearP("A0 storey 0 → route (98, −1)", steering.Route, 98, -1, 0.01);
            steering.CancelRoute();
            builder.SetLevel("loc-nav", 1);
            Expect("A0 a ground click on storey 1 walks", Main.TryGroundWalk(builder, steering, Pos(), rayO, rayD), "");
            Expect("A0 storey 1 → a walk order on the navigation", steering.WalkOrderId is not null, "");
            NearV("A0 storey 1 → the nearest loft point", steering.WalkGoal ?? default, new Vec3(100.35, 3, 0.8));
            steering.CancelRoute();
            builder.SetLevel("loc-nav", 0);

            // ---- A1 through the door T0, not through W5 ----
            At(97, -1);
            Expect("A1 WalkTo (103, −1)", steering.WalkTo(new P2(103, -1)), "");
            NearP("A1 Route = the end goal", steering.Route, 103, -1, 0.01);
            Expect("A1 a walk order on the navigation", steering.WalkOrderId is not null, "");
            double? crossZ = null;
            AnimaNative.Nav.NavPlan? plan1 = null;
            int a1 = 0;
            for (; a1 < 600 && steering.WalkOrderId is not null; a1++)
            {
                var before = Pos();
                Frame(none, ClickDt);
                plan1 ??= Walker()?.WalkPlan;
                var after = Pos();
                if (crossZ is null && before.X < 100 && after.X >= 100)
                    crossZ = before.Z + (after.Z - before.Z) * (100 - before.X) / (after.X - before.X);
            }
            var corners = plan1?.Steps.OfType<AnimaNative.Nav.NavWalk>().SelectMany(w => w.Points).ToList() ?? new List<Vec3>();
            string cs = string.Join(" ", corners.Select(Fmt));
            Expect("A1 the walk's plan has the neck corner (99.9, 1.8)", corners.Any(c => Math.Abs(c.X - 99.9) <= Tol && Math.Abs(c.Z - 1.8) <= Tol), cs);
            Expect("A1 the walk's plan has the neck corner (100.1, 1.8)", corners.Any(c => Math.Abs(c.X - 100.1) <= Tol && Math.Abs(c.Z - 1.8) <= Tol), cs);
            Near("A1 the walk's plan is P1 (8.262)", plan1?.Length ?? -1, P1Len, Tol);
            // 8.262 m at the avatar's 1.5 m/s = 5.508 s → the frame that lands on the goal is frame ⌈5.508 · 60⌉ = ⌈330.48⌉ = 331;
            // ± 0.1 s = ± 6 frames (README "Nav world", A1).
            Expect("A1 arrives on the goal at frame 331 ± 6", steering.WalkOrderId is null && Horizontal(Pos(), P1End) <= Tol && Math.Abs(Pos().Y) <= 0.2
                   && Math.Abs(a1 - 331) <= 6, $"{a1} frames, at {Fmt(Pos())}");
            // The door opening is z 1.55…2.45 (W5 ends at 1.55, W6 starts at 2.45); the walk lands on every corner, so it
            // crosses x 100 on the neck segment (99.9, 1.8) → (100.1, 1.8): at z 1.8 (README "Nav world", A1).
            Expect("A1 crosses x 100 through the door at z 1.8", crossZ is { } cz && Math.Abs(cz - 1.8) <= Tol, $"z {crossZ}");

            // ---- A2 the clamp at the armchair; A2b out of the chair ----
            At(97, -1);
            double minZ = double.PositiveInfinity;
            for (int i = 0; i < 8; i++)
            {
                Frame(w);
                minZ = Math.Min(minZ, Pos().Z);
            }
            Expect("A2 never deeper than z −1.36", minZ >= -1.36, $"min z {minZ:0.####}");
            Near("A2 stops at the eroded edge z −1.35", Pos().Z, -1.35, 0.02);
            At(97, -1.8);
            for (int i = 0; i < 8; i++) Frame(s);
            Expect("A2b walks out of the chair", Pos().Z > -1.35, $"z {Pos().Z:0.####}");

            // ---- A3 a click into the furniture ends at its edge ----
            // (97, −1.9), not the box centre (97, −2): the centre is 0.65 from all four eroded edges (x 96.35 / 97.65,
            // z −2.65 / −1.35) and the map picks one of the tie; from (97, −1.9) the edge z −1.35 is 0.55 away, the others
            // 0.65 / 0.65 / 0.75 (README "Nav world", A3).
            At(97, -0.5);
            Expect("A3 WalkTo into the armchair", steering.WalkTo(new P2(97, -1.9)), "");
            NearP("A3 goal = the eroded edge (97, −1.35)", steering.Route, 97, -1.35, 0.02);
            for (int i = 0; i < 600 && steering.WalkOrderId is not null; i++) Frame(none, ClickDt);
            Expect("A3 arrives at the edge", steering.WalkOrderId is null && Math.Abs(Pos().X - 97) <= Tol && Math.Abs(Pos().Z + 1.35) <= Tol, Fmt(Pos()));

            // ---- A4 a lock on r-b refuses the click instead of walking through the wall ----
            At(97, -1);
            builder.SetLocks(new LockState(new Dictionary<string, string> { ["r-b"] = "" }, "loc-nav", new Dictionary<string, string>(), "r-a"));
            await AwaitReady(host, builder.NavFor(slot)!, "A4 locked");
            var still = Pos();
            Expect("A4 locked r-b: WalkTo (103, −1) refused", !steering.WalkTo(new P2(103, -1)), "");
            for (int i = 0; i < 4; i++) Frame(none);
            Expect("A4 the avatar stands still", Dist(Pos(), still) <= 1e-4, Fmt(Pos()));
            builder.SetLocks(LockState.None);
            await AwaitReady(host, builder.NavFor(slot)!, "A4 unlocked");
            Expect("A4 unlocked: WalkTo (103, −1) walks", steering.WalkTo(new P2(103, -1)), "");
            steering.CancelRoute();

            // ---- A5 up the stairs over the link ride ----
            At(97, -1);
            source.SelectRoomScenario("nav-up");
            Expect("A5 WalkTo the loft (104, 2), storey 1", steering.WalkTo(new P2(104, 2), level: 1), "");
            AnimaNative.Nav.NavPlan? plan5 = null;
            bool rode = false;
            string? roomOnFlight = null;
            int a5 = 0;
            for (; a5 < 2400 && steering.WalkOrderId is not null; a5++)
            {
                Frame(none, ClickDt);
                plan5 ??= Walker()?.WalkPlan;
                // On the flight (between the storeys) while the walk order still plays: the link ride of the order walk.
                if (steering.WalkOrderId is not null && Pos().Y is > 0.2 and < 2.8) { rode = true; roomOnFlight ??= steering.RoomId; }
                await Task.Yield();
            }
            var owners = plan5?.Steps.OfType<NavLink>().Select(l => l.Owner).ToHashSet() ?? new HashSet<ulong>();
            Expect("A5 exactly one enter-room r-up", source.RoomRequests.SequenceEqual(new[] { "r-up" }), string.Join(",", source.RoomRequests));
            Expect("A5 one link section, the stairs 65536", owners.SetEquals(new ulong[] { Stairs }), string.Join(",", owners));
            Near("A5 the walk's plan is P2 (19.411)", plan5?.Length ?? -1, P2Len, Tol);
            Expect("A5 the walk order rode the flight after the room was entered", rode && roomOnFlight == "r-up" && steering.VerticalRide is null,
                   $"rode {rode} room on the flight {roomOnFlight}");
            double loftY = builder.PlayerFloorY(slot, "r-up", 104, 2);
            Expect("A5 stands in the loft at (104, floor, 2)", steering.WalkOrderId is null && Horizontal(Pos(), Loft) <= Tol && Dist(Pos(), new Vec3(104, loftY, 2)) <= 0.25,
                   $"{a5} frames, at {Fmt(Pos())}, floor {loftY:0.###}");
            Expect("A5 the room is r-up", steering.RoomId == "r-up", steering.RoomId);

            // ---- A5c the link ride holds keys and clicks (review Task 10, I-1) ----
            // The order of A5 again; from the frame its ride is requested (OrderWalk.Riding, the answer still out) until the
            // ride is over, PlayerSteering.LinkRiding holds a walk key and a click like the E2 VerticalRide did: the order
            // goes on, rides the flight and ends in the loft exactly as in A5. Frames without a yield cannot see the
            // answer: the fixture's room gate holds the request open for the thirty key frames, then lets the answer in.
            // Plan E4 Task 5: the ride no longer waits for the answer — during the thirty frames it climbs the flight (+x from
            // the foot (101, 0, −3.3)), and the held "w" (−z) does not pull it off the flight's line. The run starts at
            // x 101.5 (local 1.5), 0.5 m past the foot: at 1.5 m/s that is 0.5 / (1.5 / 60) = 20 frames, so thirty frames
            // reach x 101 + 30 · 1.5 / 60 = 101.75, ramp (0.25 / 2.5) · 3 = 0.3 > 0 (ten were enough at the old 3.4 m/s).
            source.SelectRoomScenario("nav-up");
            source.RoomGate = new TaskCompletionSource();
            At(97, -1);
            builder.SetLevel("loc-nav", 0);
            rooms.Tick();
            Expect("A5c WalkTo the loft (104, 2), storey 1", steering.WalkTo(new P2(104, 2), level: 1), "");
            int a5c = 0;
            for (; a5c < 2400 && steering.WalkOrderId is not null && !steering.LinkRiding; a5c++) Frame(none, ClickDt);
            var foot5c = Pos();
            Expect("A5c the order stands at the stair foot with its ride requested", steering.LinkRiding && steering.RoomId == "r-a" && source.RoomRequests.Count == 1
                   && Horizontal(foot5c, new Vec3(101, 0, -3.3)) <= Stairs5Arrive, $"{a5c} frames, at {Fmt(foot5c)}, room {steering.RoomId}");
            for (int i = 0; i < 30; i++) Frame(w, ClickDt);
            Expect("A5c a walk key during the request: the order goes on, the ride climbs", steering.WalkOrderId is not null && steering.LinkRiding
                   && Pos().X > foot5c.X + 0.05 && Pos().Y > foot5c.Y && Math.Abs(Pos().Z - foot5c.Z) <= Tol,
                   $"at {Fmt(Pos())} from {Fmt(foot5c)}, order {steering.WalkOrderId}, riding {steering.LinkRiding}, room {steering.RoomId}");
            Expect("A5c a click during the request is refused", !steering.WalkTo(new P2(97, -1)) && steering.WalkOrderId is not null, "");
            source.RoomGate.SetResult();
            source.RoomGate = null;
            bool keyOnFlight = false;
            for (; a5c < 4800 && steering.WalkOrderId is not null; a5c++)
            {
                // The key held only while the ride runs: after it the order walks on to its goal and a key would end it.
                bool riding = steering.LinkRiding;
                Frame(riding ? w : none, ClickDt);
                if (riding && steering.WalkOrderId is not null && Pos().Y is > 0.2 and < 2.8) keyOnFlight = true;
                await Task.Yield();
            }
            Expect("A5c a walk key on the flight changes nothing", keyOnFlight, "");
            Expect("A5c stands in the loft at (104, 2), room r-up, one enter-room", steering.WalkOrderId is null && Horizontal(Pos(), Loft) <= Tol
                   && steering.RoomId == "r-up" && source.RoomRequests.SequenceEqual(new[] { "r-up" }), $"{a5c} frames, at {Fmt(Pos())}, room {steering.RoomId}");

            // ---- A5d a walk ended during the request keeps the room (review Task 10, I-1) ----
            // The answer that comes after the walk ended (a correction, the end of embodiment) adopts nothing: the figure
            // stands at the stair foot of storey 0, so the room stays r-a (EnterLinkRoomAsync's liveness check).
            source.SelectRoomScenario("nav-up");
            var gate5d = source.RoomGate = new TaskCompletionSource();
            At(97, -1);
            builder.SetLevel("loc-nav", 0);
            rooms.Tick();
            Expect("A5d WalkTo the loft (104, 2), storey 1", steering.WalkTo(new P2(104, 2), level: 1), "");
            for (int i = 0; i < 2400 && steering.WalkOrderId is not null && !steering.LinkRiding; i++) Frame(none, ClickDt);
            Expect("A5d the ride is requested", steering.LinkRiding && steering.RoomId == "r-a", steering.RoomId);
            steering.CancelRoute();
            gate5d.SetResult();
            source.RoomGate = null;
            for (int i = 0; i < 30; i++) { Frame(none, ClickDt); await Task.Yield(); }
            Expect("A5d one enter-room r-up answered, the room stays r-a, storey 0", source.RoomRequests.SequenceEqual(new[] { "r-up" })
                   && steering.RoomId == "r-a" && Pos().Y < 0.1 && steering.WalkOrderId is null, $"room {steering.RoomId}, at {Fmt(Pos())}, requests {string.Join(",", source.RoomRequests)}");
            builder.SetLevel("loc-nav", 0);

            // ---- A5b the ride refused: the walk order ends at the stair foot ----
            source.SelectRoomScenario("nav-up-rejected");
            At(97, -1);
            builder.SetLevel("loc-nav", 0);
            rooms.Tick();
            Expect("A5b WalkTo the loft (104, 2), storey 1", steering.WalkTo(new P2(104, 2), level: 1), "");
            int a5b = 0;
            for (; a5b < 2400 && steering.WalkOrderId is not null; a5b++)
            {
                Frame(none, ClickDt);
                await Task.Yield();
            }
            Expect("A5b one enter-room r-up, refused", source.RoomRequests.SequenceEqual(new[] { "r-up" }), string.Join(",", source.RoomRequests));
            Expect("A5b the walk order is over", steering.WalkOrderId is null && steering.Route is null && steering.VerticalRide is null && Walker() is null,
                   $"{a5b} frames");
            Expect("A5b stays on storey 0 at the stair foot (101, −3.3)", Pos().Y < 0.1 && Horizontal(Pos(), new Vec3(101, 0, -3.3)) <= Tol, Fmt(Pos()));
            Expect("A5b the room stays r-a", steering.RoomId == "r-a", steering.RoomId);

            // ---- A6 a prop action owns the avatar ----
            At(97, -1);
            steering.PropActionDriven = true;
            var held = Pos();
            Expect("A6 WalkTo refused while a prop action drives", !steering.WalkTo(new P2(97, -2)), "");
            for (int i = 0; i < 4; i++) Frame(none);
            Expect("A6 Step moves nothing", Dist(Pos(), held) <= 1e-6, Fmt(Pos()));
            steering.PropActionDriven = false;

            // ---- A7 keys at 60 Hz through T1 into the yard and over the plot edge ----
            At(97, -3);
            double? doorX = null;
            bool yard = false, beyond = false, stood = false;
            int a7 = 0;
            for (; a7 < 240 && !beyond; a7++)
            {
                var before = Pos();
                Frame(w, 1.0 / 60);
                var after = Pos();
                stood |= Dist(before, after) <= 1e-4;
                if (doorX is null && before.Z > -4 && after.Z <= -4)
                    doorX = before.X + (after.X - before.X) * (-4 - before.Z) / (after.Z - before.Z);
                yard |= after.Z < -4.4;
                beyond = yard && after.Z < -7.1;
            }
            Expect("A7 passes T1 (x 96.8…97.2 at z −4)", doorX is >= 96.8 and <= 97.2, $"x {doorX}");
            Expect("A7 reaches the yard and the plot edge", yard && beyond && builder.FootprintAt(Pos().X, Pos().Z) is null, $"{a7} frames, at {Fmt(Pos())}");
            Expect("A7 never stands while the key is held", !stood, $"{a7} frames, at {Fmt(Pos())}");

            // ---- A8 a click behind the building: the walk order to T1's outer point, then the straight walk (review Task 10) ----
            // (97, 6) lies north of W2, outside the footprint (z ≤ 4): planner case 2 walks the navmesh to T1's outer point
            // (97, −4.35) and then straight north to (97, 6). The walk order takes only the navmesh part (its goal = the
            // plan's corner before the click, the door point); there it hands the rest to the straight walk with its gates
            // (PlayerSteering.HandoffM = 0.15 + 0.2). Straight north from (97, −4.35) leads back through T1 into r-a, where
            // the armchair (eroded z −2.65…−1.35 at x 97) holds the navmesh clamp of every key-like step: zero progress,
            // and the 20-frame stall ends the walk where it stands, south of the armchair (README "Nav world", A8).
            At(97, -1);
            Expect("A8 WalkTo (97, 6) behind the building", steering.WalkTo(new P2(97, 6)), "");
            Expect("A8 a walk order on the navigation", steering.WalkOrderId is not null, "");
            NearP("A8 Route = the click", steering.Route, 97, 6, 0.01);
            var door8 = steering.WalkGoal;
            Expect("A8 the order's goal is T1's outer point (97, −4.35)", door8 is { } d8 && Horizontal(d8, new Vec3(97, 0, -4.35)) <= 0.5,
                   door8 is { } g8 ? Fmt(g8) : "null");
            int a8 = 0, failures = 0;
            for (; a8 < 1800 && steering.WalkOrderId is not null; a8++)
            {
                failures = Math.Max(failures, Walker()?.WalkFailures ?? 0);
                Frame(none, ClickDt);
            }
            Expect("A8 the order ends at the door point without a failure", steering.WalkOrderId is null && Walker() is null && failures == 0
                   && door8 is { } e8 && Horizontal(Pos(), e8) <= PlayerSteering.HandoffM, $"{a8} frames, at {Fmt(Pos())}, failures {failures}");
            Frame(none, ClickDt);   // the steering's next step sees the order over and hands the rest on
            NearP("A8 the straight walk took the rest (Route = the click)", steering.Route, 97, 6, 0.01);
            Expect("A8 the walk marker stays on", manager.WalkTarget is { Visible: true }, "");
            int a8s = 0;
            for (; a8s < 1800 && steering.Route is not null; a8s++) Frame(none, ClickDt);
            Expect("A8 the straight walk ends at its stall", steering.Route is null && steering.StalledFrames == 0 && manager.WalkTarget is not { Visible: true },
                   $"{a8s} frames, at {Fmt(Pos())}");
            Expect("A8 it never reached (97, 6)", Math.Abs(Pos().Z - 6) > 1, Fmt(Pos()));
            Expect("A8 it stands held south of the armchair (97, −2.65)", Horizontal(Pos(), new Vec3(97, 0, -2.65)) <= Tol, Fmt(Pos()));
            GD.Print($"[check-nav] A8 order {a8} frames to {Fmt(Pos())}, straight {a8s} frames");

            return $"avatar O1=ok o1_tris={o1} A0-A8=ok a1={a1} a5={a5} a5b={a5b} a5c={a5c} a7={a7} a8={a8}+{a8s}";
        }
        finally
        {
            rooms?.Dispose();
            hud.Free();
            builder.StopResidency();
            builder.Models?.FreeAll();
            world.QueueFree();
            await host.ToSignal(host.GetTree(), SceneTree.SignalName.ProcessFrame);
            await host.ToSignal(host.GetTree(), SceneTree.SignalName.ProcessFrame);
        }
    }

    /// <summary>
    /// O1 the F9 overlay (plan E2 Task 7) on the open location's swapped navigation; hand derivation in native/fixtures/README.md,
    /// section "Nav world" (O1): one mesh of three surfaces — the storeys as triangle fans (Σ(corners − 2) over every polygon
    /// of the region meshes), the two thresholds T0/T1 as 6 + 6 triangles (three parts of 2 each), the two links as 2 lines (4 vertices); everything
    /// 0.03 m above its source (T0's floor y 0 → 0.03). A lock on r-b from r-a turns T0 red (#d53a3a) in the frame of
    /// SetLocks, T1 stays green (#3ad57b); no lock → both green; hidden → the node is invisible. Returns the storey triangles.
    /// </summary>
    private static async Task<int> OverlayAsync(Node host, WorldBuilder builder, LocationNav nav)
    {
        var red = new Color("#d53a3a");
        var green = new Color("#3ad57b");
        builder.NavOverlayVisible = true;
        var node = builder.NavOverlayNode;
        Expect("O1 the overlay node is shown", node is not null && node.Visible && node.Mesh is ArrayMesh, $"{node?.Visible} {node?.Mesh}");
        var mesh = (ArrayMesh)node!.Mesh;
        Eq("O1 three surfaces", mesh.GetSurfaceCount(), 3);
        int want = 0;
        foreach (var m in nav.StoreyMeshes)
            for (int i = 0; i < m.GetPolygonCount(); i++) want += m.GetPolygon(i).Length - 2;
        Expect("O1 the storey meshes have polygons", want > 0, $"{want}");
        Expect("O1 surface kinds triangles / triangles / lines",
               mesh.SurfaceGetPrimitiveType(0) == Mesh.PrimitiveType.Triangles && mesh.SurfaceGetPrimitiveType(1) == Mesh.PrimitiveType.Triangles
               && mesh.SurfaceGetPrimitiveType(2) == Mesh.PrimitiveType.Lines, "");
        Eq("O1 storey triangles = Σ(corners − 2)", mesh.SurfaceGetArrayLen(0), 3 * want);
        Eq("O1 threshold triangles (T0, T1: 6 + 6)", mesh.SurfaceGetArrayLen(1), 3 * 12);
        Eq("O1 link line vertices (2 lines)", mesh.SurfaceGetArrayLen(2), 4);
        var tv = mesh.SurfaceGetArrays(1)[(int)Mesh.ArrayType.Vertex].AsVector3Array();
        Near("O1 T0 drawn 0.03 above its floor y 0", tv[0].Y, 0.03, 1e-4);
        var lv = mesh.SurfaceGetArrays(2)[(int)Mesh.ArrayType.Vertex].AsVector3Array();
        var link0 = nav.Source.Links[0];
        Near("O1 link start drawn 0.03 above it", lv[0].Y, link0.Start.Y + 0.03, 1e-4);
        ThresholdColors("O1 no lock", builder, green, green);

        builder.SetLocks(new LockState(new Dictionary<string, string> { ["r-b"] = "" }, "loc-nav", new Dictionary<string, string>(), "r-a"));
        ThresholdColors("O1 r-b locked from r-a", builder, red, green);
        await AwaitReady(host, nav, "O1 locked");
        builder.SetLocks(LockState.None);
        ThresholdColors("O1 unlocked", builder, green, green);
        await AwaitReady(host, nav, "O1 unlocked");

        builder.NavOverlayVisible = false;
        Expect("O1 hidden → the node is invisible", builder.NavOverlayNode is { } n && !n.Visible, "");
        return want;
    }

    /// <summary>The threshold surface's vertex colours: the first 18 are T0's (doorway 0), the next 18 T1's (RGB within 0.01).</summary>
    private static void ThresholdColors(string what, WorldBuilder builder, Color t0, Color t1)
    {
        var mesh = (ArrayMesh)builder.NavOverlayNode!.Mesh;
        var colors = mesh.SurfaceGetArrays(1)[(int)Mesh.ArrayType.Color].AsColorArray();
        static bool Rgb(Color a, Color b) => Math.Abs(a.R - b.R) <= 0.01 && Math.Abs(a.G - b.G) <= 0.01 && Math.Abs(a.B - b.B) <= 0.01;
        Expect($"{what}: T0 {t0.ToHtml(false)}, T1 {t1.ToHtml(false)}",
               colors.Length == 36 && colors.Take(18).All(c => Rgb(c, t0)) && colors.Skip(18).All(c => Rgb(c, t1)),
               string.Join(" ", colors.Select(c => c.ToHtml(false))));
    }

    /// <summary>
    /// N14 (final review E2, I-1): one quad x 0…10, z 0…10 sloped along x (y = 0.1·x: corners y 0 at x 0, y 1 at x 10)
    /// on a map of its own — the shape a follow-ground storey gets when the 2D bake leaves few large polygons over
    /// uneven terrain. The avatar stands at (5, 1.0, 5), 0.5 above the plane (0.5 there):
    ///   - <c>ClosestOnVertical(p, 1.5)</c> pierces the quad straight below: (5, 0.5, 5) (± 0.01);
    ///   - <c>MapGetClosestPoint</c> is the 3D foot point, x shifted by 0.1·0.5/1.01 = 0.0495 &gt; <c>OnMeshTolM</c> 0.02
    ///     (the case of the finding: the old rule saw the avatar off the mesh and held every step uphill-away);
    ///   - <c>NavClamp.Step</c> passes the steps ±0.1 in x and z unchanged (storey height 3);
    ///   - at y 3.0 (2.5 above the plane, beyond the band ± 1.5) neither point is on the storey's mesh → the step passes.
    /// </summary>
    private static async Task<string> SlopeAsync(Node host)
    {
        var p = NavBakeParams.Current;
        var map = NavigationServer3D.MapCreate();
        NavigationServer3D.MapSetCellSize(map, (float)p.CellSize);
        NavigationServer3D.MapSetCellHeight(map, (float)p.CellHeight);
        NavigationServer3D.MapSetUseAsyncIterations(map, false);
        NavigationServer3D.MapSetActive(map, true);
        var mesh = new NavigationMesh { CellSize = (float)p.CellSize, CellHeight = (float)p.CellHeight };
        mesh.Vertices = new[] { new Vector3(0, 0, 0), new Vector3(10, 1, 0), new Vector3(10, 1, 10), new Vector3(0, 0, 10) };
        mesh.AddPolygon(new[] { 0, 1, 2, 3 });
        var region = NavigationServer3D.RegionCreate();
        NavigationServer3D.RegionSetUseAsyncIterations(region, false);
        NavigationServer3D.RegionSetMap(region, map);
        NavigationServer3D.RegionSetNavigationMesh(region, mesh);
        try
        {
            for (int i = 0; i < MaxReadyFrames && NavigationServer3D.MapGetIterationId(map) == 0; i++)
                await host.ToSignal(host.GetTree(), SceneTree.SignalName.PhysicsFrame);
            Expect("N14 slope map iterated", NavigationServer3D.MapGetIterationId(map) > 0, "");
            var probe = new MapProbe(map);
            var at = new Vec3(5, 1.0, 5);
            var below = probe.ClosestOnVertical(at, 1.5);
            Expect("N14 the vertical query lands straight below at (5, 0.5, 5)", Dist(below, new Vec3(5, 0.5, 5)) <= 0.01, Fmt(below));
            var foot = probe.Closest(at);
            double shift = Math.Abs(foot.X - 5);
            Expect("N14 the 3D closest point is shifted beyond OnMeshTolM", shift > NavClamp.OnMeshTolM, $"{Fmt(foot)} shift {shift:0.####}");
            foreach (var to in new[] { new P2(4.9, 5), new P2(5.1, 5), new P2(5, 4.9), new P2(5, 5.1) })
            {
                var got = NavClamp.Step(new P2(5, 5), to, 1.0, 3, probe);
                Expect($"N14 the step to ({to.X}, {to.Z}) passes", Math.Abs(got.X - to.X) <= 1e-6 && Math.Abs(got.Z - to.Z) <= 1e-6, $"got ({got.X:0.####}, {got.Z:0.####})");
            }
            var far = NavClamp.Step(new P2(5, 5), new P2(4.9, 5), 3.0, 3, probe);
            Expect("N14 2.5 above the plane the step passes", Math.Abs(far.X - 4.9) <= 1e-6 && Math.Abs(far.Z - 5) <= 1e-6, $"got ({far.X:0.####}, {far.Z:0.####})");
            return FormattableString.Invariant($"slope N14=ok shift3d={shift:0.####}");
        }
        finally
        {
            NavigationServer3D.FreeRid(region);
            NavigationServer3D.FreeRid(map);
            await PhysicsFrames(host, 2);
        }
    }

    /// <summary>The closest-point side of <see cref="IPathProvider"/> on a bare map (N14); no path queries.</summary>
    private sealed class MapProbe(Rid map) : IPathProvider
    {
        public bool Ready => true;
        public NavPath Query(Vec3 from, Vec3 to) => throw new NotSupportedException("N14 asks no paths");
        public Vec3 Closest(Vec3 p) => V(NavigationServer3D.MapGetClosestPoint(map, new Vector3((float)p.X, (float)p.Y, (float)p.Z)));
        public Vec3 ClosestOnVertical(Vec3 p, double halfHeight) => LocationNav.ClosestOnVertical(map, p, halfHeight);
    }

    /// <summary>Physics frames until <c>NavFor(slot)</c> is a map other than <paramref name="old"/>, at most 240.</summary>
    private static async Task<LocationNav> AwaitNav(Node host, WorldBuilder builder, LocationSlot slot, Rid? old, string what)
    {
        for (int i = 0; i < 240; i++)
        {
            if (builder.NavFor(slot) is { } n && (old is null || n.Map != old.Value)) return n;
            await host.ToSignal(host.GetTree(), SceneTree.SignalName.PhysicsFrame);
        }
        throw new InvalidOperationException($"nav {what}: no (new) navigation within 240 physics frames");
    }

    private static async Task PhysicsFrames(Node host, int n)
    {
        for (int i = 0; i < n; i++) await host.ToSignal(host.GetTree(), SceneTree.SignalName.PhysicsFrame);
    }

    private static int ActiveMaps() => NavigationServer3D.GetProcessInfo(NavigationServer3D.ProcessInfo.ActiveMaps);

    /// <summary>The armchair placement: room r-a, anchor (−3, −2) (README table).</summary>
    private static PlacedModel Armchair(LocationSlot slot)
        => slot.Placements.Single(r => r.Spec.Role == "prop" && r.Spec.RoomId == "r-a" && r.Node is not null
                                       && Math.Abs(r.Spec.AnchorX + 3) < 1e-6 && Math.Abs(r.Spec.AnchorZ + 2) < 1e-6);

    /// <summary>worldmap.json as the stream view; without the avatar no location is pinned by it.</summary>
    private static JsonDocument StreamMap(string dir, bool avatar)
    {
        var node = System.Text.Json.Nodes.JsonNode.Parse(File.ReadAllText(Path.Combine(dir, "worldmap.json")))!;
        if (!avatar) node["avatar"] = "";
        return JsonDocument.Parse(node.ToJsonString());
    }

    /// <summary>Waits physics frames until the map answers with its current state (decision 4), at most 120.</summary>
    private static async Task AwaitReady(Node host, LocationNav nav, string what)
    {
        for (int i = 0; i < MaxReadyFrames && !nav.Ready; i++)
            await host.ToSignal(host.GetTree(), SceneTree.SignalName.PhysicsFrame);
        Expect($"{what} map ready within {MaxReadyFrames} physics frames", nav.Ready,
               $"iteration {NavigationServer3D.MapGetIterationId(nav.Map)}, changed at {nav.ChangedAtIteration}");
    }

    /// <summary>
    /// One probe 0.05 m inside each wall face (in the wall body, on the room side): the closest walkable point lies on
    /// the eroded edge, 0.25 m from the face along <c>Inward</c>; the other horizontal coordinate stays.
    /// </summary>
    private sealed record WallProbe(string Name, Vec3 Probe, char Axis, double Face, int Inward);

    private static readonly WallProbe[] WallProbes =
    {
        new("W1a", new Vec3(95, 0, -3.95), 'z', -3.9, 1),
        new("W1b", new Vec3(98.5, 0, -3.95), 'z', -3.9, 1),
        new("W2", new Vec3(95, 0, 3.95), 'z', 3.9, -1),
        new("W3", new Vec3(94.05, 0, 0), 'x', 94.1, 1),
        new("W4", new Vec3(105.95, 0, 0), 'x', 105.9, -1),
        new("W5", new Vec3(99.95, 0, -1), 'x', 99.9, -1),
        new("W6", new Vec3(100.05, 0, 3.2), 'x', 100.1, 1),
        new("U-south", new Vec3(105, 3, -3.95), 'z', -3.9, 1),
        new("U-east", new Vec3(105.95, 3, 0), 'x', 105.9, -1),
        new("U-north", new Vec3(103, 3, 3.95), 'z', 3.9, -1),
        new("U-west", new Vec3(100.05, 3, 0), 'x', 100.1, 1),
    };

    private static bool Crosses(double ax, double az, double bx, double bz, WallSegment s)
    {
        double rx = bx - ax, rz = bz - az, sx = s.Bx - s.Ax, sz = s.Bz - s.Az;
        double denom = rx * sz - rz * sx;
        if (Math.Abs(denom) < 1e-12) return false;
        double qx = s.Ax - ax, qz = s.Az - az;
        double t = (qx * sz - qz * sx) / denom, u = (qx * rz - qz * rx) / denom;
        return t >= 0 && t <= 1 && u >= 0 && u <= 1;
    }

    private static bool Has(NavPath path, Vec3 p) => path.Points.Any(q => Dist(q, p) <= Tol);
    private static bool SameBounds(P2[] a, P2[] b, double tol)
        => Math.Abs(a.Min(q => q.X) - b.Min(q => q.X)) <= tol && Math.Abs(a.Max(q => q.X) - b.Max(q => q.X)) <= tol
        && Math.Abs(a.Min(q => q.Z) - b.Min(q => q.Z)) <= tol && Math.Abs(a.Max(q => q.Z) - b.Max(q => q.Z)) <= tol;
    private static string OutlineText(NavProp b)
        => $"{b.Level}:x {b.Outline.Min(q => q.X):0.###}…{b.Outline.Max(q => q.X):0.###} z {b.Outline.Min(q => q.Z):0.###}…{b.Outline.Max(q => q.Z):0.###} y {b.BottomY:0.###}…{b.TopY:0.###}";
    private static double Dist(Vec3 a, Vec3 b) => Math.Sqrt((a.X - b.X) * (a.X - b.X) + (a.Y - b.Y) * (a.Y - b.Y) + (a.Z - b.Z) * (a.Z - b.Z));
    private static Vec3 V(Vector3 v) => new(v.X, v.Y, v.Z);
    private static string Fmt(Vec3 v) => $"({v.X:0.###}, {v.Y:0.###}, {v.Z:0.###})";
    private static string Pts(NavPath p)
        => $"len {p.Length:0.####}: " + string.Join(" ", p.Points.Select((q, i) => Fmt(q) + (p.Owners[i] != 0 ? $"[{p.Owners[i]}]" : "")));

    private static void NearV(string what, Vec3 got, Vec3 want)
        => Expect(what, Dist(got, want) <= Tol, $"got {Fmt(got)}, want {Fmt(want)}");

    private static void Near(string what, double got, double want, double tol)
        => Expect(what, Math.Abs(got - want) <= tol, $"got {got:0.######}, want {want:0.######} ± {tol}");

    private static void Eq(string what, long got, long want) => Expect(what, got == want, $"got {got}, want {want}");

    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"nav {what}: {detail}");
    }
}
