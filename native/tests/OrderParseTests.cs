using System.Text.Json;
using System.Text.Json.Nodes;
using AnimaNative.Figures;
using AnimaNative.Orders;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// <see cref="OrderParse.From"/> on the wire form of plan E3 decision 2 (built by
/// <c>app/core/motion_orders.py::new_order</c>, Task 1): fields per actor, <c>flip_motion_s</c> missing while
/// <c>awaits</c> is set, <c>stand</c> per actor on a <c>cancel</c>. A missing id, an unknown <c>kind</c> or a
/// non-finite number yields <c>null</c>.
/// </summary>
public class OrderParseTests
{
    internal const string BedWire = """
        {"order_id":"run-1","revision":1,"seq":1,"kind":"prop_action","issued_motion_s":100,"eta_motion_s":103.2,
         "flip_motion_s":105.6,"deadline_motion_s":113.2,"status":"approaching","awaits":"","gait":"walk","speed_m_s":1.4,
         "target":{"location_id":"loc-o","room_id":"r-a","level":0,"floor_y":0,"placement_id":"bed-1","slot":0},
         "hint_route":[],"snap":false,
         "actors":[{"name":"Ona","role":"sleeper","clip_role":"a","height_cm":168,
                    "start":{"x":0,"y":0,"z":0,"yaw":90,"room_id":"r-a","level":0},
                    "access":{"x":2.8,"y":0,"z":0,"yaw":90},
                    "anchor":{"x":3.3,"y":0.45,"z":0,"yaw":90,"root_offset":0.1},
                    "entry_mode":"bridge",
                    "sequence":[{"step":"exit","pose_kind":"seat","pose_key":"sit_idle","nominal_s":1.2},
                                {"step":"walk","pose_kind":"","pose_key":"","nominal_s":0},
                                {"step":"entry","pose_kind":"lie","pose_key":"lie_down","nominal_s":2.4},
                                {"step":"loop","pose_kind":"lie","pose_key":"lie_idle","nominal_s":0}],
                    "reports_arrival":false}]}
        """;

    internal static JsonObject Wire() => JsonNode.Parse(BedWire)!.AsObject();

    internal static Order? Parse(JsonNode node)
    {
        using var doc = JsonDocument.Parse(node.ToJsonString());
        return OrderParse.From(doc.RootElement);
    }

    [Fact]
    public void ParsesTheWireForm()
    {
        var o = Parse(Wire())!;
        Assert.NotNull(o);
        Assert.Equal("run-1", o.Id);
        Assert.Equal(1, o.Revision);
        Assert.Equal(1L, o.Seq);
        Assert.Equal("prop_action", o.Kind);
        Assert.Equal(100, o.IssuedS);
        Assert.Equal(103.2, o.EtaS);
        Assert.Equal(105.6, o.FlipS);
        Assert.Equal(113.2, o.DeadlineS);
        Assert.Equal("approaching", o.Status);
        Assert.Equal("", o.Awaits);
        Assert.Equal("walk", o.Gait);
        Assert.Equal(1.4, o.SpeedMS);
        Assert.Equal("loc-o", o.LocationId);
        Assert.Equal("r-a", o.RoomId);
        Assert.Equal(0, o.Level);
        Assert.Null(o.Goal);
        Assert.Empty(o.HintRoute);
        Assert.False(o.Snap);
        Assert.False(o.IsLocal);
        var a = Assert.Single(o.Actors);
        Assert.Equal("Ona", a.Name);
        Assert.Equal("sleeper", a.Role);
        Assert.Equal("a", a.ClipRole);
        Assert.Equal(168, a.HeightCm);
        Assert.Equal(new OrderPoint(0, 0, 0, 90), a.Start);
        Assert.Equal("r-a", a.StartRoom);
        Assert.Equal(0, a.StartLevel);
        Assert.Equal(new OrderPoint(2.8, 0, 0, 90), a.Access);
        Assert.Equal(new OrderPoint(3.3, 0.45, 0, 90), a.Anchor);
        Assert.Equal(0.1, a.RootOffset);
        Assert.Equal("bridge", a.EntryMode);
        Assert.Equal(4, a.Sequence.Count);
        Assert.Equal(new OrderStep("exit", "seat", "sit_idle", 1.2), a.Sequence[0]);
        Assert.Equal(new OrderStep("loop", "lie", "lie_idle", 0), a.Sequence[3]);
        Assert.False(a.ReportsArrival);
        Assert.Null(a.Stand);
    }

