using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace AnimaNative.Bench;

/// <summary>
/// Paket 6, <c>--bench=kessel-motion</c>: the drive with everything that moves. The world's own viaducts, trains and flight paths fly
/// and run as they are; a world without them gets the stand-ins of <see cref="Stand"/> round the anchor. Its moving props (screens,
/// holograms, fans, steam …) are put up again until <see cref="Count"/> stand there. Deterministic.
/// </summary>
public static class BenchMotion
{
    public const string Name = "kessel-motion";
    public const int Count = 24;
    private const double RingM = 16;

    private static string N(double v) => v.ToString("0.###", CultureInfo.InvariantCulture);

    /// <summary>A viaduct 25 m north of the anchor with a train every 12 s, two police drones with searchlights, a patrol, a street of
    /// eight flying cars and a blimp. <paramref name="ground"/> = the height there.</summary>
    public static JsonElement Stand(double ax, double az, double ground)
    {
        string At(double x, double y, double z) => $"[{N(ax + x)},{N(ground + y)},{N(az + z)}]";
        var ring = Enumerable.Range(0, 37).Select(i => i % 36 * System.Math.PI / 18).Select(a => At(20 * System.Math.Sin(a), 16, 20 * System.Math.Cos(a)));
        string pillars = string.Join(",", Enumerable.Range(-5, 11).Select(i => $"[{N(ax + 24 * i)},{N(az - 25)},90]"));
        string Way(string id, string kind, string line, string route, int count, double speed, double body, string more = "")
            => $$"""{"id":"{{id}}","kind":"{{kind}}","line":[{{line}}],"route":"{{route}}","count":{{count}},"speed_mps":{{N(speed)}},"body_m":{{N(body)}},"lights":true,"sound":true,"color":"#39414d","seed":{{id.Length * 97}}{{more}}}""";
        string json = $$"""
{"viaducts":[{"id":"bench:rail","style":"concrete","line":[[{{N(ax - 150)}},{{N(az - 25)}}],[{{N(ax + 150)}},{{N(az - 25)}}]],"deck_y":{{N(ground + 14)}},"width_m":6,"thick_m":1.2,
"pillar_size_m":1.6,"pillars":[{{pillars}}],"tracks":[0],"trains":[{"id":"bench:train","offset_m":0,"reverse":false,"cars":4,"car_m":18,"interval_s":12,"offset_s":0,
"speed_mps":16,"lights":true,"sound":true,"shake_lights":true,"color":"#8a2f3a","seed":7}]}],
"flights":[{{Way("bench:police", "police_drone", string.Join(",", ring), "loop", 2, 5, 1.4, ""","searchlight":{"sweep_m":8,"period_s":12,"cone_deg":18,"color":"#e8f2ff","range_m":36,"intensity":2048}""")}},
{{Way("bench:patrol", "drone", At(-40, 6, 8) + "," + At(40, 6, 8), "back_and_forth", 1, 4, 1)}},
{{Way("bench:cars", "air_car", At(-300, 45, 30) + "," + At(300, 45, 30), "through", 8, 20, 4.8)}},
{{Way("bench:blimp", "blimp", At(-250, 95, -120) + "," + At(250, 95, -120), "through", 1, 3, 40)}}]}
""";
        using var doc = JsonDocument.Parse(json);
        return doc.RootElement.Clone();
    }

    /// <summary>The moving props to put up again: the world's own in turn, on two rings round the anchor. Empty when it has none or enough.</summary>
    public static List<JsonElement> Copies(JsonElement map, double ax, double az)
    {
        var own = map.TryGetProperty("world_props", out var rows) && rows.ValueKind == JsonValueKind.Array
            ? rows.EnumerateArray().Where(r => r.TryGetProperty("motion", out _)).ToList() : new List<JsonElement>();
        var copies = new List<JsonElement>();
        if (own.Count == 0) return copies;
        for (int i = own.Count; i < Count; i++)
        {
            double a = 2 * System.Math.PI * i / Count, r = i % 2 == 0 ? RingM : RingM * 2;
            var row = JsonNode.Parse(own[i % own.Count].GetRawText())!.AsObject();
            row["id"] = $"bench-motion:{i}";
            row["x"] = ax + r * System.Math.Sin(a);
            row["z"] = az + r * System.Math.Cos(a);
            // Facing the middle, on its own feet instead of the wall it hung on.
            row["yaw_deg"] = (a * 180 / System.Math.PI + 180) % 360;
            row.Remove("base");
            row.Remove("attached");
            copies.Add(JsonSerializer.SerializeToElement(row));
        }
        return copies;
    }
}
