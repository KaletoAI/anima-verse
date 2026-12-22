using System;
using System.Collections.Generic;

namespace AnimaNative.Scene;

/// <summary>What a screen moves by (the row field <c>motion</c>, kind <c>screen</c>; docs/schnittstellen-3d.md "Moving scenery").</summary>
public sealed record ScreenMotion(int Frames, string Mode, double IntervalS, bool Fade, double SpeedMps, double RunM,
                                  string Glitch, string[] Colors, int Seed);

/// <summary>What a hologram moves by (kind <c>hologram</c>).</summary>
public sealed record HologramMotion(string Mode, double PeriodS, double AmplitudeM, bool Flicker, int Seed);

/// <summary>A fan (kind <c>spin</c>). <c>Parts</c> of all small motions: the material names that move, empty = the whole prop.</summary>
public sealed record SpinMotion(char Axis, double Rpm, bool Reverse, string[] Parts, int Seed);

/// <summary>A lamp, a cable, a string of lanterns in the wind (kind <c>sway</c>): it turns about its upper or lower edge.</summary>
public sealed record SwayMotion(bool PivotTop, char Axis, double AmplitudeDeg, double PeriodS, string[] Parts, int Seed);

/// <summary>A warning or traffic light (kind <c>blink</c>); <c>Seconds</c> only of the pattern <c>sequence</c>, one per part.</summary>
public sealed record BlinkMotion(string Pattern, double PeriodS, double OnShare, double Phase, double[] Seconds, string[] Parts);

/// <summary>A plume (kind <c>steam</c>) from a point of the placed prop before its yaw: metres from the middle of its footprint.</summary>
public sealed record SteamMotion(double X, double Y, double Z, double SizeM, double HeightM, string Amount, string Color, int Seed);

/// <summary>A train line (row field <c>trains</c> of a viaduct): <c>OffsetM</c> = its track right of the centre line, a reversed
/// one runs from the end of the line to its start.</summary>
public sealed record TrainMotion(string Id, double OffsetM, bool Reverse, double IntervalS, double OffsetS, double SpeedMps, int Cars, double CarM,
                                 bool Lights, bool Sound, bool ShakeLights, string Color, int Seed);

/// <summary>A flight path's vehicles (app/core/motion_math.py flight_at / search_aim): `route` loop, back_and_forth or through.</summary>
public sealed record FlightMotion(string Route, int Count, double SpeedMps, int Seed, double SweepM = 0, double SweepPeriodS = 12);

/// <summary>One vehicle now: its arc length, how far it is turned from the way's direction (180 = against it), how much of it is there.</summary>
public readonly record struct FlightState(double S, double TurnDeg, double Keep);

/// <summary>A screen at one moment: the two pictures and how far the second covers the first, the run of a scrolling picture
/// as a share of its length, the brightness, the glitch pattern (0 = none) and the LINEAR colour of its light.</summary>
public readonly record struct ScreenState(int Frame, int Next, double Mix, double Offset, double Gain, int Glitch,
                                          double R, double G, double B);

/// <summary>A hologram at one moment.</summary>
public readonly record struct HologramState(double YawDeg, double LiftM, double Gain);

/// <summary>
/// Paket 6 D7, the moving scenery as pure functions of the motion clock — the SAME arithmetic as app/core/motion_math.py
/// (vectors: shared/test-vectors/motion.json). Every accident is a hash of the seed and the second, so all clients agree.
/// </summary>
public static class MotionMath
{
    public const double FadeS = 1.0;
    public const double GlitchS = 0.25;
    public const int GlitchHz = 20;
    public const double OutageShare = 0.2, OutageS = 0.15, OutageGain = 0.08, PulsePeriodS = 3.0;
    public const double CollapseShare = 0.08, CollapseS = 0.2, CollapseGain = 0.15;

    /// <summary>The chance per second that a glitch starts.</summary>
    public static double GlitchShare(string level) => level switch { "rare" => 0.05, "often" => 0.25, _ => 0 };

    private static double Smooth(double x)
    {
        x = Math.Clamp(x, 0, 1);
        return x * x * (3 - 2 * x);
    }

    /// <summary>Is an accident running? At most one per second, wholly inside it.</summary>
    private static bool Burst(int seed, double t, double share, double length)
    {
        double k = Math.Floor(t);
        int slot = unchecked((int)(long)(2 * k));
        if (WindowGlowMath.Hash01(seed, slot) >= share) return false;
        double start = (1 - length) * WindowGlowMath.Hash01(seed, unchecked(slot + 1));
        return start <= t - k && t - k < start + length;
    }

