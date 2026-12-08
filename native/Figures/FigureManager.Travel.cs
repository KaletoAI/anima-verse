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
    /// The seq of the travel each figure gave up (<see cref="GiveUpTravel"/>) and the id of the server's <c>cancel</c> that
    /// answered it once seen: that cancel (a new id, a higher seq) is skipped at every delivery — the server publishes it for
    /// its whole tail, every poll and every <c>/play/orders</c> pull carries it again — so the figure stays where it was drawn
    /// (decision 9). The entry goes with the first row of the figure that no longer carries the skipped cancel and whose
    /// root order_seq covers the cancel's seq (<see cref="ForgetSkippedCancel"/>; an older row built before the cancel
    /// changes nothing), with another order of a higher seq, or with the figure's orders.
    /// </summary>
    private readonly Dictionary<string, (long Seq, string? CancelId, long CancelSeq)> _travelGivenUp = new(StringComparer.Ordinal);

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
        _travelGivenUp[name] = (order.Seq, null, 0);
        player.Refuse("input");
        TravelGivenUp?.Invoke(name);
        return true;
    }

    /// <summary>
    /// The server's <c>cancel</c> answering a journey this figure gave up: skipped at every delivery (decision 9). Any other
    /// order of a higher seq ends the skipping and is taken.
    /// </summary>
    private bool SkipsGivenUpCancel(string name, Order order)
    {
        if (!_travelGivenUp.TryGetValue(name, out var given) || order.Seq <= given.Seq) return false;
        if (given.CancelId is { } id ? order.Id == id : order.Kind == "cancel")
        {
            _travelGivenUp[name] = (given.Seq, order.Id, Math.Max(given.CancelSeq, order.Seq));
            return true;
        }
        _travelGivenUp.Remove(name);
        return false;
    }

    /// <summary>
    /// A row of the figure without the skipped cancel whose root <paramref name="orderSeq"/> covers the cancel's seq: its
    /// tail is over, the next cancel is a new one. A row read before the cancel was published (a lower order_seq — a poll
    /// in flight while the journey was given up) keeps the entry, the same rule as a row without order.
    /// </summary>
    private void ForgetSkippedCancel(CharacterRow row, long orderSeq)
    {
        if (_travelGivenUp.TryGetValue(row.Name, out var given) && given.CancelId is { } id && row.Order?.Id != id
            && orderSeq >= given.CancelSeq)
            _travelGivenUp.Remove(row.Name);
    }

    /// <summary>The journey id of the figure's row (its <c>travel</c> block), null without one.</summary>
    public string? RowJourneyId(string name) => _rowByName.GetValueOrDefault(name)?.Travel?.JourneyId;

    /// <summary>The location whose map an order's step uses: a travel's is the footprint under the drawn point.</summary>
    private string OrderMapId(Figure fig, Order order)
        => order.Kind == "travel" ? FootprintIdAt?.Invoke(fig.Position.X, fig.Position.Z) ?? "" : order.LocationId;

    /// <summary>Before a travel's tick: the motion clock it is anchored to and whether it is inside the near ring.</summary>
    private void PrepareTravel(Figure fig, OrderPlayer player)
    {
        player.MotionNow = MotionNow;
        player.NearRing = InNearRing(fig);
    }

    /// <summary>The figure is within <see cref="TravelNearRingM"/> of the camera's focus (no focus: everyone is near).</summary>
    private bool InNearRing(Figure fig)
        => FocusTarget?.Invoke() is not { } focus
           || new Vector2(fig.Position.X - focus.X, fig.Position.Z - focus.Z).Length() <= TravelNearRingM;

    /// <summary>
    /// Decision 7: the figure stands out in the open — its row names no location and its drawn point lies in no footprint —
    /// inside the near ring. Without a footprint lookup nothing counts as out in the open.
    /// </summary>
    private bool StandsInTheOpen(Figure fig)
        => FootprintIdAt is { } footprint && _rowByName.TryGetValue(fig.CharacterName, out var row) && row.LocationId.Length == 0
           && InNearRing(fig) && footprint(fig.Position.X, fig.Position.Z).Length == 0;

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
