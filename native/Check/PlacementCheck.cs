using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Figures;
using AnimaNative.World;
using Godot;

namespace AnimaNative.Check;

/// <summary>
/// <c>--check placement</c> (part of every <c>--check</c>, Task 29): figures in their rooms on the hand-written world
/// <c>fixtures/placement/</c> (README "Placement world"), every number derived there by hand:
///
///   P1 the open inn at storey 0: who sits on the bench (marker facing + lean), lies on the bed marker, takes the cot or
///      the stool by its activity's family, stands on the server's point at the room floor, the room derivations
///      (centres, sit / lie surfaces, the room marker's re-derived height), the huddle on the TILE ground (D6), the
///      movement-target facing; the loft and corridor figures hidden (storey 1); the closed shed hides its room figure;
///      the wilderness figure on the terrain;
///   P2 storey 1 shown: the loft and corridor figures appear, the storey-0 room figures hide;
///   P3 the inn closed: every room figure snaps to the huddle and hides (the doorstep stays empty), reopened they snap
///      back onto their seats;
///   P4 the fallback pool (ruling P3-R10): no character has a model → the browser's manifest models, the seeded pick
///      over the rigs the library fits (Soldier / Xbot; the Robot's own bones do not take the library).
///   F1..F4 foreign avatars (plan E4): glide and extrapolate 2 s between reports, stop, a far report set at once, a
///      seated one placed as before;
///   P98 a stale room point falls back, valid/threshold points stay, and NPC/avatar arrival logs once across polls.
/// </summary>
public static class PlacementCheck
{
    private const float Tol = 2e-3f;   // Godot's float boxes and transforms

    public static async Task<string> RunAsync(Node3D host, string fixtures)
    {
        var dir = Path.Combine(fixtures, "placement");
        var source = new FixtureSource(dir, fixtures);
        var world = new Node3D { Name = "PlacementWorld" };
        host.AddChild(world);
        var builder = new WorldBuilder(source, line => GD.Print("[check-placement] " + line), strict: true);
        var figureLines = new List<string>();
        FigureManager? mgr = null;
        try
        {
            await builder.BuildAsync(world, "Inn");
            var inn = builder.Slots["loc-inn"];
            var shed = builder.Slots["loc-shed"];
            Expect("P0 inn near and open, shed near and closed", inn.Ring == Ring.Near && inn.Open && shed.Ring == Ring.Near && !shed.Open, "");
            inn.Fade.Snap(1);
            shed.Fade.Snap(0);

            // ---- the stands the mount derived (README "Placement world", stands) ----
            var st = inn.Stands;
            NearV("P0 hall centre", st.RoomCenters["r-hall"], 64, 4.056875, 131);
            Expect("P0 hall centre under its name", st.RoomCenters["Hall"] == st.RoomCenters["r-hall"], "");
            NearV("P0 bedroom centre", st.RoomCenters["r-bed"], 64, 3.963125, 125);
            NearV("P0 loft centre", st.RoomCenters["r-loft"], 64, 7.03, 128);
            NearV("P0 corridor stand", st.RoomCenters["__floor__1"], 67, 7.01, 125);
            NearV("P0 stool = the hall's sit surface", st.SitSpots["r-hall"].Single(), 66, 4.585, 132);
            NearV("P0 cot = the bedroom's lie surface", st.LieSpots["r-bed"].Single(), 67, 4.556875, 125);
            Expect("P0 table too high to sit on", !st.LieSpots.ContainsKey("r-hall"), "");
            var bench = inn.Places.Markers["r-hall"]["bench1"].Slots;
            Expect("P0 bench re-derived from the hall floor", bench.All(s => Math.Abs(s.Y - 4.096875) < 1e-6), $"{bench[0].Y}");
            NearV("P0 bed marker (prop, composed)", inn.Places.Markers["r-bed"]["bed1"].Slots[0], 64, 4.503125, 125);

            mgr = new FigureManager(source, builder.Height!, line => {
                figureLines.Add(line); GD.Print("[check-placement] " + line);
            }, strict: true)
            {
                ClipFit = ClipFitMode.OnDemandSync,
                AutoTick = false, Slots = () => builder.Slots,
            };
            world.AddChild(mgr);
            await mgr.InitAsync();
            using (var map = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(dir, "worldmap.json"))))
                await mgr.Apply(map.RootElement);
            await mgr.EnsurePool();
            // One frame of 0.1 s (Task 30): the facing is EASED ×10/s like the browser's (min(1, 0.1·10) = the whole turn);
            // every figure was snapped onto its point, so nobody steps.
            mgr.Tick(0.1);

