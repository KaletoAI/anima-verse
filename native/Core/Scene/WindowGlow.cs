using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using AnimaNative.World;

namespace AnimaNative.Scene;

/// <summary>
/// Paket 3 D8, the lit windows of a hull at night (contract § C3 v24 <c>window_glow</c> on the building spec): the
/// window glass carries a CELL in UV2 (0…254; 255 = glass that is no window), and the renderer turns the block into a
/// 256×1 emission map — cell i is lit when <c>Hash01(seed, i) &lt; fraction</c>, in palette colour
/// <c>colors[⌊Hash01(seed + 1, i) · n⌋]</c> — whose energy is <c>strength · night</c>. Changing the share, the palette
/// or the strength never rebuilds the hull.
/// </summary>
public sealed record WindowGlowSpec(double Fraction, string[] Colors, double Strength, int Seed, bool Cells)
{
    /// <summary>The block of a building spec, or null (absent, no share, no colour).</summary>
    public static WindowGlowSpec? Of(JsonElement spec)
    {
        if (!spec.TryGetProperty("window_glow", out var g) || g.ValueKind != JsonValueKind.Object) return null;
        double fraction = Json.Num(g, "fraction");
        var colors = Json.Arr(g, "colors").Where(c => c.ValueKind == JsonValueKind.String).Select(c => c.GetString()!).ToArray();
        if (fraction <= 0 || colors.Length == 0) return null;
        bool cells = g.TryGetProperty("cells", out var c) && c.ValueKind == JsonValueKind.True;
        return new WindowGlowSpec(Math.Min(1, fraction), colors, Json.Num(g, "strength", 1.5), (int)Json.Num(g, "seed"), cells);
    }

    /// <summary>A key that changes whenever the texture would.</summary>
    public string Key => $"{Fraction:R}|{string.Join(",", Colors)}|{Seed}|{Cells}";
}

/// <summary>The pure arithmetic of the lit windows (vectors: shared/test-vectors/window_glow.json, the server's window_glow.py).</summary>
public static class WindowGlowMath
{
    /// <summary>How many cells the emission map has; the last one is never lit.</summary>
    public const int Cells = 256;
    public const int NoWindowCell = 255;

    /// <summary>
    /// A 32-bit integer hash of (seed, i) mapped to [0, 1) — the SAME arithmetic as <c>window_glow.hash01</c> on the server:
    /// <c>h = seed·0x9E3779B1 + i·0x85EBCA77</c>, then xor-shift 15, ×0x2C1B3C6D, xor-shift 12, ×0x297A2D39, xor-shift 15,
    /// all mod 2³²; <c>h / 2³²</c>.
    /// </summary>
    public static double Hash01(int seed, int i)
    {
        unchecked
        {
            uint h = (uint)seed * 0x9E3779B1u + (uint)i * 0x85EBCA77u;
            h ^= h >> 15;
            h *= 0x2C1B3C6Du;
            h ^= h >> 12;
            h *= 0x297A2D39u;
            h ^= h >> 15;
            return h / 4294967296.0;
        }
    }

    /// <summary>Whether window cell i is lit.</summary>
    public static bool Lit(WindowGlowSpec g, int i) => i < NoWindowCell && Hash01(g.Seed, i) < g.Fraction;

    /// <summary>The palette index of cell i.</summary>
    public static int ColourIndex(WindowGlowSpec g, int i)
        => Math.Min(g.Colors.Length - 1, (int)Math.Floor(Hash01(unchecked(g.Seed + 1), i) * g.Colors.Length));

    /// <summary>The 256 texels as "#rrggbb" or "" (dark): what the emission map holds.</summary>
    public static string[] Texels(WindowGlowSpec g)
    {
        var out_ = new string[Cells];
        for (int i = 0; i < Cells; i++) out_[i] = Lit(g, i) ? g.Colors[ColourIndex(g, i)] : "";
        return out_;
    }
}
