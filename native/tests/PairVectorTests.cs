using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json.Nodes;
using AnimaNative.Figures;
using AnimaNative.Orders;
using AnimaNative.Overview;
using AnimaNative.Scatter;
using AnimaNative.Scene;
using AnimaNative.Tests.Vectors;
using Xunit;
using static AnimaNative.Tests.ScatterVectorAdapters;

namespace AnimaNative.Tests;

/// <summary>
/// The adapters of the browser scene's deleted pairVectorDispatch.mjs (Task 32), mirrored for the native ports:
/// <code>
///   TS fn                   C#                                     shape translation
///   sceneClockValue         SceneClock.Accept, ops, ClipT/PhaseOf  {scene {tempo, clipS, clipAtS}, acceptAt, motionNow, running,
///                                                                  frozen, ops [{at, startAt} | {at, frozen} | {at, tempo}],
///                                                                  readAt, loop, clipDurationS}, 'clipT' | 'phase'; a tempo op
///                                                                  is a revision of the same scene (SceneClock.Revise)
///   isPairClipName          PairClip.IsPairClipName
///   extractPairRootPath     PairClip.ExtractRootPath (/100)        tracks {name, times, values} → {times, xz}
///   pairRootPathValue       BridgeTravel.RootPathAt                ({times, xz}, t, 'x' | 'z')
///   pairRoomStandY          FigureStands.RoomStandY                the tile: centre, roomFloors [[id, {hull, declared}]],
///                                                                  roomCenters [[id, [x, y, z]]], surfaces (always [])
///   pairPlacementValue      PairPlay.Place                         the source smoke's NPC: clip handshake__a, duration 2,
///                                                                  loop (the clock does not enter); root stub = data.root;
///                                                                  seat = slot 0 of seatSlots (null = unknown place); room
///                                                                  stand = roomStandY(tile, room, x − ax, z − az); ground = terrainY
///   anchorFigureBindValue   FigureBind.Anchor                      {min, max, height, initialPosition, initialScale} →
///                                                                  {scale, position, min, max}; the initial pose is reset
///                                                                  by the routine (owned), so it does not enter
/// </code>
/// </summary>
internal static class PairVectorAdapters
{
    private static double N(JsonNode? n) => VectorCompare.Num(n);

    private static double? NumOpt(JsonObject o, string key)
        => o.TryGetPropertyValue(key, out var v) && v is not null ? N(v) : null;

    private static bool Flag(JsonNode? n) => n?.GetValue<bool>() ?? false;

    /// <summary>The scene of the vector, under one id and clip key (a tempo op revises the same scene).</summary>
    private static OrderScene Scene(JsonObject s, double tempo)
        => new("S", "k", tempo, N(s["clipS"]), N(s["clipAtS"]), Array.Empty<OrderFinale>());

    /// <summary>One clock through its accept and ops, read at <c>readAt</c>: the clip seconds or the phase.</summary>
    public static JsonNode? SceneClockValue(JsonNode? node, JsonNode? field)
    {
        var d = (JsonObject)node!;
        var s = (JsonObject)d["scene"]!;
        var clock = SceneClock.Accept(Scene(s, N(s["tempo"])), N(d["acceptAt"]), N(d["motionNow"]), Flag(d["frozen"]), Flag(d["running"]));
        foreach (var op in (JsonArray)d["ops"]!)
        {
            var o = (JsonObject)op!;
            double at = N(o["at"]);
            if (o["startAt"] is { } start) clock.StartAt(N(start));
            else if (o["frozen"] is { } frozen) clock.SetFrozen(frozen.GetValue<bool>(), at);
            else if (o["tempo"] is { } tempo) clock.Revise(Scene(s, N(tempo)), at);
            else throw new ArgumentException("Unknown scene clock op");
        }
        double t = clock.ClipT(N(d["readAt"]));
        return Str(field) switch
        {
            "clipT" => t,
            "phase" => SceneClock.PhaseOf(t, d["loop"]!.GetValue<bool>(), N(d["clipDurationS"])),
            var f => throw new ArgumentException($"Unknown scene clock field {f}"),
        };
    }

    private static float[] Floats(JsonNode? n) => ((JsonArray)n!).Select(v => (float)N(v)).ToArray();

