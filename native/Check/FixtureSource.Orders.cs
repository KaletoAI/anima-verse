using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using System.Threading.Tasks;
using AnimaNative.Api;

namespace AnimaNative.Check;

/// <summary>
/// Plan E3 Task 5: <c>GET /play/orders?since=</c> from the fixture's <c>orders.json</c> (404 when it has none); plan E7 Task 5
/// records whether the read asked <c>windows=1</c> (the fixture answers the same file either way). Plan E5 Task 6:
/// <c>POST /play/order/arrived</c>, answered ok and recorded once a check sets <see cref="Arrivals"/> (404 otherwise), and
/// <c>POST /play/interact/cancel</c> by order id, likewise once <see cref="ApproachCancels"/> is set.
/// </summary>
public sealed partial class FixtureSource
{
    /// <summary>The <c>since</c> of every orders request, in order (the check reads it).</summary>
    public List<long> OrdersSince { get; } = new();

    /// <summary>Whether each orders request asked <c>windows=1</c>, in the order of <see cref="OrdersSince"/>.</summary>
    public List<bool> OrdersWindows { get; } = new();

    public Task<JsonDocument> GetOrdersAsync(long since, bool windows = false)
    {
        OrdersSince.Add(since);
        OrdersWindows.Add(windows);
        return File.Exists(PathOf("orders.json"))
            ? Doc("orders.json")
            : Task.FromException<JsonDocument>(new ApiException(404, "/play/orders", "no orders.json in " + _dir));
    }

    /// <summary>Every arrival report, in order, once a check opted in (null: the endpoint answers 404, as before).</summary>
    public List<(string OrderId, double X, double Z, string RoomId)>? Arrivals { get; set; }

    public Task<JsonDocument> PostOrderArrivedAsync(string orderId, double x, double z, double yaw, string roomId)
    {
        if (Arrivals is null)
            return Task.FromException<JsonDocument>(new ApiException(404, "/play/order/arrived", "not served by this source"));
        Arrivals.Add((orderId, x, z, roomId));
        return Task.FromResult(JsonDocument.Parse("{\"ok\":true}"));
    }

    /// <summary>Every give-up of a pair approach by order id, once a check opted in (null: 404, as before).</summary>
    public List<string>? ApproachCancels { get; set; }

    /// <summary>Every <c>/play/travel/cancel</c>, counted once a check opted in (null: 404, as before).</summary>
    public int? TravelCancels { get; set; }

    public Task<JsonDocument> PostTravelCancelAsync()
    {
        if (TravelCancels is null)
            return Task.FromException<JsonDocument>(new ApiException(404, "/play/travel/cancel", "not served by this source"));
        TravelCancels++;
        return Task.FromResult(JsonDocument.Parse("{\"ok\":true,\"cancelled\":true}"));
    }

    public Task<JsonDocument> PostPairApproachCancelAsync(string orderId)
    {
        if (ApproachCancels is null)
            return Task.FromException<JsonDocument>(new ApiException(404, "/play/interact/cancel", "not served by this source"));
        ApproachCancels.Add(orderId);
        return Task.FromResult(JsonDocument.Parse("{\"ok\":true}"));
    }
}
