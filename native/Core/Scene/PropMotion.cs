using System;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;
using AnimaNative.World;

namespace AnimaNative.Scene;

/// <summary>
/// Paket 6: the field <c>motion</c> of a placement (docs/schnittstellen-3d.md "Moving scenery"): exactly one of the two kinds, with
/// what only the drawing needs beside it. Null for an absent, unknown or malformed block — the model then stands still.
/// </summary>
public sealed record PropMotion(ScreenMotion? Screen, HologramMotion? Hologram, string Dir = "left", bool Scanlines = false)
{
    private static readonly Regex Hex = new("^#[0-9a-fA-F]{6}$", RegexOptions.CultureInvariant);

    public static PropMotion? Of(JsonElement spec)
    {
        if (spec.ValueKind != JsonValueKind.Object || !spec.TryGetProperty("motion", out var m) || m.ValueKind != JsonValueKind.Object) return null;
        int seed = (int)Json.Num(m, "seed");
        switch (Json.Str(m, "kind"))
        {
            case "screen":
                int frames = (int)Json.Num(m, "frames");
                var colors = Json.Arr(m, "colors").Where(c => c.ValueKind == JsonValueKind.String).Select(c => c.GetString()!).ToArray();
                double interval = Json.Num(m, "interval_s"), run = Json.Num(m, "run_m");
                if (frames < 1 || colors.Length != frames || !colors.All(c => Hex.IsMatch(c)) || !(interval > 0) || !(run > 0)) return null;
                return new PropMotion(new ScreenMotion(frames, Json.Str(m, "mode"), interval, Json.Str(m, "transition") == "fade",
                    Json.Num(m, "speed_mps"), run, Json.Str(m, "glitch", "none"), colors, seed), null, Json.Str(m, "dir", "left"));
            case "hologram":
                double period = Json.Num(m, "period_s");
                if (!(period > 0)) return null;
                return new PropMotion(null, new HologramMotion(Json.Str(m, "mode"), period, Json.Num(m, "amplitude_m"),
                    Json.Bool(m, "flicker"), seed), Scanlines: Json.Bool(m, "scanlines"));
            default:
                return null;
        }
    }
}