    [Fact]
    public void AwaitsWithoutFlip()
    {
        var w = Wire();
        w["awaits"] = "reaction";
        w["status"] = "waiting";
        w.Remove("flip_motion_s");
        var o = Parse(w)!;
        Assert.NotNull(o);
        Assert.Equal("reaction", o.Awaits);
        Assert.Null(o.FlipS);
    }

    [Fact]
    public void CancelCarriesStandPerActor()
    {
        var w = Wire();
        w["kind"] = "cancel";
        w["order_id"] = "ord-c";
        w["snap"] = true;
        w["actors"]![0]!["stand"] = new JsonObject { ["x"] = 1, ["y"] = 0, ["z"] = 2, ["yaw"] = 180 };
        var o = Parse(w)!;
        Assert.Equal("cancel", o.Kind);
        Assert.True(o.Snap);
        Assert.Equal(new OrderPoint(1, 0, 2, 180), o.Actors[0].Stand);
    }

    [Fact]
    public void WalkTargetPointIsTheGoal()
    {
        var w = Wire();
        w["kind"] = "walk";
        w["target"] = new JsonObject { ["location_id"] = "loc-o", ["room_id"] = "r-b", ["level"] = 1, ["x"] = 5, ["y"] = 3, ["z"] = -2 };
        w["actors"]![0]!["access"] = null;
        w["actors"]![0]!["anchor"] = null;
        w["hint_route"] = new JsonArray(new JsonArray(1, 2), new JsonArray(3, 0, 4), new JsonObject { ["x"] = 5, ["z"] = 6 });
        var o = Parse(w)!;
        Assert.Equal(new OrderPoint(5, 3, -2, 0), o.Goal);
        Assert.Equal("r-b", o.RoomId);
        Assert.Equal(1, o.Level);
        Assert.Null(o.Actors[0].Access);
        Assert.Null(o.Actors[0].Anchor);
        Assert.Equal(new[] { new AnimaNative.Scatter.P2(1, 2), new AnimaNative.Scatter.P2(3, 4), new AnimaNative.Scatter.P2(5, 6) }, o.HintRoute);
    }

    [Fact]
    public void LocalIdIsLocal()
    {
        var w = Wire();
        w["order_id"] = "local:1";
        Assert.True(Parse(w)!.IsLocal);
    }

    [Fact]
    public void MissingIdIsNull()
    {
        var w = Wire();
        w.Remove("order_id");
        Assert.Null(Parse(w));
        w["order_id"] = "";
        Assert.Null(Parse(w));
    }

    [Fact]
    public void UnknownKindIsNull()
    {
        var w = Wire();
        w["kind"] = "teleport";
        Assert.Null(Parse(w));
        w.Remove("kind");
        Assert.Null(Parse(w));
    }

    [Fact]
    public void NonFiniteNumberIsNull()
    {
        // JSON has no NaN literal; 1e400 is valid JSON that overflows to infinity.
        string text = BedWire.Replace("\"eta_motion_s\":103.2", "\"eta_motion_s\":1e400");
        using (var doc = JsonDocument.Parse(text))
            Assert.Null(OrderParse.From(doc.RootElement));
        string actorText = BedWire.Replace("\"x\":2.8", "\"x\":-1e999");
        using (var doc = JsonDocument.Parse(actorText))
            Assert.Null(OrderParse.From(doc.RootElement));
    }