    public static FigureStands Tile(JsonNode? node)
    {
        var t = (JsonObject)node!;
        if (((JsonArray)t["surfaces"]!).Count > 0) throw new ArgumentException("tile surfaces are not part of the pair vectors");
        var c = (JsonArray)t["center"]!;
        var stands = new FigureStands { Frame = new TileFrame(new Vec3(N(c[0]), N(c[1]), N(c[2])), 0) };
        foreach (var entry in (JsonArray)t["roomFloors"]!)
        {
            var e = (JsonArray)entry!;
            var f = (JsonObject)e[1]!;
            var hull = ((JsonArray)f["hull"]!).Select(p => new P2(N(p![0]), N(p[1]))).ToList();
            stands.RoomFloors.Add(new KeyValuePair<string, RoomFloor>(Str(e[0]), new RoomFloor { Hull = hull, Declared = NumOpt(f, "declared") }));
        }
        foreach (var entry in (JsonArray)t["roomCenters"]!)
        {
            var e = (JsonArray)entry!;
            var p = (JsonArray)e[1]!;
            stands.RoomCenters[Str(e[0])] = new Vec3(N(p[0]), N(p[1]), N(p[2]));
        }
        return stands;
    }

    /// <summary>The source smoke's one NPC in a pair, one 1/30 s tick through the production clock and placement.</summary>
    public static V3 Placement(JsonNode? node)
    {
        var d = (JsonObject)node!;
        var anchor = (JsonObject)d["anchor"]!;
        var stands = Tile(d["tile"]);
        string? room = d["room"] is { } r ? Str(r) : null;
        var play = new PairPlay
        {
            Id = "p1", Clip = d["clip"] is { } clip ? Str(clip) : "handshake__a",
            Anchor = new PairAnchor(N(anchor["x"]), N(anchor["z"]), N(anchor["yaw"]), d["placeId"] is { } pid ? Str(pid) : null),
            ClipDuration = 2, Loop = true,
        };
        var root = (JsonObject)d["root"]!;
        double? seatY = d["seatSlots"] is JsonArray slots ? N(slots[0]!["y"]) : null;
        double terrain = N(d["terrainY"]);
        return play.Place((N(root["x"]), N(root["z"])), (_, _, _) => seatY,
                          (x, z) => room is null ? null : stands.RoomStandY(room, x - play.Anchor.X, z - play.Anchor.Z),
                          (_, _) => terrain);
    }

    public static JsonNode? Axis(V3 v, JsonNode? field) => Str(field) switch
    {
        "x" => v.X,
        "y" => v.Y,
        "z" => v.Z,
        var f => throw new ArgumentException($"Unknown axis {f}"),
    };

    private static V3 Vec(JsonNode? n) => new(N(n![0]), N(n[1]), N(n[2]));

    private static JsonArray Arr(V3 v) => new(v.X, v.Y, v.Z);

    public static JsonObject AnchorBind(JsonNode? node)
    {
        var d = (JsonObject)node!;
        V3 min = Vec(d["min"]), max = Vec(d["max"]);
        var (k, pos) = FigureBind.Anchor(min, max, N(d["height"]));
        return new JsonObject
        {
            ["scale"] = k, ["position"] = Arr(pos), ["min"] = Arr(min * k + pos), ["max"] = Arr(max * k + pos),
        };
    }

    public static readonly Dictionary<string, Func<JsonArray, JsonNode?>> Dispatch = new()
    {
        ["sceneClockValue"] = a => SceneClockValue(Arity(a, 2, 2)[0], a[1]),
        ["isPairClipName"] = a => PairClip.IsPairClipName(Str(Arity(a, 1, 1)[0])),
        ["extractPairRootPath"] = a =>
        {
            var tracks = ((JsonArray)Arity(a, 1, 1)[0]!).Select(t => new PairTrack(Str(t!["name"]), Floats(t["times"]), Floats(t["values"])));
            var path = PairClip.ExtractRootPath(tracks);
            return new JsonObject
            {
                ["times"] = new JsonArray(path.Times.Select(v => (JsonNode?)(double)v).ToArray()),
                ["xz"] = new JsonArray(path.Xz.Select(v => (JsonNode?)(double)v).ToArray()),
            };
        },
        ["pairRootPathValue"] = a =>
        {
            Arity(a, 3, 3);
            var p = BridgeTravel.RootPathAt(new RootPath(Floats(a[0]!["times"]), Floats(a[0]!["xz"])), N(a[1]));
            return Str(a[2]) switch
            {
                "x" => p.X,
                "z" => p.Z,
                var f => throw new ArgumentException($"Unknown axis {f}"),
            };
        },
        ["pairRoomStandY"] = a =>
        {
            Arity(a, 4, 4);
            return Tile(a[0]).RoomStandY(Str(a[1]), N(a[2]), N(a[3]));
        },
        ["pairPlacementValue"] = a => Axis(Placement(Arity(a, 2, 2)[0]), a[1]),
        ["anchorFigureBindValue"] = a => AnchorBind(Arity(a, 1, 1)[0]),
    };
}

