using System;

namespace AnimaNative.Sky;

/// <summary>
/// What Godot 4.7.2's tone mappers show for a GREY (servers/rendering/renderer_rd/shaders/effects/tonemap.glsl), with the
/// Environment's defaults: white 1.0, AgX white 16.29 and contrast 1.25. The matrices of ACES and AgX keep a grey grey
/// (their rows sum to 1), so one channel's curve is the whole mapper. The display value is sRGB-encoded and clamped to 0…1
/// like the 8-bit target. Used to give both sides of a mapper switch the same mid grey (<see cref="AtmosphereMixer"/>).
/// </summary>
public static class ToneCurve
{
    // filmic: the exposure bias 2 is baked in (A · 4, B · 2)
    private const double Fa = 0.22 * 4, Fb = 0.30 * 2, Fc = 0.10, Fd = 0.20, Fe = 0.01, Ff = 0.30;
    // aces: the bias 1.8 belongs to the input matrix
    private const double Aa = 0.0245786, Ab = 0.000090537, Ac = 0.983729, Ad = 0.432951, Ae = 0.238081, AcesBias = 1.8;
    // agx: a power toe below mid grey, a shoulder up to the white above it
    private const double Pivot = 0.18, Contrast = 1.25, AgxWhite = 16.29, Head = 1 - Pivot;

    private static readonly double FilmicWhite = Filmic(1), AcesWhite = Aces(AcesBias);
    private static readonly double Toe = (1 / Pivot - 1) * Math.Pow(Pivot, Contrast);
    private static readonly double Slope = Contrast * Math.Pow(Pivot, Contrast - 1) * Toe / Math.Pow(Math.Pow(Pivot, Contrast) + Toe, 2);
    private static readonly double Reach = (AgxWhite - Pivot) * (AgxWhite - Pivot) / Head * Slope;

    private static double Filmic(double x) => (x * (Fa * x + Fc * Fb) + Fd * Fe) / (x * (Fa * x + Fb) + Fd * Ff) - Fe / Ff;
    private static double Aces(double x) => (x * (x + Aa) - Ab) / (x * (Ac * x + Ad) + Ae);
    private static double Agx(double x)
    {
        if (x < Pivot)
        {
            double p = Math.Pow(x, Contrast);
            return p / (p + Toe);
        }
        double s = x - Pivot, up = Slope * s;
        return up * (1 + s / Reach) / (1 + up / Head) + Pivot;
    }

    /// <summary>The display value (sRGB, 0…1) of the exposed linear grey <paramref name="linear"/>; an unknown mapper is linear.</summary>
    public static double Grey(string mapper, double linear)
    {
        double x = Math.Max(0, linear);
        double y = mapper switch
        {
            "filmic" => Filmic(x) / FilmicWhite,
            "aces" => Aces(x * AcesBias) / AcesWhite,
            "agx" => Agx(x),
            _ => x,
        };
        return Math.Clamp(GodotSrgb.FromLinear(Math.Max(0, y)), 0, 1);
    }

    /// <summary>The exposed linear grey the mapper shows as <paramref name="display"/>: 0 for black, for white the smallest one.</summary>
    public static double InverseGrey(string mapper, double display)
    {
        if (display <= 0) return 0;
        double y = GodotSrgb.ToLinear(Math.Min(1, display));
        switch (mapper)
        {
            case "filmic":
                double f = y * FilmicWhite + Fe / Ff;
                return Root(Fa * (1 - f), Fc * Fb - f * Fb, Fd * Fe - f * Fd * Ff);
            case "aces":
                double a = y * AcesWhite;
                return Root(1 - a * Ac, Aa - a * Ad, -Ab - a * Ae) / AcesBias;
            case "agx":
                if (y < Pivot) return Math.Pow(Toe * y / (1 - y), 1 / Contrast);
                double q = y - Pivot;
                return Pivot + Root(Slope / Reach, Slope * (1 - q / Head), -q);
            default: return y;
        }
    }

    /// <summary>The larger root of a·x² + b·x + c.</summary>
    private static double Root(double a, double b, double c) => (-b + Math.Sqrt(Math.Max(0, b * b - 4 * a * c))) / (2 * a);
}
