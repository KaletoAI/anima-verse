using System;
using System.Collections.Generic;
using AnimaNative.Figures;
using AnimaNative.Overview;
using AnimaNative.Scatter;

namespace AnimaNative.Orders;

// The client side of a motion order (spec 2026-11-25-client-ausfuehrung-design § 5b, plan E3 decision 2): the wire
// form app/core/motion_orders.py::new_order builds, parsed by OrderParse.From and played by OrderPlayer.

/// <summary>A point in world metres with a facing in degrees (atan2(x, z) convention of the client).</summary>
public sealed record OrderPoint(double X, double Y, double Z, double YawDeg)
{
    public Vec3 Pos => new(X, Y, Z);
}

/// <summary>
/// One semantic phase of an actor's chain: <c>exit</c> · <c>walk</c> · <c>entry</c> · <c>loop</c> · <c>phase</c> ·
/// <c>finale</c>. The order names the phase and its pose kind, never a clip; <see cref="NominalS"/> is the catalogue
/// duration the server estimated with.
/// </summary>
public sealed record OrderStep(string Step, string PoseKind, string PoseKey, double NominalS);

/// <summary>
/// One participant (decision 2: access, anchor, entry mode and sequence live per actor). <see cref="Stand"/> only on a
/// <c>cancel</c>, per participant (decision 19).
/// </summary>
public sealed record OrderActor(string Name, string Role, string ClipRole, double? HeightCm, OrderPoint Start, string StartRoom,
                                int StartLevel, OrderPoint? Access, OrderPoint? Anchor, double RootOffset, string EntryMode,
                                IReadOnlyList<OrderStep> Sequence, bool ReportsArrival, OrderPoint? Stand)
{
    /// <summary>
    /// A standing avatar no client plays until the order is <c>active</c> (plan E5 decision 9, <c>actors[i].held</c>).
    /// </summary>
    public bool Held { get; init; }

    /// <summary>The alt half this actor plays of its clip role (<c>actors[i].alt</c>, "" = none; plan E5 decision 2).</summary>
    public string Alt { get; init; } = "";
}

/// <summary>
/// One neutral visual effect of a finale entry (<c>scene.finales.&lt;name&gt;.effects[]</c>, § A8c). Currently only
/// <c>type = "droplets"</c>: pulses of ballistic droplets launched from <see cref="Bone"/> along <see cref="Axis"/>
/// (in that bone's local frame).
/// </summary>
public sealed record FinaleEffect(string Type, string Bone, V3 Axis, IReadOnlyList<double> PulsesS, int Count,
                                  double SpeedMS, double Decay, double SpreadDeg, double SizeM, string Color,
                                  double Gloss, double StickS, double RunM);

/// <summary>
/// One finale of a scene block (plan E5 decision 2, <c>motion_orders.finale_entry</c>): the entry under the name
/// <see cref="Name"/> of <c>scene.finales</c>. <see cref="Role"/> is the half (a..e, null for a solo clip),
/// <see cref="DurationS"/> the whole finale in real seconds from <see cref="StartedS"/> on the motion clock;
/// <see cref="LoopCount"/> 0 = the wire's null (no cycle count).
/// </summary>
public sealed record OrderFinale(string Name, string Id, string Kind, string? Role, string Alt, double Tempo, double DurationS,
                                 int LoopCount, double StartedS)
{
    /// <summary>Neutral visual effects scheduled on this finale's clock (<c>effects</c>; empty when absent or <c>[]</c>).</summary>
    public IReadOnlyList<FinaleEffect> Effects { get; init; } = Array.Empty<FinaleEffect>();
}

/// <summary>
/// The <c>scene</c> block (plan E5 decisions 2 and 3, <c>motion_orders.scene_block</c>): <see cref="ClipS"/> is the
/// server's clip clock at the motion second <see cref="ClipAtS"/> of the publication, read once when a client takes over
/// a scene already running (<see cref="SceneClock.Accept"/>), never again.
/// </summary>
public sealed record OrderScene(string SceneId, string ClipKey, double Tempo, double ClipS, double ClipAtS,
                                IReadOnlyList<OrderFinale> Finales);

/// <summary>
/// The <c>pair</c> block (plan E5 decision 2, <c>motion_orders.pair_block</c>): the interaction id (stable from the
/// approach to the end), its clip kind, the pair anchor (<see cref="Yaw"/> = the pair yaw; <see cref="PlaceId"/> null =
/// the ground), whether the clip loops, its length and the cycle count of a one-shot (null = none).
/// </summary>
public sealed record OrderPair(string Id, string Kind, double AnchorX, double AnchorZ, double Yaw, string? PlaceId, bool Loop,
                               double ClipDurationS, int? LoopCount);

/// <summary>
/// The <c>travel</c> block of a travel order (plan E6 decisions 3 and 4): <see cref="Points"/> are <c>[x, z, t]</c> with
/// <c>t</c> in route seconds from <see cref="StartedAtS"/> (motion clock). A participant gets the whole route
/// (<c>travel.waypoints</c>, with <see cref="CrossS"/> = <c>cross_motion_s</c>, the motion second the traveller enters
/// the target's footprint, null = none); anybody else a window of it (<c>travel.window</c>, <see cref="IsWindow"/>, no
/// <see cref="CrossS"/>), merged into the <see cref="TravelTrack"/> on every read.
/// </summary>
public sealed record OrderTravel(double StartedAtS, IReadOnlyList<(double X, double Z, double T)> Points, double? CrossS,
                                 bool IsWindow);

/// <summary>
/// One order. Times are motion seconds (<c>timeutils.motion_time()</c>); <see cref="FlipS"/> is missing while
/// <see cref="Awaits"/> is set. <see cref="Goal"/> is the target point of a <c>walk</c> (the target's x, y, z), null
/// for a furniture order. An id starting with <c>local:</c> is a client-made order the server does not know.
/// </summary>
public sealed record Order(string Id, int Revision, long Seq, string Kind, double IssuedS, double EtaS, double? FlipS,
                           double DeadlineS, string Status, string Awaits, string Gait, double SpeedMS,
                           IReadOnlyList<OrderActor> Actors, string LocationId, string RoomId, int Level, OrderPoint? Goal,
                           IReadOnlyList<P2> HintRoute, bool Snap)
{
    public bool IsLocal => Id.StartsWith("local:", StringComparison.Ordinal);

    /// <summary>The run a furniture order plays (`target.execution_id`); "" for any other order and a local one.</summary>
    public string ExecutionId { get; init; } = "";

    /// <summary>The scene the order's figures play (plan E5 decision 2); null = none.</summary>
    public OrderScene? Scene { get; init; }

    /// <summary>The pair block of a pair or group (plan E5 decision 2); null = none.</summary>
    public OrderPair? Pair { get; init; }

    /// <summary>The travel block of a <c>travel</c> order (plan E6 decision 3); null for every other kind.</summary>
    public OrderTravel? Travel { get; init; }

    /// <summary>The participant with this name, or null when the order does not move that figure.</summary>
    public OrderActor? ActorNamed(string name)
    {
        foreach (var a in Actors)
            if (a.Name == name)
                return a;
        return null;
    }
}
