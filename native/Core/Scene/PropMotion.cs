using System;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;
using AnimaNative.World;

namespace AnimaNative.Scene;

/// <summary>
/// Paket 6: the field <c>motion</c> of a placement (docs/schnittstellen-3d.md "Moving scenery"): exactly one of its kinds, with
/// what only the drawing needs beside it. Null for an absent, unknown or malformed block — the model then stands still.
/// </summary>
public sealed record PropMotion(ScreenMotion? Screen, HologramMotion? Hologram, string Dir = "left", bool Scanlines = false)
{
    public SpinMotion? Spin { get; init; }
    public SwayMotion? Sway { get; init; }
    public BlinkMotion? Blink { get; init; }
    public SteamMotion? Steam { get; init; }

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
            case "spin":
                double rpm = Json.Num(m, "rpm");
                return Axis(m) is { } spin && rpm > 0
                    ? new PropMotion(null, null) { Spin = new SpinMotion(spin, rpm, Json.Bool(m, "reverse"), Strings(m, "parts"), seed) } : null;
            case "sway":
                double swing = Json.Num(m, "amplitude_deg"), swingS = Json.Num(m, "period_s");
                return Axis(m) is { } sway && sway != 'y' && swing > 0 && swingS > 0
                    ? new PropMotion(null, null) { Sway = new SwayMotion(Json.Str(m, "pivot", "top") != "bottom", sway, swing, swingS, Strings(m, "parts"), seed) } : null;
            case "blink":
                string pattern = Json.Str(m, "pattern");
                var parts = Strings(m, "parts");
                var seconds = Json.Arr(m, "seconds").Where(s => s.ValueKind == JsonValueKind.Number).Select(s => s.GetDouble()).ToArray();
                double blinkS = Json.Num(m, "period_s"), share = Json.Num(m, "on_share");
                bool fits = pattern == "sequence" ? parts.Length > 1 && seconds.Length == parts.Length && seconds.All(s => s > 0)
                                                  : pattern is "blink" or "double" && blinkS > 0 && share is > 0 and < 1;
                return fits ? new PropMotion(null, null) { Blink = new BlinkMotion(pattern, blinkS, share, Json.Num(m, "phase"), seconds, parts) } : null;
            case "steam":
                double size = Json.Num(m, "size_m"), height = Json.Num(m, "height_m");
                var at = Json.Arr(m, "at").Where(v => v.ValueKind == JsonValueKind.Number).Select(v => v.GetDouble()).ToArray();
                string colour = Json.Str(m, "color");
                return at.Length == 3 && size > 0 && height > 0 && Hex.IsMatch(colour)
                    ? new PropMotion(null, null) { Steam = new SteamMotion(at[0], at[1], at[2], size, height, Json.Str(m, "amount"), colour, seed) } : null;
            default:
                return null;
        }
    }

    private static char? Axis(JsonElement m) => Json.Str(m, "axis") is "x" or "y" or "z" ? Json.Str(m, "axis")[0] : null;

    private static string[] Strings(JsonElement m, string key)
        => Json.Arr(m, key).Where(v => v.ValueKind == JsonValueKind.String).Select(v => v.GetString()!).ToArray();
}