/// <summary>shared/test-vectors/group_role_points.json (G3; hand derivations: scripts/smoke_group_role_points.py).</summary>
public class GroupRolePointVectorTests
{
    private static readonly Lazy<VectorFile> File = new(() => VectorFile.Load("group_role_points"));
    public static TheoryData<string> Cases => VectorFile.Labels("group_role_points");

    [Theory]
    [MemberData(nameof(Cases))]
    public void Case(string label) => File.Value.AssertCase(label, PairVectorAdapters.Dispatch);

    [Fact]
    public void EveryFunctionIsDispatched() => Assert.Empty(File.Value.MissingFunctions(PairVectorAdapters.Dispatch));
}

/// <summary>shared/test-vectors/pair_clip_phase.json (hand derivations: native/tests/Derivations/pair_realtime.md).</summary>
public class PairClipPhaseVectorTests
{
    private static readonly Lazy<VectorFile> File = new(() => VectorFile.Load("pair_clip_phase"));
    public static TheoryData<string> Cases => VectorFile.Labels("pair_clip_phase");

    [Theory]
    [MemberData(nameof(Cases))]
    public void Case(string label) => File.Value.AssertCase(label, PairVectorAdapters.Dispatch);

    [Fact]
    public void EveryFunctionIsDispatched() => Assert.Empty(File.Value.MissingFunctions(PairVectorAdapters.Dispatch));
}

/// <summary>shared/test-vectors/pair_clip_geometry.json (hand derivations: native/tests/Derivations/clip_pair.md).</summary>
public class PairClipGeometryVectorTests
{
    private static readonly Lazy<VectorFile> File = new(() => VectorFile.Load("pair_clip_geometry"));
    public static TheoryData<string> Cases => VectorFile.Labels("pair_clip_geometry");

    [Theory]
    [MemberData(nameof(Cases))]
    public void Case(string label) => File.Value.AssertCase(label, PairVectorAdapters.Dispatch);

    [Fact]
    public void EveryFunctionIsDispatched() => Assert.Empty(File.Value.MissingFunctions(PairVectorAdapters.Dispatch));
}

/// <summary>shared/test-vectors/pair_height.json (hand derivations: native/tests/Derivations/pair_storey.md).</summary>
public class PairHeightVectorTests
{
    private static readonly Lazy<VectorFile> File = new(() => VectorFile.Load("pair_height"));
    public static TheoryData<string> Cases => VectorFile.Labels("pair_height");

    [Theory]
    [MemberData(nameof(Cases))]
    public void Case(string label) => File.Value.AssertCase(label, PairVectorAdapters.Dispatch);

    [Fact]
    public void EveryFunctionIsDispatched() => Assert.Empty(File.Value.MissingFunctions(PairVectorAdapters.Dispatch));
}

/// <summary>shared/test-vectors/figure_normalisation.json (hand derivations: native/tests/Derivations/figure_normalisation.md).</summary>
public class FigureNormalisationVectorTests
{
    private static readonly Lazy<VectorFile> File = new(() => VectorFile.Load("figure_normalisation"));
    public static TheoryData<string> Cases => VectorFile.Labels("figure_normalisation");

    [Theory]
    [MemberData(nameof(Cases))]
    public void Case(string label) => File.Value.AssertCase(label, PairVectorAdapters.Dispatch);

    [Fact]
    public void EveryFunctionIsDispatched() => Assert.Empty(File.Value.MissingFunctions(PairVectorAdapters.Dispatch));
}

/// <summary>
/// The runtime rules around the vectors (npcs.ts <c>adoptInteraction</c>, <c>tickInteraction</c>; figures.ts
/// <c>playPair</c>'s resync), every number derived by hand here.
/// </summary>
public class PairPlayTests
{
    /// <summary>A pair order (A plays role a, B role b with <paramref name="alt"/>) as the server publishes it.</summary>
    private static Order PairOrder(string id = "p1", bool loop = true, double dur = 2, double ax = 10, double az = 22, double yaw = 0,
                                   string alt = "", double tempo = 1)
    {
        string json = System.Text.Json.JsonSerializer.Serialize(new
        {
            order_id = "ord-" + id, revision = 1, seq = 1, kind = "pair", issued_motion_s = 0, eta_motion_s = 0, deadline_motion_s = 10,
            status = "active", awaits = "", gait = "walk", speed_m_s = 1.4,
            actors = new object[]
            {
                new { name = "A", clip_role = "a", start = new { x = 9, y = 0, z = 22 } },
                new { name = "B", clip_role = "b", alt, start = new { x = 11, y = 0, z = 22 } },
            },
            scene = new { scene_id = "s-" + id, clip_key = "greeting-hug", tempo, clip_s = 0, clip_at_motion_s = 0 },
            pair = new { id, kind = "greeting-hug", anchor = new { x = ax, z = az, yaw }, loop, clip_duration_s = dur },
        });
        using var doc = System.Text.Json.JsonDocument.Parse(json);
        return OrderParse.From(doc.RootElement)!;
    }

