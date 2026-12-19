using System;
using System.Collections.Generic;
using AnimaNative.Scatter;
using AnimaNative.World;

namespace AnimaNative.Bench;

/// <summary>
/// Paket 3, <c>--bench-lights</c>: the lamp load the light budget is measured with — <see cref="Lit"/> sources the budget
/// of <see cref="Budget"/> lights at once (strong, close round the anchor, alternately omni and a downward spot) and
/// <see cref="Extra"/> weaker ones farther out that only show their halo and light pool. Deterministic: the same anchor
/// gives the same layout on every run.
/// </summary>
public static class BenchLightLoad
{
    public const int Budget = 32;
    public const int Lit = 32;
    public const int Extra = 60;

    /// <summary>One source: its world position (x, z; y = ground + <see cref="ScenePropLight.HeightM"/>) and its light.</summary>
    public readonly record struct Source(double X, double Z, ScenePropLight Light);

    /// <summary>
    /// The layout round (ax, az): the lit ring at radius 8…36 m (golden-angle spiral, intensity 6, range 12, glow 0.15,
    /// height 4; every second one a spot pitch −70 cone 70, bearing towards the anchor), the extra ring at radius 40…110 m
    /// (intensity 2, range 8, glow 0.2, height 3.5, neon on every third).
    /// </summary>
    public static List<Source> Layout(double ax, double az)
    {
        var list = new List<Source>(Lit + Extra);
        double golden = Math.PI * (3 - Math.Sqrt(5));
        for (int i = 0; i < Lit + Extra; i++)
        {
            bool lit = i < Lit;
            double t = lit ? (i + 0.5) / Lit : (i - Lit + 0.5) / Extra;
            double r = lit ? 8 + 28 * t : 40 + 70 * t;
            double a = i * golden;
            double x = ax + r * Math.Sin(a), z = az + r * Math.Cos(a);
            ScenePropLight light;
            if (lit)
            {
                bool spot = i % 2 == 1;
                double toAnchor = (Math.Atan2(ax - x, az - z) * 180 / Math.PI + 360) % 360;
                light = new ScenePropLight(i % 3 == 0 ? "#ffb070" : "#9fd0ff", 6, 12, "none", "always", 0.15, new P2(0, 0), 4)
                {
                    Kind = spot ? "spot" : "omni", DirDeg = spot ? toAnchor : 0, PitchDeg = spot ? -70 : -90, ConeDeg = spot ? 70 : 60,
                };
            }
            else
                light = new ScenePropLight(i % 2 == 0 ? "#ff5fd2" : "#5fffe0", 2, 8, i % 3 == 0 ? "neon" : "none", "always", 0.2,
                                           new P2(0, 0), 3.5);
            list.Add(new Source(x, z, light));
        }
        return list;
    }
}