            // ---- P1 the open inn, storey 0 ----
            Fig(mgr, "Ada Ash", "seat", 65, 4.096875, 131, visible: true);
            Facing(mgr, "Ada Ash", Mathf.Pi, 5, 0);                       // marker 90° → world (0, −1); tilt 5
            Fig(mgr, "Bea Birch", "seat", 64, 4.503125, 125, visible: true);
            Facing(mgr, "Bea Birch", -Mathf.Pi / 2, 0, 0);               // marker 180° → world (−1, 0)
            Fig(mgr, "Cy Cole", "pool", 67, 4.556875, 125, visible: true);  // lie-down → the cot
            Fig(mgr, "Ivo Isle", "pool", 66, 4.585, 132, visible: true);    // sit → the stool
            Fig(mgr, "Dov Dunn", "pos", 61, 3.963125, 131, visible: true);
            Fig(mgr, "Tess Vale", "pos", 63, 3.994375, 129, visible: true);
            Fig(mgr, "Eli Elm", "centre", 64, 7.03, 128, visible: false);
            Fig(mgr, "Fay Fern", "corridor", 67, 7.01, 125, visible: false);
            Fig(mgr, "Gus Gale", "tile", 68.32, 4.063125, 123.4, visible: true);
            Facing(mgr, "Gus Gale", Mathf.Atan2(31.68f, 36.6f), 0, 0);   // towards the shed's pin (100, 160)
            Fig(mgr, "Hal Hart", "tile", 98.85, 5.625, 162.16, visible: false);   // closed shed: hidden, TILE datum (D6)
            Fig(mgr, "Ivy Ink", "tile", 101.15, 5.6946875, 162.16, visible: true);
            Fig(mgr, "Kai Kerr", "free", 20, 1.25, 40, visible: true);
            var s = mgr.Stats;
            Expect("P1 counts", s.Figures == 12 && s.Hidden == 3 && s.Seated == 4 && s.Offmap == 0, s.Summary());

            // ---- P2 storey 1 ----
            Expect("P2 storey 1", builder.SetLevel("loc-inn", 1), "");
            mgr.TickPlacement();
            foreach (var n in new[] { "Eli Elm", "Fay Fern", "Gus Gale" }) Visible(mgr, n, true);
            foreach (var n in new[] { "Ada Ash", "Bea Birch", "Cy Cole", "Dov Dunn", "Ivo Isle", "Tess Vale" }) Visible(mgr, n, false);
            builder.SetLevel("loc-inn", 0);
            mgr.TickPlacement();
            Visible(mgr, "Eli Elm", false);
            Visible(mgr, "Ada Ash", true);

            // ---- P3 closed, then open again ----
            inn.Fade.Snap(0);
            mgr.TickPlacement();
            Fig(mgr, "Ada Ash", "tile", 68.32, 4.27875, 137.2, visible: false);   // huddle i 0 of 9, snapped
            Fig(mgr, "Tess Vale", "tile", 68.32, 4.0, 118.8, visible: false);     // i 8: the tile datum 4 > world 3.99125
            Fig(mgr, "Gus Gale", "tile", 68.32, 4.063125, 123.4, visible: true);  // never in a room: stays
            Expect("P3 nobody visible on the doorstep but Gus",
                   mgr.Figures.Values.Count(f => f.Visible && f.CharacterName != "Kai Kerr" && f.CharacterName != "Ivy Ink") == 1, "");
            Expect("P3 lean dropped with the seat", mgr.Figures["Ada Ash"].Rotation.X == 0, $"{mgr.Figures["Ada Ash"].Rotation}");
            inn.Fade.Snap(1);
            mgr.TickPlacement();
            Fig(mgr, "Ada Ash", "seat", 65, 4.096875, 131, visible: true);
            Fig(mgr, "Cy Cole", "pool", 67, 4.556875, 125, visible: true);