    [Fact]
    public void WrongTypesAreNull()
    {
        var w = Wire();
        w["speed_m_s"] = "1.4";
        Assert.Null(Parse(w));
        w = Wire();
        w["actors"]![0]!["start"]!["x"] = "0";
        Assert.Null(Parse(w));
        using var doc = JsonDocument.Parse("[1, 2]");
        Assert.Null(OrderParse.From(doc.RootElement));
    }

    [Fact]
    public void SpeedFollowsTheServerRule()
    {
        // motion_orders.new_order: a moving order needs speed > 0, a cancel may carry 0, never a negative speed.
        var w = Wire();
        w["speed_m_s"] = 0;
        Assert.Null(Parse(w));
        w["kind"] = "walk";
        Assert.Null(Parse(w));
        w["kind"] = "cancel";
        Assert.NotNull(Parse(w));
        w["speed_m_s"] = -1;
        Assert.Null(Parse(w));
    }

    /// <summary>The scene and pair blocks of plan E5 decision 2 (motion_orders.scene_block / pair_block / finale_entry).</summary>
    internal static void AddPairBlocks(JsonObject w, double tempo = 1)
    {
        w["scene"] = new JsonObject
        {
            ["scene_id"] = "pi-1", ["clip_key"] = "hug", ["tempo"] = tempo, ["clip_s"] = 0, ["clip_at_motion_s"] = 100,
            ["finales"] = new JsonObject(),
        };
        w["pair"] = new JsonObject
        {
            ["id"] = "pi-1", ["kind"] = "hug",
            ["anchor"] = new JsonObject { ["x"] = 3.3, ["z"] = 0, ["yaw"] = 1.5708, ["place_id"] = "" },
            ["loop"] = true, ["clip_duration_s"] = 2.533, ["loop_count"] = null,
        };
    }

    [Fact]
    public void TempoMustRunForward()
    {
        // A scene or finale tempo of 0 or less would stop or reverse the clip clock: the order is dropped.
        foreach (double bad in new[] { 0.0, -0.5 })
        {
            var w = PairWire();
            w["scene"]!["tempo"] = bad;
            Assert.Null(Parse(w));
            var f = PairWire();
            f["scene"]!["finales"] = new JsonObject
            {
                ["peak"] = new JsonObject { ["id"] = "f-7", ["kind"] = "hug-end", ["tempo"] = bad },
            };
            Assert.Null(Parse(f));
        }
        Assert.NotNull(Parse(PairWire()));
    }

    internal static JsonObject PairWire()
    {
        var w = Wire();
        w["kind"] = "pair";
        AddPairBlocks(w);
        return w;
    }

    [Fact]
    public void PairKindWithBlocksParses()
    {
        var w = PairWire();
        w["scene"]!["finales"] = new JsonObject
        {
            ["peak"] = new JsonObject
            {
                ["id"] = "f-7", ["kind"] = "hug-end", ["role"] = "b", ["alt"] = "wave", ["tempo"] = 0.5, ["duration_s"] = 3.2,
                ["loop_count"] = 2, ["started_motion_s"] = 104.5,
            },
        };
        w["pair"]!["anchor"]!["place_id"] = "bench-1";
        w["pair"]!["loop_count"] = 3;
        w["actors"]![0]!["held"] = true;
        w["actors"]![0]!["alt"] = "shy";
        var o = Parse(w)!;
        Assert.NotNull(o);
        Assert.Equal("pair", o.Kind);
        Assert.Equal(new OrderScene("pi-1", "hug", 1, 0, 100, o.Scene!.Finales), o.Scene);
        var f = Assert.Single(o.Scene.Finales);
        Assert.Equal(new OrderFinale("peak", "f-7", "hug-end", "b", "wave", 0.5, 3.2, 2, 104.5), f);
        Assert.Equal(new OrderPair("pi-1", "hug", 3.3, 0, 1.5708, "bench-1", true, 2.533, 3), o.Pair);
        Assert.True(o.Actors[0].Held);
        Assert.Equal("shy", o.Actors[0].Alt);
    }

