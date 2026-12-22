using System;

namespace AnimaNative.Sky;

/// <summary>
/// Paket 6 stage 5: the far air traffic of a skyline (<c>backdrop.air_traffic</c>, § A17c) — lanes of flying cars on a cylinder just
/// before the front towers. The sky shader draws them; where the cars of a lane are follows from the motion second:
/// lane k moves <see cref="SpeedMps"/>(k), every second one the other way round, on a ring of <see cref="Cells"/> places.
/// </summary>
public static class AirTraffic
{
    public const int MaxLanes = 6, Cells = 210;
    public const double RadiusM = 370;
    /// <summary>One place of the ring, about 11 m.</summary>
    public static double CellM => 2 * Math.PI * RadiusM / Cells;
    public static double SpeedMps(int lane) => (15 + 4 * (lane * 2 % 5)) * (lane % 2 == 0 ? 1 : -1);

    /// <summary>The lane's shift in places, wrapped to one round (exact however long the world has been running).</summary>
    public static double Shift(int lane, double t)
    {
        double s = t * SpeedMps(lane) / CellM % Cells;
        return s < 0 ? s + Cells : s;
    }

    /// <summary>The lanes lie from half the tallest tower's height to 1.15 of it; a single one over the roofs.</summary>
    public static double HeightM(int lane, int lanes, double tallest) => tallest * (.5 + .65 * (lanes <= 1 ? .9 : (double)lane / (lanes - 1)));
}