            // ---- P4 the fallback pool ----
            Expect("P4 pool ready", mgr.PoolState == "ready", mgr.PoolState);
            var fits = string.Join(",", mgr.PoolModels.Select(p => $"{p.Name}:{(p.LibraryFits ? "fits" : "own")}"));
            Expect("P4 pool models", fits == "Soldier:fits,Xbot:fits,Robot:own", fits);
            var picks = string.Join(",", new[] { "Ada Ash", "Bea Birch", "Fay Fern", "Kai Kerr", "Tess Vale" }.Select(n => mgr.Figures[n].PoolModel));
            Expect("P4 seeded picks", picks == "Soldier,Xbot,Xbot,Xbot,Soldier", picks);
            Expect("P4 every figure a pool model", mgr.Figures.Values.All(f => f.PoolModel is not null && f.Portrait is null && f.IsGlb), "");
            var ada = mgr.Figures["Ada Ash"];
            Near("P4 pool body height (manifest default 1.7)", ModelPlacement.Measure(ada.Body!, Transform3D.Identity).Size.Y, 1.7, 0.02);
            Expect("P4 own takes first, library after", ada.ClipKinds.Take(3).SequenceEqual(new[] { "idle", "run", "tpose" })
                   && ada.ClipKinds.Contains("stand-relaxed"), string.Join(",", ada.ClipKinds));
            Expect("P4 tag over the pool height", ada.TagHeight is { } th && Math.Abs(th - 1.7) < 1e-9, $"{ada.TagHeight}");

            // ---- F1..F4 foreign avatars (plan E4 Task 6, README "Placement world", F) ----
            await RemoteAvatars(mgr, dir);