    private static double Channel(string colour, int at)
    {
        double c = Convert.ToInt32(colour.Substring(at, 2), 16) / 255.0;
        return c <= .04045 ? c / 12.92 : Math.Pow((c + .055) / 1.055, 2.4);
    }

    public static ScreenState Screen(ScreenMotion m, double t)
    {
        int n = Math.Max(1, m.Frames);
        double k = Math.Floor(t / m.IntervalS);
        int frame = (int)(((long)k % n + n) % n), next = (frame + 1) % n;
        double mix = 0;
        if (n > 1 && m.Fade)
        {
            double fade = Math.Min(FadeS, m.IntervalS / 2);
            mix = Smooth((t - k * m.IntervalS - (m.IntervalS - fade)) / fade);
        }
        double offset = 0;
        if (m.Mode is "scroll" or "ticker")
        {
            double run = t * m.SpeedMps / m.RunM;
            offset = run - Math.Floor(run);
        }
        double gain = 1;
        if (m.Mode == "flicker")
        {
            gain = 0.825 + 0.175 * Math.Sin(2 * Math.PI * t / PulsePeriodS);
            if (Burst(m.Seed + 2, t, OutageShare, OutageS)) gain = OutageGain;
        }
        int glitch = Burst(m.Seed + 1, t, GlitchShare(m.Glitch), GlitchS) ? 1 + (int)((long)Math.Floor(t * GlitchHz) % 4096) : 0;
        double Blend(int at)
        {
            double a = Channel(m.Colors[frame], at);
            return a + (Channel(m.Colors[next], at) - a) * mix;
        }
        return new ScreenState(frame, next, mix, offset, gain, glitch, Blend(1), Blend(3), Blend(5));
    }

    public static HologramState Hologram(HologramMotion m, double t)
    {
        double turn = t / m.PeriodS;
        turn -= Math.Floor(turn);
        double gain = m.Flicker && Burst(m.Seed + 3, t, CollapseShare, CollapseS) ? CollapseGain : 1;
        return new HologramState(m.Mode == "turn" ? 360 * turn : 0,
                                 m.Mode == "bob" ? m.AmplitudeM * Math.Sin(2 * Math.PI * turn) : 0, gain);
    }

    // ── Small motions (stage 3) ──

    public const double SwayCalm = 0.2, SwayLean = 0.5, SwaySecond = 0.3, SwaySecondPeriod = 1.7;
    public const double SteamRiseMps = 0.7, SteamRain = 0.6;

    private static double Frac(double x) => x - Math.Floor(x);

    /// <summary>The angle of a fan, 0…360.</summary>
    public static double SpinDeg(SpinMotion m, double t)
    {
        double turn = (Frac(t * m.Rpm / 60) + WindowGlowMath.Hash01(m.Seed, 0)) % 1.0;
        return 360 * (m.Reverse ? 1 - turn : turn);
    }

    /// <summary>The swing at wind strength 0…1; <paramref name="along"/> −1…1 = how much of the wind blows toward the side the
    /// free end moves to at a positive angle.</summary>
    public static double SwayDeg(SwayMotion m, double t, double wind, double along)
    {
        double osc = (1 - SwaySecond) * Math.Sin(2 * Math.PI * (Frac(t / m.PeriodS) + WindowGlowMath.Hash01(m.Seed, 0)))
                     + SwaySecond * Math.Sin(2 * Math.PI * (Frac(t / (m.PeriodS * SwaySecondPeriod)) + WindowGlowMath.Hash01(m.Seed, 1)));
        return m.AmplitudeDeg * ((SwayCalm + (1 - SwayCalm) * wind) * osc + SwayLean * wind * along);
    }

    /// <summary>Whether the lamp burns; of a sequence the burning part (else −1).</summary>
    public static (bool On, int Part) Blink(BlinkMotion m, double t)
    {
        if (m.Pattern == "sequence")
        {
            double whole = 0;
            foreach (double s in m.Seconds) whole += s;
            double at = t - Math.Floor(t / whole) * whole;
            for (int i = 0; i < m.Seconds.Length; i++)
            {
                if (at < m.Seconds[i]) return (true, i);
                at -= m.Seconds[i];
            }
            return (true, m.Seconds.Length - 1);
        }
        double u = Frac(t / m.PeriodS + m.Phase), share = m.OnShare;
        return (m.Pattern == "blink" ? u < share : u < share / 3 || (2 * share / 3 <= u && u < share), -1);
    }