    private static SceneClock Running(Order o, double clientNow, double motionNow)
        => SceneClock.Accept(o.Scene!, clientNow, motionNow, false, true);

    [Fact]
    public void BothHalvesReadTheOrdersOneClock()
    {
        // Accepted active at client 5, motion 3 (clip_s 0 @ 0, tempo 1): the clock stands at 3 and runs on the client clock.
        var o = PairOrder();
        var clock = Running(o, 5, 3);
        var a = PairPlay.From(o, o.Actors[0], clock);
        var b = PairPlay.From(o, o.Actors[1], clock);
        Assert.Equal("greeting-hug__a", a.Clip);
        Assert.Equal("greeting-hug__b", b.Base);
        Assert.Equal("s-p1", a.SceneId);
        Assert.Equal(new Dictionary<string, string> { ["a"] = "A", ["b"] = "B" }, a.Roles);
        Assert.Equal(new PairAnchor(10, 22, 0, null), a.Anchor);
        // 0.5 s later: 3.5; in a 2 s cycle the phase is 1.5 — the same for both halves (lockstep).
        Assert.Equal(3.5, a.ClipTAt(5.5), 12);
        Assert.Equal(1.5, a.Phase(5.5), 12);
        Assert.Equal(a.Phase(5.5), b.Phase(5.5), 12);
        // A one-shot holds its end: 3.5 > 2 → 2.
        var once = PairOrder(id: "p2", loop: false);
        Assert.Equal(2, PairPlay.From(once, once.Actors[0], Running(once, 5, 3)).Phase(5.5), 12);
        // A hand-built play without a clock stands at phase 0 and tempo 1.
        var bare = new PairPlay { Id = "x", Clip = "greeting-hug__a", ClipDuration = 2, Loop = true };
        Assert.Equal(0, bare.Phase(9), 12);
        Assert.Equal(1, bare.Tempo, 12);
    }

    [Fact]
    public void FreezeAndTempoComeFromTheClockNotFromPolls()
    {
        // tempo 0.5, accepted running at client 0 / motion 4 (clip_s 0 @ 0): 4 · 0.5 = 2. One second later 2.5, phase 0.5.
        var o = PairOrder(tempo: 0.5);
        var clock = Running(o, 0, 4);
        var p = PairPlay.From(o, o.Actors[0], clock);
        Assert.Equal(0.5, p.Tempo, 12);
        Assert.Equal(2.5, p.ClipTAt(1), 12);
        Assert.Equal(0.5, p.Phase(1), 12);
        // Frozen from 1 to 3: the clock holds 2.5.
        clock.SetFrozen(true, 1);
        Assert.Equal(2.5, p.ClipTAt(3), 12);
        clock.SetFrozen(false, 3);
        // A revision at 3 with tempo 1 opens a section at 2.5: 0.5 s later 3.0. Its clip_s is never read.
        clock.Revise(o.Scene! with { Tempo = 1, ClipS = 9 }, 3);
        Assert.Equal(1, p.Tempo, 12);
        Assert.Equal(3.0, p.ClipTAt(3.5), 12);
        // Another clip key (a pose switch in the same scene) restarts at 0 at the revision: 0.25 s later 0.25.
        clock.Revise(o.Scene! with { ClipKey = "greeting-handshake", Tempo = 1 }, 4);
        Assert.Equal(0.25, p.ClipTAt(4.25), 12);
    }

    [Fact]
    public void WorldmapInteractionIsThePlayStateOnly()
    {
        // A row's old clock fields (elapsed_s, clip_s, tempo, rate) are not read any more: the block is who plays what where.
        using var map = System.Text.Json.JsonDocument.Parse(System.Text.Json.JsonSerializer.Serialize(new { characters = new[] {
            new { name = "B", interaction = new { id = "p1", kind = "greeting-hug", role = "b", alt = "wave",
                anchor = new { x = 10, z = 22, yaw = 0 }, elapsed_s = 9, clip_s = 1.25, tempo = 0.5, rate = 1, loop = true, clip_duration_s = 2 } }
        }}));
        var it = CharacterRow.ParseList(map.RootElement)[0].Interaction!;
        Assert.Equal(new PairInteraction("p1", "greeting-hug", "b", it.Members, new PairAnchor(10, 22, 0, null), 2, true) { Alt = "wave" }, it);
        Assert.Equal("greeting-hug__b~wave", it.Clip);
    }

