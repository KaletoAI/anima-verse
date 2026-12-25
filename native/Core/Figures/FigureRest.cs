using System;
using System.Collections.Generic;
using AnimaNative.Overview;

namespace AnimaNative.Figures;

/// <summary>
/// How often a figure is posed (review 2026-12-25): every frame while someone can see it, else every <see cref="BeatS"/>
/// with the time that has passed since. Where it stands, its orders and its bridges are not this clock's: they go on every
/// frame. Hand derivations: tests/FigureRestTests.cs.
/// </summary>
public sealed class FigureRest
{
    /// <summary>8 Hz, below the quarter second after which the secondary and the cloth motion start over.</summary>
    public const double BeatS = 0.125;

    private readonly double _phase;
    private double _owed, _beat;
    private bool _resting;

    /// <param name="phase">0…1: how much of a beat the first pose of a rest waits, so that not all figures share a frame.</param>
    public FigureRest(double phase) => _phase = Math.Clamp(phase, 0, 1);

    /// <summary>One frame. True: pose the figure now, for <paramref name="due"/> seconds.</summary>
    public bool Step(bool resting, double dt, out double due)
    {
        if (resting && !_resting) _beat = BeatS * _phase;
        _resting = resting;
        _owed += dt;
        due = _owed;
        if (resting && (_owed <= 0 || _owed < _beat - 1e-9)) return false;
        _owed = 0;
        _beat = BeatS;
        return true;
    }
}

/// <summary>What can be seen this frame: the camera's view and the direction the shadow-casting sun shines in.</summary>
/// <param name="Planes">The view's planes, normals outwards: a point is outside where <c>normal · p − d &gt; 0</c>.</param>
/// <param name="Sun">Unit vector the light travels along; null = nothing casts a shadow.</param>
public sealed record FigureSight(Vec3 Eye, IReadOnlyList<(Vec3 Normal, double D)> Planes, Vec3? Sun)
{
    /// <summary>Round the figure (m): its clip may carry the body off its root, a hand or a cloak reaches out.</summary>
    public const double MarginM = 1;
    /// <summary>And per metre of distance: how far the camera may turn or walk until it is asked again (about 11°).</summary>
    public const double TurnShare = 0.2;
    /// <summary>The ground may lie this much below the figure where its shadow falls (m).</summary>
    public const double ShadowDropM = 10;
    /// <summary>No shadow is drawn farther than that from what casts it (m).</summary>
    public const double ShadowMaxM = 140;

    /// <summary>The figure standing at <paramref name="feet"/>, or its shadow, may be in the picture.</summary>
    public bool Sees(Vec3 feet, double height)
    {
        var c = new Vec3(feet.X, feet.Y + height / 2, feet.Z);
        double dx = c.X - Eye.X, dy = c.Y - Eye.Y, dz = c.Z - Eye.Z;
        double reach = MarginM + height + TurnShare * Math.Sqrt(dx * dx + dy * dy + dz * dz);
        var end = c;
        if (Sun is { Y: < 0 } s)
        {
            double length = Math.Min(ShadowMaxM, (height + ShadowDropM) / -s.Y);
            end = new Vec3(c.X + s.X * length, c.Y + s.Y * length, c.Z + s.Z * length);
        }
        foreach (var (n, d) in Planes)
            if (Over(n, d, c) > reach && Over(n, d, end) > reach) return false;
        return true;
    }

    private static double Over(Vec3 n, double d, Vec3 p) => n.X * p.X + n.Y * p.Y + n.Z * p.Z - d;
}