    /// <summary>Puff i has lived the share frac(Age + i / Puffs) of its way up; Alpha is the densest one.</summary>
    public static (int Puffs, double Age, double Alpha) Steam(SteamMotion m, double t, double rain)
    {
        var (puffs, alpha) = m.Amount switch { "light" => (6, 0.10), "heavy" => (16, 0.24), _ => (10, 0.16) };
        return (puffs, Frac(t / (m.HeightM / SteamRiseMps) + WindowGlowMath.Hash01(m.Seed, 0)), alpha * (1 + SteamRain * rain));
    }

    // ── Trains (stage 4) ──

    public const double SparkShare = 0.3, SparkS = 0.12;
    public const double ShakeHz = 12, ShakeDepth = 0.7, ShakeFullM = 4, ShakeEndM = 30;

    /// <summary>The trains on a line of <paramref name="lengthM"/> now, oldest first: run k leaves the start of its way at
    /// <c>OffsetS + k · IntervalS</c>; <c>HeadM</c> = how far its nose has come (past the line's end while the tail is still on it).</summary>
    public static List<(long Run, double HeadM)> TrainRuns(TrainMotion m, double lengthM, double t)
    {
        double at = t - m.OffsetS, way = lengthM + m.Cars * m.CarM;
        var runs = new List<(long, double)>();
        for (long k = (long)Math.Ceiling((at - way / m.SpeedMps) / m.IntervalS); k <= (long)Math.Floor(at / m.IntervalS); k++)
        {
            double head = (at - k * m.IntervalS) * m.SpeedMps;
            if (0 <= head && head < way) runs.Add((k, head));
        }
        return runs;
    }

    /// <summary>Whether the pantograph sparks.</summary>
    public static bool TrainSpark(TrainMotion m, double t) => Burst(m.Seed + 4, t, SparkShare, SparkS);

    /// <summary>What a lamp <paramref name="distanceM"/> from the passing train keeps of its light, 1 = all.</summary>
    public static double TrainShake(TrainMotion m, double t, double distanceM)
    {
        double near = 1 - Smooth((distanceM - ShakeFullM) / (ShakeEndM - ShakeFullM));
        return 1 - ShakeDepth * near * WindowGlowMath.Hash01(m.Seed + 5, unchecked((int)(long)Math.Floor(t * ShakeHz)));
    }

    /// <summary>A drone's half turn at the end of its way, the metres a "through" vehicle fades over, the slower second sweep.</summary>
    public const double TurnS = 2.0, FadeM = 25.0, SweepRatio = 1.618;

    public static FlightState Flight(FlightMotion m, double lengthM, double t, int i)
    {
        bool back = m.Route == "back_and_forth";
        double cycle = back ? 2 * lengthM : lengthM;
        double u = t * m.SpeedMps / cycle + (double)i / m.Count + WindowGlowMath.Hash01(m.Seed, 0);
        double s = (u - Math.Floor(u)) * cycle;
        if (!back) return new FlightState(s, 0, m.Route == "loop" ? 1 : Math.Clamp(Math.Min(s / FadeM, (lengthM - s) / FadeM), 0, 1));
        double half = Math.Min(TurnS / 2, lengthM / m.SpeedMps / 2), turn;
        if (Math.Abs(s - lengthM) < half * m.SpeedMps) turn = 180 * Smooth(.5 + (s - lengthM) / m.SpeedMps / half / 2);
        else
        {
            double near = s < lengthM ? s : s - cycle;
            turn = Math.Abs(near) < half * m.SpeedMps ? 180 + 180 * Smooth(.5 + near / m.SpeedMps / half / 2) : s < lengthM ? 0 : 180;
        }
        return new FlightState(s < lengthM ? s : cycle - s, turn % 360, 1);
    }

    /// <summary>Where a searchlight points on the ground, metres from the point below its vehicle.</summary>
    public static (double X, double Z) SearchAim(FlightMotion m, double t, int i)
    {
        double a = t / m.SweepPeriodS + WindowGlowMath.Hash01(m.Seed, 2 * i + 1);
        double b = t / m.SweepPeriodS / SweepRatio + WindowGlowMath.Hash01(m.Seed, 2 * i + 2);
        return (m.SweepM * Math.Sin(2 * Math.PI * a), m.SweepM * Math.Sin(2 * Math.PI * b));
    }
}