            // Task 98 uses the same literal two-room cases as Core and the browser smoke.
            using var staleFixture = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(dir, "stale_positions.json")));
            foreach (bool own in new[] { false, true })
            {
                var check = mgr;
                check.PrepareAvatarPlacement = builder.PrepareAvatarArrival;
                foreach (var c in staleFixture.RootElement.GetProperty("cases").EnumerateArray())
                {
                    using var empty = JsonDocument.Parse("{\"characters\":[]}");
                    await check.Apply(empty.RootElement);
                    figureLines.Clear();
                    string name = own ? "Tess Vale" : "Room check";
                    using var map = JsonDocument.Parse(JsonSerializer.Serialize(new
                    {
                        avatar = own ? name : "", characters = new[] { new {
                            name, location_id = "loc-inn", room_id = "r-bed", pos = c.GetProperty("pos") } }
                    }));
                    if (own) inn.Fade.Snap(0);
                    await check.Apply(map.RootElement);
                    var expected = c.GetProperty("expected");
                    Fig(check, name, c.GetProperty("branch").GetString()!, expected.GetProperty("x").GetDouble(),
                        expected.GetProperty("y").GetDouble(), expected.GetProperty("z").GetDouble(), true);
                    for (int repeat = 0; repeat < 3; repeat++)
                    {
                        check.TickPlacement();
                        await check.Apply(map.RootElement);
                    }
                    Expect("P98 one diagnostic per stale point", figureLines.Count(l => l.Contains("outside room")) == c.GetProperty("logs").GetInt32(), string.Join("\n", figureLines));
                    Expect("P98 authoritative room unchanged", check.LastPlans[name].InRoom == "r-bed", "");
                }
            }

            return $"placement P1..P4 + F1..F4 + P98 ok (8 room-point/arrival cases, picks {picks})";
        }
        finally
        {
            if (mgr is not null && GodotObject.IsInstanceValid(mgr)) mgr.QueueFree();
            builder.Models?.FreeAll();
            world.QueueFree();
        }
    }

    /// <summary>
    /// F1..F4 (README "Placement world", F): two foreign avatars that report only on events — Rex glides and
    /// extrapolates, Sam stops, jumps and sits down. Frames of 1/60 s; Tess Vale stays the own avatar.
    /// </summary>
    private static async Task RemoteAvatars(FigureManager mgr, string dir)
    {
        const double Dt = 1.0 / 60;
        async Task Poll(string file)
        {
            using var doc = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(dir, file)));
            await mgr.Apply(doc.RootElement);
        }
        double maxJump = 0, samMaxX = double.NegativeInfinity;
        void Frames(int n)
        {
            for (int i = 0; i < n; i++)
            {
                var rex0 = mgr.Figures["Rex Roe"].Position;
                var sam0 = mgr.Figures["Sam Sloe"].Position;
                mgr.Tick(Dt);
                var rex1 = mgr.Figures["Rex Roe"].Position;
                var sam1 = mgr.Figures["Sam Sloe"].Position;
                maxJump = Math.Max(maxJump, Math.Max(Flat(rex0, rex1), Flat(sam0, sam1)));
                samMaxX = Math.Max(samMaxX, sam1.X);
            }
        }
        await Poll("remote_poll1.json");
        await Poll("remote_poll2.json");
        var rex = mgr.Figures["Rex Roe"];
        var sam = mgr.Figures["Sam Sloe"];
        Expect("F1 foreign avatars walk by their reports", rex.Remote is not null && sam.Remote is not null, "");
        Frames(60);
        NearX("F1 Rex 1.0 s after poll 2", rex, 11.5, 0.05);   // README F1: glide at clamp(1, 1.5, 3.5) = 1.5 m/s
        Expect("F1 Rex moving", rex.Moving, "");
        mgr.TickPlacement();   // the 1 Hz pass hands the SAME report again: nothing changes
        Frames(60);
        await Poll("remote_poll3.json");
        Frames(180);
        NearX("F1 Rex 5 s after poll 2", rex, 14.0, 0.05);
        Expect("F1 Rex stands", !rex.Moving, "");
        Near("F1 Rex on the ground g(14, 0)", rex.Position.Y, 14.0 / 32, 0.01);
        Expect("F1 no frame jump over 0.2 m", maxJump <= 0.2, $"{maxJump}");
        NearX("F2 Sam at the stop", sam, 14.0, 0.05);
        Expect("F2 Sam stands", !sam.Moving, "");
        Expect("F2 no extrapolation past the stop", samMaxX <= 14.0 + 1e-3, $"{samMaxX}");
        await Poll("remote_poll4.json");
        mgr.Tick(Dt);
        NearX("F3 Sam set in the same frame", sam, 44.0, 1e-3);
        mgr.Tick(1.0);
        NearX("F3 Sam stays (no velocity after a set)", sam, 44.0, 1e-3);
        await Poll("remote_poll5.json");
        mgr.Tick(Dt);
        Fig(mgr, "Sam Sloe", "seat", 63, 4.096875, 131, visible: true);
        Expect("F4 a seated foreign avatar is placed, not walked", sam.Remote is null, "");
        Expect("F4 Rex keeps his walk", rex.Remote is not null, "");
    }

    private static double Flat(Vector3 a, Vector3 b) => Math.Sqrt((a.X - b.X) * (a.X - b.X) + (a.Z - b.Z) * (a.Z - b.Z));

    private static void NearX(string what, Figure fig, double x, double tol)
        => Expect(what, Math.Abs(fig.Position.X - x) <= tol, $"got {fig.Position}, expected x {x} ±{tol}");

    private static void Fig(FigureManager mgr, string name, string rule, double x, double y, double z, bool visible)
    {
        var f = mgr.Figures[name];
        Expect($"{name} rule", f.Rule == rule, $"got {f.Rule}, expected {rule}");
        Expect($"{name} position", f.Position.DistanceTo(new Vector3((float)x, (float)y, (float)z)) < Tol,
               $"got {f.Position}, expected ({x}, {y}, {z})");
        Visible(mgr, name, visible);
    }

    private static void Visible(FigureManager mgr, string name, bool visible)
        => Expect($"{name} visible={visible}", mgr.Figures[name].Visible == visible, $"got {mgr.Figures[name].Visible}");

    private static void Facing(FigureManager mgr, string name, float yaw, double tiltDeg, double rollDeg)
    {
        var r = mgr.Figures[name].Rotation;
        float dy = Mathf.Wrap(r.Y - yaw, -Mathf.Pi, Mathf.Pi);
        Expect($"{name} facing", Math.Abs(dy) < 1e-3f && Math.Abs(r.X - Mathf.DegToRad((float)tiltDeg)) < 1e-4f
                                 && Math.Abs(r.Z - Mathf.DegToRad((float)rollDeg)) < 1e-4f,
               $"got {r}, expected yaw {yaw} tilt {tiltDeg} roll {rollDeg}");
    }

    private static void NearV(string what, Overview.Vec3 got, double x, double y, double z)
        => Expect(what, Math.Abs(got.X - x) < Tol && Math.Abs(got.Y - y) < Tol && Math.Abs(got.Z - z) < Tol,
                  $"got ({got.X}, {got.Y}, {got.Z}), expected ({x}, {y}, {z})");

    private static void Near(string what, double got, double want, double tol)
        => Expect(what, Math.Abs(got - want) < tol, $"got {got}, expected {want}");

    private static void Expect(string what, bool ok, string detail)
    {
        if (!ok) throw new InvalidOperationException($"placement {what}: {detail}");
    }
}