    [Fact]
    public void PairBlockDefaults()
    {
        // place_id "" = the ground (null), loop_count null = none; a finale's null role = a solo clip, null count = 0.
        var w = PairWire();
        w["scene"]!["finales"] = new JsonObject
        {
            ["solo"] = new JsonObject { ["id"] = "f-1", ["kind"] = "k", ["role"] = null, ["alt"] = "", ["tempo"] = 1,
                                        ["duration_s"] = 1, ["loop_count"] = null, ["started_motion_s"] = 0 },
        };
        var o = Parse(w)!;
        Assert.Null(o.Pair!.PlaceId);
        Assert.Null(o.Pair.LoopCount);
        Assert.Null(o.Scene!.Finales[0].Role);
        Assert.Equal(0, o.Scene.Finales[0].LoopCount);
        Assert.False(o.Actors[0].Held);
        Assert.Equal("", o.Actors[0].Alt);
    }

    [Fact]
    public void PairKindNeedsBothBlocks()
    {
        var w = PairWire();
        w.Remove("scene");
        Assert.Null(Parse(w));
        w = PairWire();
        w.Remove("pair");
        Assert.Null(Parse(w));
        w = PairWire();
        w["pair"] = null;
        Assert.Null(Parse(w));
        w = PairWire();
        w["scene"] = "hug";
        Assert.Null(Parse(w));
    }

    [Fact]
    public void FurnitureOrderCarriesTheBlocks()
    {
        // Between Task 4 and Task 7 a furniture pair is a prop_action order with a pair block (review R1 W2).
        var w = Wire();
        OrderParseTests.AddPairBlocks(w);
        var o = Parse(w)!;
        Assert.Equal("prop_action", o.Kind);
        Assert.NotNull(o.Pair);
        Assert.NotNull(o.Scene);
        Assert.Null(Parse(Wire())!.Pair);
        Assert.Null(Parse(Wire())!.Scene);
    }

    /// <summary>
    /// A travel order (plan E6 decision 3, <c>motion_orders._travel_block</c>): the participant's block carries the whole
    /// route, a non-participant's view (decision 4, <c>motion_orders._travel_view</c>) the window instead.
    /// </summary>
    internal static JsonObject TravelWire()
    {
        var w = Wire();
        w["order_id"] = "trip-1";
        w["kind"] = "travel";
        w.Remove("target");
        w["target"] = new JsonObject { ["location_id"] = "loc-b", ["room_id"] = "", ["level"] = 0 };
        w["travel"] = JsonNode.Parse("""{"started_at_s":100,"waypoints":[[0,0,0],[10,0,10]],"cross_motion_s":108.5}""");
        return w;
    }

    [Fact]
    public void TravelWithBlockCarriesTheRoute()
    {
        var o = Parse(TravelWire())!;
        Assert.Equal("travel", o.Kind);
        var t = o.Travel!;
        Assert.False(t.IsWindow);
        Assert.Equal(100, t.StartedAtS);
        Assert.Equal(2, t.Points.Count);
        Assert.Equal((10.0, 0.0, 10.0), t.Points[1]);
        Assert.Equal(108.5, t.CrossS);
    }

    [Fact]
    public void TravelWithWindowIsAWindow()
    {
        var w = TravelWire();
        w["travel"] = JsonNode.Parse("""{"started_at_s":100,"window":[[3,0,3],[10,0,10],[10,10,20]]}""");
        var t = Parse(w)!.Travel!;
        Assert.True(t.IsWindow);
        Assert.Equal(3, t.Points.Count);
        Assert.Null(t.CrossS);
        // A window may hold one point (long after the arrival, travel_track [W5]).
        w["travel"] = JsonNode.Parse("""{"started_at_s":100,"window":[[10,10,20]]}""");
        Assert.Single(Parse(w)!.Travel!.Points);
    }

