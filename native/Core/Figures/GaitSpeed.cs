using System;
using System.Collections.Generic;
using System.Linq;

namespace AnimaNative.Figures;

/// <summary>
/// One gait measurement (<see cref="GaitSpeed.Measure"/>): the speed (null = refused) and what it was taken over —
/// the contact and full steps, the whole foot way and the contact time — for the checks' report.
/// </summary>
public readonly record struct GaitMeasure(double? SpeedMS, int ContactSteps, int FullSteps, double WayM, double ContactS, double DurationS);

/// <summary>
/// THE CLIP'S OWN WALKING SPEED (plan E7 Task 3, decision 1): how fast a looping gait clip carries the figure when its
/// planted feet stay on the ground, measured on the rig's own skeleton at fit time with the foot lock's rules
/// (<see cref="FootLock"/>). Hand derivations: native/tests/Derivations/gait_speed.md.
/// </summary>
public static class GaitSpeed
{
    /// <summary>Least foot way over the whole clip for a measurement, m.</summary>
    public const double MinCycleTravelM = 0.2;
    /// <summary>
    /// Least share of the clip's duration with a planted foot for a measurement (gait_speed.md [h], [l]). 0.2 since
    /// 2026-12-17 (it was 0.3): a jog sampled at 30 fps plants each foot for ~5 of its 24 sample steps and the contact-step
    /// rule loses the edges, so its share reads 0.25 … 0.46 by rig — the licensed jog read 0.25 / 0.292 on four of eleven
    /// real rigs and was refused as unmeasured.
    /// </summary>
    public const double MinContactShare = 0.2;

    /// <summary>
    /// The speed in m/s at which <paramref name="tracks"/> (the four <see cref="FootLock.ContactPoints"/> per sample, in
    /// any unit with <paramref name="unitsPerM"/> units per metre, IN PLACE) walk: every point to cm with the lowest
    /// contact-point height as the floor, the foot-lock path over them, its way over the time of the FULLY planted steps
    /// (all contact steps when there is none). Null without all four points, with fewer than 2 times, with a whole way
    /// below <see cref="MinCycleTravelM"/> or contact during less than <see cref="MinContactShare"/> of the duration.
    /// </summary>
    public static double? FromTracks(IReadOnlyDictionary<string, V3[]> tracks, double[] times, double unitsPerM)
        => Measure(tracks, times, unitsPerM).SpeedMS;

    /// <summary><see cref="FromTracks"/> with what the speed was taken over (the counts are 0 when refused before the path).</summary>
    public static GaitMeasure Measure(IReadOnlyDictionary<string, V3[]> tracks, double[] times, double unitsPerM)
    {
        var none = new GaitMeasure(null, 0, 0, 0, 0, times.Length >= 2 ? times[^1] - times[0] : 0);
        if (times.Length < 2 || !(unitsPerM > 0) || !double.IsFinite(unitsPerM)) return none;
        if (FootLock.ContactPoints.Any(p => !tracks.TryGetValue(p, out var t) || t.Length != times.Length)) return none;
        double span = times[^1] - times[0];
        if (!(span > 0)) return none;

        // (1) centimetres over the lowest contact-point height of the whole clip.
        double toCm = 100 / unitsPerM;
        double floor = double.PositiveInfinity;
        foreach (var name in FootLock.ContactPoints)
            foreach (var p in tracks[name])
                if (FootLock.Finite(p)) floor = Math.Min(floor, p.Y * toCm);
        if (!double.IsFinite(floor)) return none;
        var cm = FootLock.ContactPoints.ToDictionary(n => n,
            n => tracks[n].Select(p => new V3(p.X * toCm, p.Y * toCm - floor, p.Z * toCm)).ToArray());

        // (2) the foot lock's own rules.
        double fps = (times.Length - 1) / span;
        var ground = FootLock.GroundHeights(cm, new Dictionary<string, double>());
        var weights = FootLock.ContactWeights(cm, ground, fps);
        var path = FootLock.FootLockPath(cm, weights);

        // (3) the contact steps by FootLockPath's rule, (4) the way and time of the full ones.
        double way = 0, contactS = 0, fullWay = 0, fullS = 0, contactWay = 0;
        int contactSteps = 0, fullSteps = 0;
        for (int f = 0; f + 1 < times.Length && f + 1 < path.Count; f++)
        {
            double dx = path[f + 1].X - path[f].X, dz = path[f + 1].Z - path[f].Z;
            double step = Math.Sqrt(dx * dx + dz * dz);
            way += step;
            // One pass, two sums: all usable points and the fully planted ones; the fully planted points alone steer
            // the step whenever there is one (FootLockPath).
            double sumAll = 0, sumFull = 0;
            foreach (var name in FootLock.ContactPoints)
            {
                var w = weights[name];
                var pts = cm[name];
                double ws = Math.Min(w[f], w[f + 1]);
                if (!(ws > 0) || !FootLock.Finite(pts[f]) || !FootLock.Finite(pts[f + 1])) continue;
                sumAll += ws;
                if (ws >= FootLock.Full) sumFull += ws;
            }
            bool full = sumFull > 0;
            if ((full ? sumFull : sumAll) < FootLock.MinWeight) continue;
            double dt = times[f + 1] - times[f];
            contactS += dt;
            contactWay += step;
            contactSteps++;
            if (full)
            {
                fullS += dt;
                fullWay += step;
                fullSteps++;
            }
        }
        double? speed = null;
        if (way / 100 >= MinCycleTravelM && contactS >= MinContactShare * span)
        {
            double v = fullS > 0 ? fullWay / 100 / fullS : contactWay / 100 / contactS;
            if (double.IsFinite(v) && v > 0) speed = v;
        }
        return new GaitMeasure(speed, contactSteps, fullSteps, way / 100, contactS, span);
    }

    /// <summary>
    /// The four contact points of <paramref name="clip"/> posed on <paramref name="rig"/> at <paramref name="times"/>, raw
    /// in the rig's world (template units); null when the rig lacks one of them.
    /// </summary>
    public static Dictionary<string, V3[]>? ContactTracks(ProbeClip clip, ProbeRig rig, IReadOnlyList<double> times)
    {
        var byKey = rig.BonesByKey();
        var bones = FootLock.ContactPoints.Select(p => byKey.TryGetValue(p.ToLowerInvariant(), out int b) ? b : -1).ToArray();
        if (bones.Any(b => b < 0)) return null;
        var pose = new RigPose(rig);
        var tracks = FootLock.ContactPoints.ToDictionary(p => p, _ => new V3[times.Count]);
        for (int k = 0; k < times.Count; k++)
        {
            pose.Pose(clip, times[k]);
            for (int i = 0; i < bones.Length; i++) tracks[FootLock.ContactPoints[i]][k] = pose.WorldPosition(bones[i]);
        }
        return tracks;
    }
}
