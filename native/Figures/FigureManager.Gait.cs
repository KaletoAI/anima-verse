using System;
using AnimaNative.Orders;

namespace AnimaNative.Figures;

public partial class FigureManager
{
    /// <summary>
    /// The argument of <see cref="Figure.ScaleClip"/> for a figure moving at <paramref name="speedMS"/> (plan E7 decision 3):
    /// the clip that plays measured its own walking speed on the figure's template (<see cref="ClipExtras.GaitSpeedMS"/>)
    /// → <c>ClipRate(v, g) / CurrentPace</c>, so the player runs at exactly <c>ClipRate(v, g)</c> whatever stand-in pace
    /// <see cref="Figure.Play"/> set; without a measurement <c>ClipRate(v)</c> on top of the pace, capped so the player never
    /// runs above <see cref="OrderWalk.MaxClipRate"/> (pace · scale ≤ 4.0, final review I3); without a usable pace <c>ClipRate(v)</c>.
    /// </summary>
    internal static double GaitScale(Figure fig, double speedMS)
    {
        double pace = fig.CurrentPace;
        bool usablePace = double.IsFinite(pace) && pace > 0;
        if (GaitSpeedOf(fig) is { } g && usablePace) return OrderWalk.ClipRate(speedMS, g) / pace;
        return usablePace ? Math.Min(OrderWalk.ClipRate(speedMS), OrderWalk.MaxClipRate / pace) : OrderWalk.ClipRate(speedMS);
    }

    /// <summary>The measured walking speed of the clip <paramref name="fig"/> plays now, world m/s; null = unmeasured.</summary>
    internal static double? GaitSpeedOf(Figure fig)
        => fig.Player is { } p && fig.CurrentClip.Length > 0 && p.HasAnimation(fig.CurrentClip)
           && fig.Extras.TryGetValue(p.GetAnimation(fig.CurrentClip), out var x) && x.GaitSpeedMS is { } g && double.IsFinite(g) && g > 0
            ? g : null;
}
