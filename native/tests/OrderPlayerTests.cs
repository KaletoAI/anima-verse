using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json.Nodes;
using AnimaNative.Nav;
using AnimaNative.Orders;
using AnimaNative.Overview;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>No clip loaded: every phase lasts its nominal seconds.</summary>
internal sealed class NominalClips : IClipDurations
{
    public static readonly NominalClips Instance = new();

    public double? Seconds(string step, string poseKind, string poseKey) => null;
}

/// <summary>A link ride for the tests: answers Begin with a fixed state, then follows a script of poll answers.</summary>
internal sealed class FakeRide : ILinkRide
{
    private readonly LinkRideState _begin;
    private readonly int _requestedPolls;
    private NavLink? _link;
    private int _polls;

    public FakeRide(string kind, LinkRideState begin, int requestedPolls = 0)
    {
        Kind = kind;
        _begin = begin;
        _requestedPolls = requestedPolls;
    }

    public string Kind { get; }

    public int Begins { get; private set; }

    public int Aborts { get; private set; }

    public LinkRideState Begin(string actor, NavLink link)
    {
        Begins++;
        _link = link;
        _polls = 0;
        return _begin;
    }

    /// <summary>Requested for the scripted number of polls, then rides straight to the link end at the given speed.</summary>
    public LinkRideState Poll(ref Vec3 pos, double dt, double speedMS)
    {
        if (_link is null) return LinkRideState.Refused;
        if (_polls++ < _requestedPolls) return LinkRideState.Requested;
        var end = _link.End;
        double dx = end.X - pos.X, dy = end.Y - pos.Y, dz = end.Z - pos.Z, d = Math.Sqrt(dx * dx + dy * dy + dz * dz);
        double step = speedMS * dt;
        if (d <= step + 1e-9)
        {
            pos = end;
            return LinkRideState.Done;
        }
        pos = new Vec3(pos.X + dx / d * step, pos.Y + dy / d * step, pos.Z + dz / d * step);
        return LinkRideState.Riding;
    }

    public void Abort() => Aborts++;
}

/// <summary>
/// Drives one <see cref="OrderPlayer"/> frame by frame at 1/60 s (client clock = frame / 60). Actions "at t" happen
/// before the tick of the frame at t. The motion clock runs with the client clock from the first accept on.
/// Records the first frame of each state and every event with its frame time.
/// </summary>
internal sealed class OrderHarness
{
    public const double Dt = 1.0 / 60;

    public readonly OrderPlayer Player;
    public readonly List<(OrderState State, double T)> States = new();
    public readonly List<(string Event, double T)> Events = new();
    public readonly List<OrderFrame> Frames = new();
    private readonly IPathProvider? _nav;
    private int _k;
    private double? _motion0;

    public OrderHarness(IPathProvider? nav, IReadOnlyDictionary<string, ILinkRide>? rides = null,
                        IClipDurations? clips = null, string actor = "Ona")
    {
        _nav = nav;
        Player = new OrderPlayer(actor, clips ?? NominalClips.Instance, rides ?? new Dictionary<string, ILinkRide>());
    }

    /// <summary>The client time of the next frame.</summary>
    public double Now => _k / 60.0;

    public OrderFrame? Last => Frames.Count > 0 ? Frames[^1] : null;

    /// <summary>Accept at <see cref="Now"/>; the first accept sets the motion clock so that motion − issued = lag.</summary>
    public bool Accept(Order order, double lag = 0)
    {
        _motion0 ??= order.IssuedS + lag - Now;
        var actor = order.Actors.First(a => a.Name == "Ona" || order.Actors.Count == 1);
        var shown = Last?.Position ?? new Vec3(actor.Start.X, actor.Start.Y, actor.Start.Z);
        return Player.Accept(order, Now, MotionNow, shown, Last?.YawDeg ?? actor.Start.YawDeg);
    }

    public double MotionNow => (_motion0 ?? 0) + Now;

    public OrderFrame Tick()
    {
        double now = Now;
        var f = Player.Tick(now, _nav);
        if (Frames.Count == 0 || Frames[^1].State != f.State)
            States.Add((f.State, now));
        foreach (var e in f.Events)
            Events.Add((e, now));
        Frames.Add(f);
        _k++;
        return f;
    }

    /// <summary>Ticks every frame strictly before t.</summary>
    public void RunBefore(double t)
    {
        while (Now < t - 1e-9) Tick();
    }

    /// <summary>Ticks every frame up to and including t; returns the frame at t.</summary>
    public OrderFrame RunThrough(double t)
    {
        OrderFrame? f = null;
        while (Now <= t + 1e-9) f = Tick();
        return f ?? Last!;
    }

    public static FakePathProvider Floor() => new FakePathProvider().Mesh(-10, -10, 10, 10);
}

/// <summary>
/// The order player on the hand derivation native/tests/Derivations/order_chain.md (free floor, path = straight
/// line, exit 1.2 s, speed 1.4 m/s, entry 2.4 s, path 2.8 m = 2.0 s): one test per derivation case.
/// </summary>
public class OrderPlayerTests
{
    private const double Frame = 1.0 / 60 + 1e-6;

    internal static Order Bed(Action<JsonObject>? edit = null)
    {
        var w = OrderParseTests.Wire();
        edit?.Invoke(w);
        return OrderParseTests.Parse(w) ?? throw new InvalidOperationException("fixture order does not parse");
    }

    private static JsonArray Seq(params (string Step, string Kind, string Key, double Nominal)[] steps)
        => new(steps.Select(s => (JsonNode)new JsonObject
        {
            ["step"] = s.Step, ["pose_kind"] = s.Kind, ["pose_key"] = s.Key, ["nominal_s"] = s.Nominal,
        }).ToArray());