    [Fact]
    public void TravelWithoutRouteIsNull()
    {
        var w = TravelWire();
        w.Remove("travel");
        Assert.Null(Parse(w));
        w["travel"] = JsonNode.Parse("""{"started_at_s":100}""");
        Assert.Null(Parse(w));
        w["travel"] = JsonNode.Parse("""{"started_at_s":100,"waypoints":[[0,0,0]]}""");
        Assert.Null(Parse(w));
        w["travel"] = JsonNode.Parse("""{"started_at_s":100,"waypoints":[[0,0,0],[10,0]]}""");
        Assert.Null(Parse(w));
        w["travel"] = JsonNode.Parse("""{"started_at_s":100,"waypoints":[[0,0,5],[10,0,4]]}""");
        Assert.Null(Parse(w));
        w["travel"] = JsonNode.Parse("""{"waypoints":[[0,0,0],[10,0,10]]}""");
        Assert.Null(Parse(w));
        w["travel"] = JsonNode.Parse("""{"started_at_s":100,"window":[]}""");
        Assert.Null(Parse(w));
        // Any other kind carries no travel block.
        Assert.Null(Parse(Wire())!.Travel);
    }

    internal static JsonObject ValidDropletsEffectJson() => new()
    {
        ["type"] = "droplets",
        ["bone"] = "mixamorig:RightHand",
        ["axis"] = new JsonArray(0, 1, 0),
        ["pulses_s"] = new JsonArray(0.4, 0.9, 1.5),
        ["count"] = 30,
        ["speed_m_s"] = 2.2,
        ["decay"] = 0.8,
        ["spread_deg"] = 12,
        ["size_m"] = 0.006,
        ["color"] = "#f2efe6",
        ["gloss"] = 0.8,
        ["stick_s"] = 20,
        ["run_m"] = 0.03,
    };

    private static JsonObject PairWireWithFinale(double durationS = 3.2, JsonNode? effects = null, bool includeKey = true)
    {
        var w = PairWire();
        var finale = new JsonObject
        {
            ["id"] = "f-fx",
            ["kind"] = "hug-end",
            ["role"] = "a",
            ["alt"] = "",
            ["tempo"] = 1.0,
            ["duration_s"] = durationS,
            ["loop_count"] = 1,
            ["started_motion_s"] = 100.0,
        };
        if (includeKey)
            finale["effects"] = effects;
        w["scene"]!["finales"] = new JsonObject { ["Ona"] = finale };
        return w;
    }

    [Fact]
    public void FinaleEffectsAbsentOrEmptyListIsEmpty()
    {
        var absent = Parse(PairWireWithFinale(includeKey: false))!;
        Assert.NotNull(absent);
        Assert.Empty(absent.Scene!.Finales[0].Effects);

        var empty = Parse(PairWireWithFinale(effects: new JsonArray()))!;
        Assert.NotNull(empty);
        Assert.Empty(empty.Scene!.Finales[0].Effects);

        var nullKey = Parse(PairWireWithFinale(effects: null))!;
        Assert.NotNull(nullKey);
        Assert.Empty(nullKey.Scene!.Finales[0].Effects);
    }

