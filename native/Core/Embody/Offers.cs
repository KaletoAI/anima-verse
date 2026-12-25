using System;
using System.Collections.Generic;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace AnimaNative.Embody;

/// <summary>
/// The ONE place that decides which standing offer the F key answers: the nearest finite non-negative distance; exact ties
/// go talk, elevator, stairs, enter, item. The result is published as the HUD field <c>offer</c>; the chip draws it and the
/// key reads it, so the two can never name different things.
/// </summary>
public static class Offers
{
    /// <summary>The scene fields a changed value of which can change the offer (the item offer has no field of its own).</summary>
    public static readonly IReadOnlyList<string> Inputs = new[] { "talkTarget", "elevator", "stairs", "enterOffer", "placeMenu", "itemMenu" };

    /// <summary><c>{kind, name}</c> for the HUD, or null when nothing stands. <c>name</c> is "" for the lift and the stairs.</summary>
    public static JsonObject? Resolve(Func<string, JsonNode?> field, (string Name, double Dist)? item)
    {
        string? kind = NearestOffer(Dist("talkTarget"), Dist("elevator"), Dist("stairs"), Dist("enterOffer"), item?.Dist);
        if (kind is null) return null;
        string name = kind switch { "talk" => Name("talkTarget"), "enter" => Name("enterOffer"), "item" => item!.Value.Name, _ => "" };
        return new JsonObject { ["kind"] = kind, ["name"] = name };

        double? Dist(string f) => field(f) is JsonObject o && o["dist"] is JsonValue v
            && v.GetValueKind() == JsonValueKind.Number ? v.Deserialize<double>() : null;
        string Name(string f) => field(f)?["name"] is JsonValue v && v.TryGetValue<string>(out var s) ? s : "";
    }

    /// <summary>The kind of a published offer, or null.</summary>
    public static string? Kind(JsonNode? offer) => offer?["kind"]?.GetValue<string>();

    public static string? NearestOffer(double? talkTarget, double? elevator, double? stairs, double? enterOffer, double? item = null)
    {
        string? best = null;
        double bestDist = double.PositiveInfinity;
        Consider("talk", talkTarget); Consider("elevator", elevator); Consider("stairs", stairs); Consider("enter", enterOffer); Consider("item", item);
        return best;
        void Consider(string kind, double? value)
        {
            if (value is double dist && double.IsFinite(dist) && dist >= 0 && dist < bestDist)
            { best = kind; bestDist = dist; }
        }
    }
}