    [Fact]
    public void PlacementLadderSeatRoomGround()
    {
        var o = PairOrder(yaw: Math.PI / 2);
        var p = PairPlay.From(o, o.Actors[0], Running(o, 0, 0));
        // yaw π/2: c = 0, s = 1 → root (0.3, 0.1) → (10 + 0.1, 22 − 0.3) = (10.1, 21.7).
        var ground = p.Place((0.3, 0.1), (_, _, _) => 9, (_, _) => 5, (_, _) => 1);
        Assert.Equal(10.1, ground.X, 12);
        Assert.Equal(21.7, ground.Z, 12);
        Assert.Equal(5, ground.Y, 12);   // no place named: the room's stand
        Assert.Equal(1, p.Place((0, 0), (_, _, _) => 9, (_, _) => null, (_, _) => 1).Y, 12);
        p.Anchor = p.Anchor with { PlaceId = "sofa" };
        Assert.Equal(9, p.Place((0, 0), (_, _, _) => 9, (_, _) => 5, (_, _) => 1).Y, 12);
        Assert.Equal(5, p.Place((0, 0), (_, _, _) => null, (_, _) => 5, (_, _) => 1).Y, 12);
    }

    [Theory]
    [InlineData("wave", "greeting-hug__b~wave")]
    [InlineData("", "greeting-hug__b")]
    public void TheActorsAltSelectsTheAlternativeHalf(string alt, string clip)
    {
        var o = PairOrder(alt: alt);
        var play = PairPlay.From(o, o.Actors[1], Running(o, 0, 3));
        Assert.Equal(clip, play.Clip);
        Assert.Equal("greeting-hug__b", play.Base);
        Assert.Equal(1, play.Phase(0), 9);
        Assert.Equal(new PairAnchor(10, 22, 0, null), play.Anchor);
    }

    [Fact]
    public void NativeRootPathIsInMetresAlready()
    {
        // Godot's FBX import yields metres (the handshake's constant hips x −0.366742 m = the browser's −36.6742 cm / 100).
        var path = PairClip.ExtractRootPath(new[] { new PairTrack("mixamorig_Hips.position", new float[] { 0 }, new[] { -0.366742f, 1.12f, 0f }) }, 1);
        Assert.Equal(-0.366742, path.Xz[0], 6);
        Assert.Equal(0, path.Xz[1], 12);
    }

    [Fact]
    public void BodyOffsetCentresAndGrounds()
    {
        // A box x 0.1…0.5, y −0.3…0.55, z −0.2…0 at scale 2: centre (0.3, −0.1) → offset (−0.6, 0.6, 0.2).
        var o = FigureBind.Offset(new V3(0.1, -0.3, -0.2), new V3(0.5, 0.55, 0), 2);
        Assert.Equal(-0.6, o.X, 12);
        Assert.Equal(0.6, o.Y, 12);
        Assert.Equal(0.2, o.Z, 12);
    }
}

/// <summary>G2b: <c>interaction.members</c> (role → name, own figure included) replaces <c>partner</c>.</summary>
public class PairMembersTests
{
    private static PairInteraction? Interaction(string members) =>
        CharacterRow.ParseList(System.Text.Json.JsonDocument.Parse(
            "{\"characters\":[{\"name\":\"Bob\",\"location_id\":\"l\",\"interaction\":{\"id\":\"p\",\"kind\":\"greeting-hug\",\"role\":\"b\","
            + members + "\"anchor\":{\"x\":1,\"z\":2,\"yaw\":0}}}]}").RootElement).Single().Interaction;

    [Fact]
    public void MembersCarryEveryRoleIncludingTheOwnFigure()
    {
        var it = Interaction("\"members\":{\"a\":\"Ann\",\"b\":\"Bob\"},")!;
        Assert.Equal(new Dictionary<string, string> { ["a"] = "Ann", ["b"] = "Bob" }, it.Members);
        Assert.Equal("Ann", it.Members.Single(m => m.Key != it.Role).Value);
    }

    [Fact]
    public void MissingOrMalformedMembersAreEmptyAndNonStringNamesDropped()
    {
        Assert.Empty(Interaction("")!.Members);
        Assert.Empty(Interaction("\"members\":[\"Ann\"],")!.Members);
        Assert.Equal(new Dictionary<string, string> { ["b"] = "Bob" }, Interaction("\"members\":{\"a\":7,\"b\":\"Bob\"},")!.Members);
    }
}