    [Fact]
    public void ValidFinaleDropletsEffectParses()
    {
        var w = PairWireWithFinale(durationS: 3.2, effects: new JsonArray(ValidDropletsEffectJson()));
        var o = Parse(w)!;
        Assert.NotNull(o);
        var fx = Assert.Single(o.Scene!.Finales[0].Effects);
        Assert.Equal("droplets", fx.Type);
        Assert.Equal("mixamorig:RightHand", fx.Bone);
        Assert.Equal(new V3(0, 1, 0), fx.Axis);
        Assert.Equal(new[] { 0.4, 0.9, 1.5 }, fx.PulsesS);
        Assert.Equal(30, fx.Count);
        Assert.Equal(2.2, fx.SpeedMS);
        Assert.Equal(0.8, fx.Decay);
        Assert.Equal(12, fx.SpreadDeg);
        Assert.Equal(0.006, fx.SizeM);
        Assert.Equal("#f2efe6", fx.Color);
        Assert.Equal(0.8, fx.Gloss);
        Assert.Equal(20, fx.StickS);
        Assert.Equal(0.03, fx.RunM);
    }

    [Fact]
    public void InvalidFinaleEffectsAreSkippedWithoutFailingTheOrder()
    {
        static JsonObject Bad(System.Action<JsonObject> mutate)
        {
            var obj = ValidDropletsEffectJson();
            mutate(obj);
            return obj;
        }

        var invalidCases = new JsonNode?[]
        {
            "not-an-object",
            Bad(x => x["type"] = "sparks"),
            Bad(x => x["bone"] = ""),
            Bad(x => x["bone"] = new string('b', 81)),
            Bad(x => x["axis"] = new JsonArray(0, 0, 0)),
            Bad(x => x["axis"] = new JsonArray(0, 1)),
            Bad(x => x["pulses_s"] = new JsonArray()),
            Bad(x => x["pulses_s"] = new JsonArray(0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2)),
            Bad(x => x["pulses_s"] = new JsonArray(0.9, 0.4)),
            Bad(x => x["pulses_s"] = new JsonArray(-0.1, 0.4)),
            Bad(x => x["pulses_s"] = new JsonArray(0.4, 3.5)),   // > duration_s (3.2)
            Bad(x => x["count"] = 0),
            Bad(x => x["count"] = 121),
            Bad(x => x["count"] = 12.5),
            Bad(x => x["speed_m_s"] = 0.05),
            Bad(x => x["speed_m_s"] = 8.5),
            Bad(x => x["decay"] = 0.2),
            Bad(x => x["decay"] = 1.1),
            Bad(x => x["spread_deg"] = -1),
            Bad(x => x["spread_deg"] = 61),
            Bad(x => x["size_m"] = 0.0005),
            Bad(x => x["size_m"] = 0.04),
            Bad(x => x["color"] = "#fff"),
            Bad(x => x["color"] = "f2efe6"),
            Bad(x => x["color"] = "#12345g"),
            Bad(x => x["gloss"] = -0.1),
            Bad(x => x["gloss"] = 1.1),
            Bad(x => x["stick_s"] = 0.5),
            Bad(x => x["stick_s"] = 301),
            Bad(x => x["run_m"] = -0.01),
            Bad(x => x["run_m"] = 0.25),
        };

        foreach (var bad in invalidCases)
        {
            var single = Parse(PairWireWithFinale(durationS: 3.2, effects: new JsonArray(bad?.DeepClone())));
            Assert.NotNull(single);
            Assert.Empty(single!.Scene!.Finales[0].Effects);
        }

        // Mixed list: invalid entries skipped, valid entry retained.
        var mixed = new JsonArray(
            Bad(x => x["type"] = "unknown"),
            ValidDropletsEffectJson(),
            Bad(x => x["speed_m_s"] = 99));
        var parsedMixed = Parse(PairWireWithFinale(durationS: 3.2, effects: mixed))!;
        Assert.NotNull(parsedMixed);
        Assert.Single(parsedMixed.Scene!.Finales[0].Effects);

        // Non-array effects field is ignored rather than dropping the order.
        var wrongEffectsContainer = Parse(PairWireWithFinale(durationS: 3.2, effects: "bad"))!;
        Assert.NotNull(wrongEffectsContainer);
        Assert.Empty(wrongEffectsContainer.Scene!.Finales[0].Effects);
    }
}
