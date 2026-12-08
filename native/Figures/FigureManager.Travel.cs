using System;
using System.Collections.Generic;
using AnimaNative.Orders;
using Godot;

namespace AnimaNative.Figures;

/// <summary>
/// Plan E6 Task 4: journeys play their <c>travel</c> order (decisions 6, 7 and 9). The order player draws the figure along
/// the order's <see cref="TravelTrack"/>; this part feeds it the motion clock and the near ring, takes the travel's map
/// (walls, navmesh, avoidance) from the footprint of the DRAWN point — never from the order's location, which is the
/// target (review R2 N1) —, counts an arrival (the <c>ended</c> revision), draws the travel line from the track and lets
/// the avatar give its own journey up on a walk key.
/// </summary>
public partial class FigureManager
{
    /// <summary>The near ring of a travel's lateral refinement (decision 6): figures farther from the focus stay on the route.</summary>
    public const double TravelNearRingM = 64;

    /// <summary>
    /// The footprint (location id) the world point lies in, "" outside every footprint (wired to <c>World.FootprintAt</c>):
    /// the map a travel walks on. Null = always "" (out in the open).
    /// </summary>
    public Func<double, double, string>? FootprintIdAt { get; set; }

    /// <summary>
    /// The avatar gave its own journey up (<see cref="GiveUpTravel"/>): the controller posts <c>/play/travel/cancel</c>.
    /// </summary>
    public event Action<string>? TravelGivenUp;

    /// <summary>
    /// The seq of the travel each figure gave up (<see cref="GiveUpTravel"/>): the server's <c>cancel</c> order that follows
    /// (a new id, a higher seq) is skipped once — the figure stays where it was drawn (decision 9).
    /// </summary>
    private readonly Dictionary<string, long> _travelGivenUp = new(StringComparer.Ordinal);

    /// <summary>The figure plays a live <c>travel</c> order.</summary>
    public bool HasLiveTravel(string name) => PlaysTravel(name) && !TravelGivenUpNow(name);

    /// <summary>The walk key gave this figure's journey up and its "aborted" frame has not run yet: the player's again.</summary>
    private bool TravelGivenUpNow(string name)
        => _travelGivenUp.ContainsKey(name) && _orderPlayers.TryGetValue(name, out var p) && p.Current is { Kind: "travel" } o
           && _releasedWalks.TryGetValue(name, out var rel) && rel.Id == o.Id;

    private bool PlaysTravel(string name) => PlaysOrder(name) && _orderPlayers[name].Current!.Kind == "travel";

    /// <summary>
    /// A walk key during the figure's own journey (decision 9, the pattern of <see cref="GiveUpPairApproach"/>): the order
    /// is let go where the figure is drawn (<c>Refuse("input")</c>, event <c>aborted</c>), its id released, and
    /// <see cref="TravelGivenUp"/> asks the controller to call the journey off. False when the figure plays no travel.
    /// </summary>
    public bool GiveUpTravel(string name)
    {
        if (!PlaysTravel(name)) return false;
        var player = _orderPlayers[name];
        var order = player.Current!;
        _releasedWalks[name] = (order.Id, long.MaxValue);
        _travelGivenUp[name] = order.Seq;
        player.Refuse("input");
        TravelGivenUp?.Invoke(name);
        return true;
    }

    /// <summary>The server's <c>cancel</c> answering a journey this figure gave up: skipped once (decision 9).</summary>
    private bool SkipsGivenUpCancel(string name, Order order)
    {
        if (!_travelGivenUp.TryGetValue(name, out long seq) || order.Seq <= seq) return false;
        _travelGivenUp.Remove(name);
        return order.Kind == "cancel";
    }

    /// <summary>The location whose map an order's step uses: a travel's is the footprint under the drawn point.</summary>
    private string OrderMapId(Figure fig, Order order)
        => order.Kind == "travel" ? FootprintIdAt?.Invoke(fig.Position.X, fig.Position.Z) ?? "" : order.LocationId;

    /// <summary>Before a travel's tick: the motion clock it is anchored to and whether it is inside the near ring.</summary>
    private void PrepareTravel(Figure fig, OrderPlayer player)
    {
        player.MotionNow = MotionNow;
        player.NearRing = FocusTarget?.Invoke() is not { } focus
                          || new Vector2(fig.Position.X - focus.X, fig.Position.Z - focus.Z).Length() <= TravelNearRingM;
    }

    /// <summary>
    /// After a travel's tick: its <c>ended</c> revision is an arrival (<see cref="FigureStats.Arrive"/>, once — the order is
    /// over afterwards); the travel line follows the track.
    /// </summary>
    private void AfterTravelFrame(Figure fig, Order order, OrderPlayer player, OrderFrame frame)
    {
        if (order.Kind != "travel") return;
        foreach (var e in frame.Events)
            if (e == "ended" && player.Current is { Status: "ended" }) Stats.Arrive++;
        UpdateTravelLine(fig);
    }
}
