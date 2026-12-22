using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace AnimaNative.Bench;

/// <summary>
/// Paket 5, <c>--bench=kessel-blocks</c>: the drive through a high-rise quarter. The backdrop buildings of the world are
/// put up again on a street grid round the anchor until <see cref="Count"/> stand there — the real models, their windows and
/// their tiers (full near the anchor, far pictures at the rim). Deterministic: the same world gives the same quarter.
/// </summary>
public static class BenchBlocks
{
    public const string Name = "kessel-blocks";
    public const int Count = 50;
    private const int Columns = 9, Rows = 6;
    private const double StepX = 48, StepZ = 52;

    /// <summary>9 × 6 plots, 48 m apart along the street and 52 m across, without the four in the middle where the drive
    /// starts: x ±192, z ±130 round the anchor.</summary>
    public static List<(double X, double Z)> Plots(double ax, double az)
    {
        var plots = new List<(double, double)>();
        for (int row = 0; row < Rows; row++)
            for (int col = 0; col < Columns; col++)
            {
                bool middle = row is 2 or 3 && col is 4 || row is 2 or 3 && col is 5;
                if (!middle) plots.Add((ax + (col - (Columns - 1) / 2.0) * StepX, az + (row - (Rows - 1) / 2.0) * StepZ));
            }
        return plots;
    }

    /// <summary>The rows to put up: the world's own buildings in turn, facing the street. Empty when it has none.</summary>
    public static List<JsonElement> Copies(JsonElement map, double ax, double az)
    {
        var sources = map.TryGetProperty("world_props", out var rows) && rows.ValueKind == JsonValueKind.Array
            ? rows.EnumerateArray().Where(r => r.TryGetProperty("building", out _)).ToList() : new List<JsonElement>();
        var copies = new List<JsonElement>();
        if (sources.Count == 0) return copies;
        foreach (var (x, z) in Plots(ax, az))
        {
            var row = JsonNode.Parse(sources[copies.Count % sources.Count].GetRawText())!.AsObject();
            row["id"] = $"bench:{copies.Count}";
            row["x"] = x;
            row["z"] = z;
            row["yaw_deg"] = z < az ? 0 : 180;
            copies.Add(JsonSerializer.SerializeToElement(row));
        }
        return copies;
    }
}