    private static void AssertStates(OrderHarness h, params (OrderState State, double T)[] expected)
    {
        Assert.True(expected.Length == h.States.Count,
                    $"states: {string.Join(", ", h.States.Select(s => $"{s.State}@{s.T:F4}"))}");
        for (int i = 0; i < expected.Length; i++)
        {
            Assert.Equal(expected[i].State, h.States[i].State);
            Assert.True(Math.Abs(expected[i].T - h.States[i].T) <= Frame,
                        $"{expected[i].State}: expected t {expected[i].T}, got {h.States[i].T}");
        }
    }

    private static double EventTime(OrderHarness h, string name)
        => h.Events.First(e => e.Event == name).T;

    [Fact]
    public void fresh()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(), lag: 0.5));
        h.RunThrough(8);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.Entry, 3.2), (OrderState.Loop, 5.6));
        Assert.Equal(0 - 0.5, h.Player.IssuedLocal, 9);
        var loop = h.Last!;
        Assert.Equal("lie_idle", loop.PoseKey);
        Assert.Equal(3.3, loop.Position.X, 6);
        Assert.Equal(0.45, loop.Position.Y, 6);
    }

    [Fact]
    public void mid_walk()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(), lag: 2.5));
        var first = h.Tick();
        Assert.Equal(OrderState.Walk, first.State);
        Assert.Equal(1.82, h.Player.WalkedM, 6);
        Assert.Equal(1.82, first.Position.X, 6);
        h.RunThrough(5);
        AssertStates(h, (OrderState.Walk, 0), (OrderState.Entry, 0.7), (OrderState.Loop, 3.1));
    }

    [Fact]
    public void mid_entry()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(), lag: 4.0));
        var first = h.Tick();
        Assert.Equal(OrderState.Entry, first.State);
        Assert.Equal(0.8, first.PhaseTime, 6);
        Assert.Equal("lie_down", first.PoseKey);
        h.RunThrough(3);
        AssertStates(h, (OrderState.Entry, 0), (OrderState.Loop, 1.6));
    }

    [Fact]
    public void late_active()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(), lag: 7.0));
        h.RunThrough(3);
        AssertStates(h, (OrderState.Loop, 0));
        Assert.Equal(3.3, h.Frames[0].Position.X, 6);
        Assert.Contains("loop_started", h.Frames[0].Events);

        var active = new OrderHarness(OrderHarness.Floor());
        Assert.True(active.Accept(Bed(w => w["status"] = "active"), lag: 0));
        active.RunThrough(3);
        AssertStates(active, (OrderState.Loop, 0));
        Assert.DoesNotContain(active.Events, e => e.Event == "entry_started");
    }

    [Fact]
    public void poll_noop()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(), lag: 0));
        double issued = h.Player.IssuedLocal;
        foreach (double t in new[] { 1.0, 3.0, 5.0 })
        {
            h.RunBefore(t);
            var state = h.Player.State;
            var repeat = Bed(w =>
            {
                w["actors"]![0]!["start"]!["x"] = 0.4;
                w["actors"]![0]!["access"]!["x"] = 2.2;
            });
            Assert.False(h.Accept(repeat, 0));
            Assert.Equal(state, h.Player.State);
            Assert.Equal(issued, h.Player.IssuedLocal);
        }
        h.RunThrough(8);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.Entry, 3.2), (OrderState.Loop, 5.6));
        Assert.Equal(2.8, h.Frames.First(f => f.State == OrderState.Entry).Position.X, 6);
    }

    [Fact]
    public void revision_shift()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(), lag: 0));
        h.RunThrough(2.0);
        double walked = h.Player.WalkedM;
        Assert.Equal(1.12, walked, 6);
        var rev = Bed(w =>
        {
            w["revision"] = 2;
            foreach (var key in new[] { "issued_motion_s", "eta_motion_s", "flip_motion_s", "deadline_motion_s" })
                w[key] = w[key]!.GetValue<double>() + 30;
        });
        Assert.True(h.Accept(rev, 0));
        Assert.Equal(OrderState.Walk, h.Player.State);
        Assert.Equal(walked, h.Player.WalkedM);
        Assert.Equal(0, h.Player.IssuedLocal);
        Assert.Equal(2, h.Player.Current!.Revision);
        h.RunThrough(8);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.Entry, 3.2), (OrderState.Loop, 5.6));
    }

    private static Order Cancel(string id, double issued, Action<JsonObject>? edit = null) => Bed(w =>
    {
        w["order_id"] = id;
        w["kind"] = "cancel";
        w["status"] = "ended";
        w["issued_motion_s"] = issued;
        w["eta_motion_s"] = issued;
        w["flip_motion_s"] = issued + 1;
        w["deadline_motion_s"] = issued + 10;
        var a = w["actors"]![0]!.AsObject();
        a["sequence"] = Seq(("exit", "seat", "sit_idle", 1.0));
        a["stand"] = new JsonObject { ["x"] = 1, ["y"] = 0, ["z"] = 1, ["yaw"] = 0 };
        edit?.Invoke(w);
    });

    [Fact]
    public void new_id_from_walk()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(), lag: 0));
        h.RunBefore(2.5);
        Assert.True(h.Accept(Cancel("ord-c", 102.5)));
        h.RunThrough(6);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.Abort, 2.5), (OrderState.Idle, 2.5 + 1 / 60.0));
        Assert.Equal(2.5, EventTime(h, "aborted"), 6);
        Assert.Equal("ord-c", h.Player.Current!.Id);
    }

    [Fact]
    public void new_id_from_walk_snap_cancel()
    {
        // A teleport (cancel with snap, motion_orders.cancel_for(snap=True)) during the walk: the chain aborts at once ON
        // the cancel's stand (1, 0, 1), not where the walk was (plan E4 decision 5b: the one hard snap of spec 6).
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(), lag: 0));
        h.RunBefore(2.5);
        Assert.True(h.Accept(Cancel("ord-c", 102.5, w => w["snap"] = true)));
        h.RunThrough(6);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.Abort, 2.5), (OrderState.Idle, 2.5 + 1 / 60.0));
        var abort = h.Frames.First(f => f.State == OrderState.Abort);
        Assert.Equal(1, abort.Position.X, 6);
        Assert.Equal(1, abort.Position.Z, 6);
    }

    [Fact]
    public void new_id_from_loop()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(), lag: 0));
        h.RunBefore(6.0);
        Assert.Equal(OrderState.Loop, h.Player.State);
        var next = Bed(w =>
        {
            w["order_id"] = "run-2";
            w["issued_motion_s"] = 106;
            w["eta_motion_s"] = 108;
            w["flip_motion_s"] = 109.5;
            var a = w["actors"]![0]!.AsObject();
            a["start"] = new JsonObject { ["x"] = 2.8, ["y"] = 0, ["z"] = 0, ["yaw"] = 0, ["room_id"] = "r-a", ["level"] = 0 };
            a["access"] = new JsonObject { ["x"] = 2.8, ["y"] = 0, ["z"] = 1.4, ["yaw"] = 0 };
            a["anchor"] = new JsonObject { ["x"] = 2.8, ["y"] = 0.45, ["z"] = 1.9, ["yaw"] = 0, ["root_offset"] = 0 };
            a["sequence"] = Seq(("exit", "seat", "sit_idle", 1.0), ("walk", "", "", 0), ("entry", "seat", "sit_down", 1.5),
                                ("loop", "seat", "sit_idle", 0));
        });
        Assert.True(h.Accept(next));
        var exit = h.Tick();
        Assert.Equal(OrderState.Exit, exit.State);
        Assert.Equal("exit", exit.PhaseStep);
        Assert.Equal("lie", h.Player.PhasePoseKind); // the pose kind of the running loop, not of the new sequence
        Assert.Equal("lie_idle", exit.PoseKey);
        h.RunThrough(12);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.Entry, 3.2), (OrderState.Loop, 5.6),
                     (OrderState.Exit, 6.0), (OrderState.Walk, 7.0), (OrderState.Entry, 8.0), (OrderState.Loop, 9.5));
    }

    [Fact]
    public void new_id_from_loop_cancel()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(), lag: 0));
        h.RunBefore(6.0);
        Assert.True(h.Accept(Cancel("ord-c", 106)));
        var exit = h.Tick();
        Assert.Equal(OrderState.Exit, exit.State);
        Assert.Equal("lie", h.Player.PhasePoseKind);
        h.RunThrough(9);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.Entry, 3.2), (OrderState.Loop, 5.6),
                     (OrderState.Exit, 6.0), (OrderState.Abort, 7.0), (OrderState.Idle, 7.0 + 1 / 60.0));
        var abort = h.Frames.First(f => f.State == OrderState.Abort);
        Assert.Equal(1, abort.Position.X, 6);
        Assert.Equal(1, abort.Position.Z, 6);
    }

    [Fact]
    public void new_id_from_loop_held()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(), lag: 0));
        h.RunBefore(6.0);
        var follow = Bed(w =>
        {
            w["order_id"] = "run-3";
            w["issued_motion_s"] = 106;
            w["eta_motion_s"] = 106;
            w["flip_motion_s"] = 106;
            w["status"] = "entering";
            w["actors"]![0]!["sequence"] = Seq(("loop", "lie", "lie_side", 0));
        });
        Assert.True(h.Accept(follow));
        var f = h.Tick();
        Assert.Equal(OrderState.Loop, f.State);
        Assert.Equal("lie_side", f.PoseKey);
        h.RunThrough(9);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.Entry, 3.2), (OrderState.Loop, 5.6));
        Assert.DoesNotContain(h.Frames.Skip(360), x => x.State == OrderState.Exit);
    }

    [Fact]
    public void cancel_without_figure_keeps_order()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(), lag: 0));
        h.RunBefore(6.0);
        var other = Cancel("ord-c", 106, w => w["actors"]![0]!["name"] = "Uli");
        Assert.False(h.Accept(other));
        h.RunThrough(9);
        Assert.Equal("run-1", h.Player.Current!.Id);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.Entry, 3.2), (OrderState.Loop, 5.6));
    }

    [Fact]
    public void refused()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(), lag: 0));
        h.RunBefore(0.8);
        h.Player.Refuse("slot_taken");
        h.RunThrough(8);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Abort, 0.8), (OrderState.Idle, 0.8 + 1 / 60.0));
        Assert.Equal(0.8, EventTime(h, "aborted"), 6);
    }

    [Fact]
    public void awaits()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        var waiting = Bed(w =>
        {
            w["awaits"] = "reaction";
            w["status"] = "waiting";
            w.Remove("flip_motion_s");
        });
        Assert.True(h.Accept(waiting, lag: 0));
        h.RunBefore(4.0);
        Assert.Equal(OrderState.WaitAccess, h.Player.State);
        Assert.Equal(2.8, h.Last!.Position.X, 6);
        var granted = Bed(w =>
        {
            w["revision"] = 2;
            w["status"] = "entering";
            w["flip_motion_s"] = 106.4;
        });
        Assert.True(h.Accept(granted));
        h.RunThrough(8);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.WaitAccess, 3.2), (OrderState.Entry, 4.0),
                     (OrderState.Loop, 6.4));
        Assert.Equal(4.0, h.States[3].T, 9);
    }

    [Fact]
    public void heal()
    {
        // A wall across the path: the hole x in (1.0, 1.5) over the whole floor depth.
        var nav = OrderHarness.Floor().Hole(1.0, -10, 1.5, 10);
        var h = new OrderHarness(nav);
        Assert.True(h.Accept(Bed(), lag: 0));
        h.RunThrough(14);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.Entry, 10.6), (OrderState.Loop, 13.0));
        Assert.Equal(355 / 60.0, EventTime(h, "stuck"), 6);
        Assert.Equal(10.6, EventTime(h, "healed"), 6);
        Assert.Equal(1.0, h.Frames[630].Position.X, 6); // held at the wall
        var entry = h.Frames.First(f => f.State == OrderState.Entry);
        Assert.Equal(2.8, entry.Position.X, 6);
        Assert.DoesNotContain(h.Events, e => e.Event == "arrived_access");
    }

    [Fact]
    public void frozen()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(), lag: 0));
        h.RunBefore(2.0);
        h.Player.SetFrozen(true, h.Now);
        var f = h.Tick();
        Assert.Equal(OrderState.Frozen, f.State);
        Assert.Equal(1.12, h.Player.WalkedM, 6);
        h.RunBefore(5.0);
        h.Player.SetFrozen(false, h.Now);
        var resumed = h.Tick();
        Assert.Equal(OrderState.Walk, resumed.State);
        Assert.Equal(1.12, h.Player.WalkedM, 6);
        h.RunThrough(10);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.Frozen, 2.0), (OrderState.Walk, 5.0),
                     (OrderState.Entry, 6.2), (OrderState.Loop, 8.6));
        Assert.Equal(0, h.Player.IssuedLocal);
    }

    private static Order Local(string id = "local:1", double issued = 100) => Bed(w =>
    {
        w["order_id"] = id;
        w["seq"] = 0;
        w["issued_motion_s"] = issued;
        w["actors"]![0]!["sequence"] = Seq(("walk", "", "", 0), ("entry", "lie", "lie_down", 2.4), ("loop", "lie", "lie_idle", 0));
    });

    private static Order Server(string id, double accessDz, double anchorDz = 0) => Bed(w =>
    {
        w["order_id"] = id;
        w["seq"] = 3;
        w["issued_motion_s"] = 100.6;
        var a = w["actors"]![0]!.AsObject();
        a["sequence"] = Seq(("walk", "", "", 0), ("entry", "lie", "lie_down", 2.4), ("loop", "lie", "lie_idle", 0));
        a["access"]!["z"] = accessDz;
        a["anchor"]!["z"] = anchorDz;
    });

    [Fact]
    public void local_adopt()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Local(), lag: 0));
        h.RunBefore(0.6);
        var state = h.Player.State;
        double walked = h.Player.WalkedM, issued = h.Player.IssuedLocal;
        Assert.Equal(OrderState.Walk, state);
        Assert.True(h.Accept(Server("run-1", 0.3)));
        Assert.Equal("run-1", h.Player.Current!.Id);
        Assert.Equal(issued, h.Player.IssuedLocal);
        Assert.Equal(state, h.Player.State);
        Assert.Equal(walked, h.Player.WalkedM);
        Assert.Equal(new Vec3(2.8, 0, 0.3), h.Player.WalkGoal);
        var arrive = h.RunThrough(3);
        Assert.Equal(OrderState.Entry, h.Player.State);
        Assert.Equal(0.3, arrive.Position.Z, 6);
    }

    [Fact]
    public void local_adopt_within_tolerance_keeps_goal()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Local(), lag: 0));
        h.RunBefore(0.6);
        Assert.True(h.Accept(Server("run-1", 0.1)));
        Assert.Equal("run-1", h.Player.Current!.Id);
        Assert.Equal(new Vec3(2.8, 0, 0), h.Player.WalkGoal);
        Assert.Equal(0, h.Player.IssuedLocal);
    }

    [Fact]
    public void local_adopt_other_target_is_a_new_order()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Local(), lag: 0));
        h.RunBefore(0.6);
        Assert.True(h.Accept(Server("run-2", 2.0, anchorDz: 2.0)));
        Assert.Equal("run-2", h.Player.Current!.Id);
        Assert.Equal(0.6, h.Player.IssuedLocal, 9); // case 1: a new clock (lag 0 at t 0.6)
        Assert.Equal(0, h.Player.WalkedM);
        Assert.Equal(OrderState.Walk, h.Player.State);
    }

    /// <summary>The server's furniture PAIR order (plan E5 Task 7): kind pair with its blocks, a furniture run's execution id.</summary>
    private static Order ServerPair(string id, double accessDz, double anchorDz = 0) => Bed(w =>
    {
        w["order_id"] = id;
        w["seq"] = 3;
        w["issued_motion_s"] = 100.6;
        w["kind"] = "pair";
        w["target"]!["execution_id"] = id;
        OrderParseTests.AddPairBlocks(w);
        var a = w["actors"]![0]!.AsObject();
        a["sequence"] = Seq(("walk", "", "", 0), ("entry", "lie", "lie_down", 2.4), ("loop", "lie", "lie_idle", 0));
        a["access"]!["z"] = accessDz;
        a["anchor"]!["z"] = anchorDz;
    });

    [Fact]
    public void LocalPropActionAdoptedByPairOrder()
    {
        // Plan E5 Task 7: a furniture pair is published as kind pair. The avatar's click walks a local prop_action order;
        // the server's pair order for the same location and anchor (access 0.3 m off, as local_adopt) adopts it in place
        // (Revise): same IssuedLocal, state and walked length, only the walk goal moves to (2.8, 0, 0.3). Its pair block
        // makes the arrival wait at the access for the joint start (WaitAccess, no entry), as every pair order.
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Local(), lag: 0));
        h.RunBefore(0.6);
        var state = h.Player.State;
        double walked = h.Player.WalkedM, issued = h.Player.IssuedLocal;
        Assert.Equal(OrderState.Walk, state);
        Assert.True(h.Accept(ServerPair("run-1", 0.3)));
        Assert.Equal("run-1", h.Player.Current!.Id);
        Assert.Equal("pair", h.Player.Current.Kind);
        Assert.Equal(issued, h.Player.IssuedLocal);
        Assert.Equal(state, h.Player.State);
        Assert.Equal(walked, h.Player.WalkedM);
        Assert.Equal(new Vec3(2.8, 0, 0.3), h.Player.WalkGoal);
        var arrive = h.RunThrough(3);
        Assert.Equal(OrderState.WaitAccess, h.Player.State);
        Assert.DoesNotContain(h.Events, e => e.Event is "entry_started" or "loop_started");
        Assert.Equal(0.3, arrive.Position.Z, 6);

        // Another anchor (2 m off) is another target: case 1, a new clock at the accept (lag 0 at t 0.6), nothing walked.
        var other = new OrderHarness(OrderHarness.Floor());
        Assert.True(other.Accept(Local(), lag: 0));
        other.RunBefore(0.6);
        Assert.True(other.Accept(ServerPair("run-2", 2.0, anchorDz: 2.0)));
        Assert.Equal("run-2", other.Player.Current!.Id);
        Assert.Equal(0.6, other.Player.IssuedLocal, 9);
        Assert.Equal(0, other.Player.WalkedM);
    }

    [Fact]
    public void row_without_order()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(w => w["seq"] = 7), lag: 0));
        h.RunBefore(6.0);
        Assert.Equal(OrderState.Loop, h.Player.State);
        h.Player.RowWithoutOrder(7, h.Now);
        var f = h.Tick();
        Assert.Equal(OrderState.Idle, f.State);
        Assert.Contains("ended", f.Events);
        h.RunThrough(7);
        Assert.Equal(1, h.Events.Count(e => e.Event == "ended"));
        h.Player.RowWithoutOrder(7, h.Now); // a second row without order changes nothing
        Assert.Empty(h.Tick().Events);
    }

    [Fact]
    public void row_without_order_stale()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(w => w["seq"] = 7), lag: 0));
        h.RunThrough(2.0);
        double walked = h.Player.WalkedM;
        h.Player.RowWithoutOrder(6, h.Now);
        Assert.Equal(OrderState.Walk, h.Player.State);
        Assert.Equal(walked, h.Player.WalkedM);
        Assert.DoesNotContain("ended", h.Tick().Events);
        h.RunThrough(8);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.Entry, 3.2), (OrderState.Loop, 5.6));
    }

    [Fact]
    public void row_without_order_local()
    {
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Local(), lag: 0));
        h.RunThrough(1.0);
        h.Player.RowWithoutOrder(99, h.Now);
        Assert.Equal(OrderState.Walk, h.Player.State);
        h.RunThrough(5);
        AssertStates(h, (OrderState.Walk, 0), (OrderState.Entry, 2.0), (OrderState.Loop, 4.4));
    }

    private static (FakePathProvider Nav, Order Order) StairsCase()
    {
        // Ground floor y 0 for x < 3, upper floor y 3 from x 3; a stair link from (1, 0, 0) to (3, 3, 0).
        var nav = new FakePathProvider { HeightAt = (x, _) => x >= 3 ? 3 : 0 }.Mesh(-10, -10, 10, 10);
        var linkStart = new Vec3(1, 0, 0);
        var linkEnd = new Vec3(3, 3, 0);
        nav.Answer(new Vec3(0, 0, 0), new Vec3(4, 3, 0), new[] { new Vec3(0, 0, 0), linkStart, linkEnd, new Vec3(4, 3, 0) },
                   new ulong[] { 0, NavLinkOwner.Stairs(0), 0, 0 }, 1 + Math.Sqrt(13) + 1);
        var order = Bed(w =>
        {
            var a = w["actors"]![0]!.AsObject();
            a["access"] = new JsonObject { ["x"] = 4, ["y"] = 3, ["z"] = 0, ["yaw"] = 90 };
            a["anchor"] = new JsonObject { ["x"] = 4.5, ["y"] = 3.45, ["z"] = 0, ["yaw"] = 90, ["root_offset"] = 0 };
            a["sequence"] = Seq(("walk", "", "", 0), ("entry", "lie", "lie_down", 2.4), ("loop", "lie", "lie_idle", 0));
        });
        return (nav, order);
    }

    [Fact]
    public void link_refused()
    {
        var (nav, order) = StairsCase();
        var ride = new FakeRide("stairs", LinkRideState.Refused);
        var h = new OrderHarness(nav, new Dictionary<string, ILinkRide> { ["stairs"] = ride });
        Assert.True(h.Accept(order, lag: 0));
        h.RunThrough(3);
        AssertStates(h, (OrderState.Walk, 0), (OrderState.Abort, 43 / 60.0), (OrderState.Idle, 44 / 60.0));
        var abort = h.Frames.First(f => f.State == OrderState.Abort);
        Assert.Contains("link_refused", abort.Events);
        Assert.Equal(1, abort.Position.X, 6);
        Assert.Equal(0, abort.Position.Y, 6);
        Assert.Equal(1, ride.Begins);
    }

    [Fact]
    public void link_ride_requested_waits_at_the_foot()
    {
        var (nav, order) = StairsCase();
        var ride = new FakeRide("stairs", LinkRideState.Requested, requestedPolls: 30);
        var h = new OrderHarness(nav, new Dictionary<string, ILinkRide> { ["stairs"] = ride });
        Assert.True(h.Accept(order, lag: 0));
        h.RunThrough(1.0);
        Assert.Equal(OrderState.Walk, h.Player.State);
        Assert.Equal(1, h.Last!.Position.X, 6); // waiting at the link foot while the ride is requested
        h.RunThrough(8);
        Assert.Equal(1, ride.Begins);
        Assert.Contains(h.Events, e => e.Event == "arrived_access");
        Assert.DoesNotContain(h.Events, e => e.Event == "stuck");
        var entry = h.Frames.First(f => f.State == OrderState.Entry);
        Assert.Equal(4, entry.Position.X, 6);
        Assert.Equal(3, entry.Position.Y, 6);
    }

    [Fact]
    public void link_ride_aborts_on_a_new_order()
    {
        var (nav, order) = StairsCase();
        var ride = new FakeRide("stairs", LinkRideState.Riding);
        var h = new OrderHarness(nav, new Dictionary<string, ILinkRide> { ["stairs"] = ride });
        Assert.True(h.Accept(order, lag: 0));
        h.RunBefore(1.0);
        Assert.Equal(1, ride.Begins);
        Assert.True(h.Accept(Cancel("ord-c", 101)));
        Assert.Equal(1, ride.Aborts);
    }

    private sealed class LongExit : IClipDurations
    {
        public double? Seconds(string step, string poseKind, string poseKey) => step == "exit" ? 2.0 : null;
    }

    private sealed class LieDownClip : IClipDurations
    {
        public double? Seconds(string step, string poseKind, string poseKey) => step == "entry" ? 4.067 : null;
    }

    [Fact]
    public void direct_entry_is_a_switch_in_place()
    {
        // docs/schnittstellen-3d.md § A11b: entry_mode "direct" = an entry of nominal 0 s, no walk, no exit. The pose rules
        // name a 4.067 s lie-down clip for the entry pose (LieDownClip), which must NOT stretch it: the chain is Loop at
        // t 0, on the anchor (3.3, 0.45, 0), yaw 90 — never the access (2.8, 0, 0) — with entry_started and loop_started in
        // the same first frame. Before 2026-12-18 it played Entry [0; 4.067) on the access, then Loop at 4.067.
        var h = new OrderHarness(OrderHarness.Floor(), clips: new LieDownClip());
        Assert.True(h.Accept(Bed(w =>
        {
            w["eta_motion_s"] = 100; w["flip_motion_s"] = 100.023;
            var a = w["actors"]![0]!.AsObject();
            a["entry_mode"] = "direct";
            a["start"] = new JsonObject { ["x"] = 3.3, ["y"] = 0, ["z"] = 0, ["yaw"] = null, ["room_id"] = "r-a", ["level"] = 0 };
            a["sequence"] = Seq(("entry", "lie", "lie_idle", 0), ("loop", "lie", "lie_idle", 0));
        }), lag: 0));
        h.RunThrough(5);
        AssertStates(h, (OrderState.Loop, 0));
        var first = h.Frames[0];
        Assert.Contains("entry_started", first.Events);
        Assert.Contains("loop_started", first.Events);
        Assert.All(h.Frames, f => Assert.Equal(3.3, f.Position.X, 6));
        Assert.Equal(0.45, first.Position.Y, 6);
        Assert.Equal(90, first.YawDeg, 6);
    }

    [Fact]
    public void clip_duration_overrides_nominal()
    {
        var h = new OrderHarness(OrderHarness.Floor(), clips: new LongExit());
        Assert.True(h.Accept(Bed(), lag: 0));
        h.RunThrough(8);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 2.0), (OrderState.Entry, 4.0), (OrderState.Loop, 6.4));
    }

    [Fact]
    public void walk_order_ends_at_the_goal()
    {
        var h = new OrderHarness(null);
        var walk = Bed(w =>
        {
            w["kind"] = "walk";
            w["target"] = new JsonObject { ["location_id"] = "loc-o", ["room_id"] = "r-a", ["level"] = 0, ["x"] = 0, ["y"] = 0, ["z"] = 2.8 };
            var a = w["actors"]![0]!.AsObject();
            a["access"] = null;
            a["anchor"] = null;
            a["sequence"] = Seq(("walk", "", "", 0), ("loop", "stand", "idle", 0));
        });
        Assert.True(h.Accept(walk, lag: 0));
        h.RunThrough(3);
        AssertStates(h, (OrderState.Walk, 0), (OrderState.Loop, 2.0));
        Assert.Equal(2.8, h.Last!.Position.Z, 6);
        Assert.Equal(0, h.Last!.YawDeg, 6); // walked along +z: atan2(0, 1) = 0
    }

    [Fact]
    public void no_path_waits_for_the_heal()
    {
        // The map's path ends 1.8 m short of the access (more than NavRoutePlanner.UnreachableM): no plan, the figure
        // stands where the exit left it until heal rule 2 blends it onto the access at flip + 5 = 10.6.
        var nav = OrderHarness.Floor().Answer(new Vec3(0, 0, 0), new Vec3(2.8, 0, 0),
                                              new[] { new Vec3(0, 0, 0), new Vec3(1, 0, 0) }, new ulong[] { 0, 0 }, 1);
        var h = new OrderHarness(nav);
        Assert.True(h.Accept(Bed(), lag: 0));
        h.RunThrough(14);
        Assert.Equal(1.2, EventTime(h, "no_path"), 6);
        Assert.Equal(1, h.Events.Count(e => e.Event == "no_path"));
        Assert.Equal(0, h.Frames[600].Position.X, 6);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.Entry, 10.6), (OrderState.Loop, 13.0));
    }

    [Fact]
    public void local_aborted_then_server_order_is_a_new_order()
    {
        // Review minor 1: an aborted local order is not running; the matching server order is case 1 and plays.
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Local(), lag: 0));
        h.RunBefore(0.6);
        h.Player.Refuse("slot_taken");
        Assert.Equal(OrderState.Abort, h.Player.State);
        Assert.True(h.Accept(Server("run-1", 0.3)));
        Assert.Equal("run-1", h.Player.Current!.Id);
        Assert.Equal(0.6, h.Player.IssuedLocal, 9); // a new clock: issued 100.6 = motion now, lag 0 at t 0.6
        Assert.Equal(OrderState.Walk, h.Tick().State);
        h.RunThrough(5);
        Assert.Contains(h.Events, e => e.Event == "entry_started");
    }

    [Fact]
    public void access_on_another_storey_is_no_path()
    {
        // Review minor 3: the floor mesh has only height 0; an access at y 3 has no mesh on its storey, the closest
        // map point (2.8, 0, 0) is 3 m below it (>= 1.5) -> no_path at 1.2, no walk onto the wrong storey.
        var h = new OrderHarness(OrderHarness.Floor());
        var up = Bed(w => w["actors"]![0]!["access"] = new JsonObject { ["x"] = 2.8, ["y"] = 3, ["z"] = 0, ["yaw"] = 90 });
        Assert.True(h.Accept(up, lag: 0));
        h.RunThrough(3);
        Assert.Equal(1.2, EventTime(h, "no_path"), 6);
        Assert.Equal(0, h.Last!.Position.X, 6);
    }

    [Fact]
    public void revision_changes_the_walking_speed()
    {
        // Review minor 4: revision 2 at t 2.0 doubles the speed to 2.8 m/s. Before the frame at 2.0 the figure has
        // walked (119/60 - 1.2) * 1.4 = 1.09667 m; the remaining 1.70333 m take 1.70333 / 2.8 = 0.60833 s from
        // 119/60 -> arrival 2.59167 (frame 2.6), Loop 2.59167 + 2.4 = 4.99167 (frame 5.0).
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(), lag: 0));
        h.RunBefore(2.0);
        Assert.True(h.Accept(Bed(w =>
        {
            w["revision"] = 2;
            w["speed_m_s"] = 2.8;
        })));
        h.RunThrough(6);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.Entry, 2.6), (OrderState.Loop, 5.0));
    }

    // ---- pair orders (plan E5 Task 3, decision 4): the chain of order_chain.md with a pair block ------------------

    private static Order PairOrder(Action<JsonObject>? edit = null)
        => Bed(w =>
        {
            w["kind"] = "pair";
            OrderParseTests.AddPairBlocks(w);
            edit?.Invoke(w);
        });

    [Fact]
    public void pair_waits_at_the_access()
    {
        // Exit [0; 1.2), walk [1.2; 3.2): arrival 3.2 -> WaitAccess and arrived_access, no entry. No joint start: the
        // heal rule 2 (flip 5.6 + 5 = 10.6) never fires for a pair order — the joint start owns the late walker.
        foreach (var kind in new[] { "pair", "prop_action" })
        {
            var h = new OrderHarness(OrderHarness.Floor());
            Assert.True(h.Accept(PairOrder(w => w["kind"] = kind), lag: 0));
            Assert.Null(h.Player.ArrivedAt);
            h.RunThrough(12);
            AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.WaitAccess, 3.2));
            Assert.Equal(3.2, EventTime(h, "arrived_access"), 2);
            Assert.Equal(3.2, h.Player.ArrivedAt!.Value, 6);
            Assert.Equal(3.2, h.Player.ArrivedLocal!.Value, 6);
            Assert.False(h.Player.JointStarted);
            Assert.DoesNotContain(h.Events, e => e.Event is "entry_started" or "loop_started" or "healed");
            Assert.Equal(2.8, h.Last!.Position.X, 6);
            Assert.Equal(90, h.Last.YawDeg, 6); // faces the anchor (3.3, 0)
        }
    }

    [Fact]
    public void pair_joint_start_begins_the_entry()
    {
        // StartJoint(5) while waiting: entry [5; 7.4), loop from 7.4.
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(PairOrder(), lag: 0));
        h.RunBefore(5);
        h.Player.StartJoint(5, h.Now);
        Assert.True(h.Player.JointStarted);
        h.RunThrough(8);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.WaitAccess, 3.2), (OrderState.Entry, 5),
                     (OrderState.Loop, 7.4));
        Assert.Equal(5, EventTime(h, "entry_started"), 6);
        Assert.Equal(3.3, h.Last!.Position.X, 6);
    }

    [Fact]
    public void pair_joint_start_without_entry_starts_the_loop()
    {
        // entry_s = 0 (a free pair: no entry step): StartJoint(5) -> loop_started at 5 on the anchor.
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(PairOrder(w => w["actors"]![0]!["sequence"] = Seq(("exit", "seat", "sit_idle", 1.2),
                                                                              ("walk", "", "", 0), ("loop", "lie", "lie_idle", 0))), lag: 0));
        h.RunBefore(5);
        h.Player.StartJoint(5, h.Now);
        h.RunThrough(6);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.WaitAccess, 3.2), (OrderState.Loop, 5));
        Assert.Equal(5, EventTime(h, "loop_started"), 6);
        Assert.DoesNotContain(h.Events, e => e.Event == "entry_started");
        Assert.Equal(3.3, h.Last!.Position.X, 6);
    }

    [Fact]
    public void pair_joint_start_heals_a_walker()
    {
        // StartJoint(2) while walking (x = 0.8 * 1.4 = 1.12 at 2.0): healed onto the access (2.8), entry [2; 4.4).
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(PairOrder(), lag: 0));
        h.RunBefore(2);
        h.Player.StartJoint(2, h.Now);
        var f = h.Tick();
        Assert.Equal(OrderState.Entry, f.State);
        Assert.Contains("healed", f.Events);
        Assert.Contains("entry_started", f.Events);
        Assert.Equal(2.8, f.Position.X, 6);
        Assert.Equal(2.0, h.Player.ArrivedAt!.Value, 6);
        h.RunThrough(5);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.Entry, 2), (OrderState.Loop, 4.4));
        Assert.Single(h.Events, e => e.Event == "healed");
    }

    [Fact]
    public void pair_revision_keeps_the_joint_start()
    {
        // Revision 2 (tempo 0.5) at 6 after StartJoint(5): JointStarted stays, IssuedLocal stays, the loop still at 7.4.
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(PairOrder(), lag: 0));
        double issued = h.Player.IssuedLocal;
        h.RunBefore(5);
        h.Player.StartJoint(5, h.Now);
        h.RunBefore(6);
        Assert.True(h.Accept(PairOrder(w =>
        {
            w["revision"] = 2;
            w["scene"]!["tempo"] = 0.5;
        })));
        Assert.True(h.Player.JointStarted);
        Assert.Equal(issued, h.Player.IssuedLocal);
        h.RunThrough(8);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.WaitAccess, 3.2), (OrderState.Entry, 5),
                     (OrderState.Loop, 7.4));
        Assert.Equal(0.5, h.Player.Current!.Scene!.Tempo);
    }

    [Fact]
    public void pair_revision_while_waiting_changes_nothing()
    {
        // Revision 2 (tempo) at 4.0 in WaitAccess without a joint start (Revise -> AfterArrive): ArrivedAt stays 3.2,
        // arrived_access fires once, the figure keeps waiting.
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(PairOrder(), lag: 0));
        h.RunBefore(4);
        Assert.True(h.Accept(PairOrder(w =>
        {
            w["revision"] = 2;
            w["scene"]!["tempo"] = 0.6;
        })));
        h.RunThrough(6);
        Assert.Equal(3.2, h.Player.ArrivedAt!.Value, 6);
        Assert.Single(h.Events, e => e.Event == "arrived_access");
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.WaitAccess, 3.2));
        Assert.False(h.Player.JointStarted);
    }

    [Fact]
    public void pair_accepted_active_needs_no_joint_start()
    {
        // Decision 4: status active at the accept -> the end state at once, no start to wait for.
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(PairOrder(w => w["status"] = "active"), lag: 0));
        h.RunThrough(1);
        AssertStates(h, (OrderState.Loop, 0));
        Assert.True(h.Player.JointStarted);
    }

    [Fact]
    public void pair_arrived_local_counts_the_freeze()
    {
        // Frozen 1.5..2.5 while walking: the chain arrives at 3.2 (client 4.2); ArrivedLocal = 3.2 + offset 0 +
        // IssuedLocal 0 + frozen 1.0 = 4.2.
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(PairOrder(), lag: 0));
        h.RunBefore(1.5);
        h.Player.SetFrozen(true, h.Now);
        h.RunBefore(2.5);
        h.Player.SetFrozen(false, h.Now);
        h.RunThrough(6);
        Assert.Equal(3.2, h.Player.ArrivedAt!.Value, 6);
        Assert.Equal(4.2, h.Player.ArrivedLocal!.Value, 6);
        Assert.Equal(4.2, EventTime(h, "arrived_access"), 2);
    }

    [Fact]
    public void pair_active_replaces_a_running_chain()
    {
        // Review I1: Bed runs into its loop (5.6). At 6 a pair order "pair-2" (issued 106 = motion now, lag 0) replaces it
        // (case 1; its sequence starts with exit): exit [6; 7.2) onto the old access 2.8 = the new access, so the arrival
        // is at 7.2. Accepted active -> no joint start to wait for: entry [7.2; 9.6), loop 9.6. The same order not yet
        // active (status entering, flip 111.6 ahead) waits at the access from 7.2 instead.
        foreach (bool active in new[] { true, false })
        {
            var h = new OrderHarness(OrderHarness.Floor());
            Assert.True(h.Accept(Bed(), lag: 0));
            h.RunBefore(6);
            Assert.Equal(OrderState.Loop, h.Player.State);
            Assert.True(h.Accept(PairOrder(w =>
            {
                w["order_id"] = "pair-2";
                w["issued_motion_s"] = 106;
                w["status"] = active ? "active" : "entering";
                w["flip_motion_s"] = active ? 105.6 : 111.6;
            })));
            Assert.Equal(active, h.Player.JointStarted);
            h.RunThrough(12);
            var head = new[] { (OrderState.Exit, 0.0), (OrderState.Walk, 1.2), (OrderState.Entry, 3.2), (OrderState.Loop, 5.6), (OrderState.Exit, 6.0) };
            if (active)
                AssertStates(h, head.Concat(new[] { (OrderState.Entry, 7.2), (OrderState.Loop, 9.6) }).ToArray());
            else
                AssertStates(h, head.Concat(new[] { (OrderState.WaitAccess, 7.2) }).ToArray());
            Assert.Equal(7.2, h.Player.ArrivedLocal!.Value, 2);
            Assert.DoesNotContain(h.Events, e => e.Event == "healed");
        }
    }

    [Fact]
    public void pair_joint_start_heals_out_of_an_exit()
    {
        // StartJoint(0.6) inside the exit [0; 1.2): healed onto the access 2.8 (no exit stand left), entry [0.6; 3.0),
        // loop 3.0.
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(PairOrder(), lag: 0));
        h.RunBefore(0.6);
        Assert.Equal(OrderState.Exit, h.Player.State);
        h.Player.StartJoint(0.6, h.Now);
        var f = h.Tick();
        Assert.Contains("healed", f.Events);
        Assert.Equal(2.8, f.Position.X, 6);
        h.RunThrough(4);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Entry, 0.6), (OrderState.Loop, 3.0));
        Assert.Equal(0.6, h.Player.ArrivedAt!.Value, 6);
    }

    [Fact]
    public void pair_joint_start_under_awaits_only_records()
    {
        // A pair order that still awaits a reaction: StartJoint(4) in WaitAccess only records it; the revision at 5 that
        // lifts the awaits (status entering, flip 106.4) starts the entry there: entry [5; 7.4), loop 7.4.
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(PairOrder(w =>
        {
            w["awaits"] = "reaction";
            w["status"] = "waiting";
            w.Remove("flip_motion_s");
        }), lag: 0));
        h.RunBefore(4);
        h.Player.StartJoint(4, h.Now);
        Assert.True(h.Player.JointStarted);
        h.RunBefore(5);
        Assert.Equal(OrderState.WaitAccess, h.Player.State);
        Assert.True(h.Accept(PairOrder(w =>
        {
            w["revision"] = 2;
            w["status"] = "entering";
            w["flip_motion_s"] = 106.4;
        })));
        h.RunThrough(8);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.WaitAccess, 3.2), (OrderState.Entry, 5),
                     (OrderState.Loop, 7.4));
    }

    [Fact]
    public void joint_start_ignores_a_non_pair_order()
    {
        // Review M1: StartJoint on a plain order (no pair block) changes nothing: no heal at 2, the chain of [fresh].
        var h = new OrderHarness(OrderHarness.Floor());
        Assert.True(h.Accept(Bed(), lag: 0));
        h.RunBefore(2);
        h.Player.StartJoint(2, h.Now);
        Assert.False(h.Player.JointStarted);
        h.RunThrough(7);
        AssertStates(h, (OrderState.Exit, 0), (OrderState.Walk, 1.2), (OrderState.Entry, 3.2), (OrderState.Loop, 5.6));
        Assert.DoesNotContain(h.Events, e => e.Event == "healed");
    }
}
