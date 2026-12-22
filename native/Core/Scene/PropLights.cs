using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Overview;
using AnimaNative.World;

namespace AnimaNative.Scene;

/// <summary>
/// What the selection needs of one light source (lightPool.ts <c>LightSourceView</c>); an empty room = none. Paket 3 adds
/// what the effect selection and the light pool read: the intensity, the kind, a spot's world direction (unit vector)
/// and how high the source hangs above its base (the drop of its light pool).
/// </summary>
public sealed record LightSourceView(string Id, Vec3 Pos, double RangeM, string When, string RoomId = "",
                                     double Intensity = 0, string Kind = "omni", Vec3 Dir = default, double DropM = 0);

/// <summary>Where the camera stands and looks (unit forward) and half its vertical field of view, for the effect selection.</summary>
public readonly record struct ViewCone(Vec3 Camera, Vec3 Forward, double HalfFovDeg);

/// <summary>One light pool this frame (Paket 3 D7): the source and the pool's opacity (0 = hidden).</summary>
public readonly record struct PoolOutput(string SourceId, double Opacity);

/// <summary>One pool slot as the fade sees it: which source it shows (<c>""</c> = none) and at what gain.</summary>
public readonly record struct LightSlotState(string Id, double Gain);

/// <summary>
/// The pure half of the prop light pool, a port of the browser scene's lightPool.ts (<c>pickLights</c>,
/// <c>flickerFactor</c>, <c>nightLightGain</c>, <c>haloVisible</c>, <c>fireColourMix</c>, <c>stepLightSlot</c>,
/// <c>lightPositionInFrame</c>), checked against shared/test-vectors/light_pool.json (hand derivations in
/// native/tests/Derivations/light_pool.md).
/// </summary>
public static class PropLights
{
    /// <summary><c>LIGHT_POOL_SIZE</c>: six permanent slots (three compiles the light count into every lit shader).</summary>
    public const int PoolSize = 6;
    /// <summary>Paket 3: the most slots a light budget can ask for (§ A17b <c>light_budget</c> 6…32).</summary>
    public const int MaxSlots = 32;
    /// <summary>The share of a lamp's light its near-field twin takes back right at the lamp. More than this (0.97) leaves a
    /// bright ring on the wall at the twin's edge.</summary>
    public const double NearShare = 0.93;
    /// <summary>
    /// The reach of a lamp's NEAR-FIELD TWIN, metres: a negative omni at the same place with <see cref="NearShare"/> of the
    /// lamp's energy. 1/d² puts many times white on whatever stands a hand's breadth from a lamp — its own housing, the wall
    /// behind it — and the bloom made a ball of over a metre of it. With the twin the light at distance d is
    /// <c>I/d² · (W(d/range) − share · W(d/near))</c>, <c>W(x) = (1 − x⁴)₊²</c>: unchanged from <c>near</c> on, at most about
    /// <c>1.09 · I/near²</c> between a third of <c>near</c> and <c>near</c>. The reach grows with √I, so that ceiling is the
    /// same for every lamp (I/near² = 3), up to 1.5 m and half the lamp's own range. Only a lamp with a <c>glow_m</c> has a
    /// twin: its glow says how large the bright patch is. A neon sign or a screen (glow_m 0) keeps its light on the wall.
    /// </summary>
    public static double NearRangeM(double intensity, double rangeM, double glowM)
    {
        if (!(glowM > 0)) return 0;
        double near = Math.Min(1.5, Math.Sqrt(Math.Max(0, intensity) / 3));
        return rangeM > 0 ? Math.Min(near, rangeM / 2) : near;
    }

    /// <summary>The light on a surface facing the lamp at distance <paramref name="d"/>, twin included (three units).</summary>
    public static double IlluminanceAt(double intensity, double rangeM, double glowM, double d)
    {
        static double Window(double x) => Math.Pow(Math.Max(0, 1 - Math.Pow(x, 4)), 2);
        double near = NearRangeM(intensity, rangeM, glowM);
        double w = (rangeM > 0 ? Window(d / rangeM) : 1) - (near > 0 ? NearShare * Window(d / near) : 0);
        return Math.Max(0, intensity) * w / (d * d);
    }
    /// <summary>Paket 3 D6: a source outside the view cone (and farther than its range) counts this much.</summary>
    public const double OffViewWeight = 0.35;
    /// <summary>Paket 3 D6: the view cone's margin over half the field of view, degrees.</summary>
    public const double ViewMarginDeg = 15;
    /// <summary>
    /// Paket 3 D7: the most light pools shown at once — Godot clusters at most 32 decals (project setting
    /// <c>max_clustered_elements</c> = 32 per element type); the pools nearest the viewer win.
    /// </summary>
    public const int MaxPools = 32;
    /// <summary>Paket 3 D6: a source that holds a slot counts this much more (no flip-flop between equals).</summary>
    public const double KeepBonus = 1.5;
    /// <summary>The selection runs at 5 Hz (<c>elapsed ≥ .2</c>).</summary>
    public const double SelectIntervalS = 0.2;
    /// <summary>A slot fades in and out over 0.4 s.</summary>
    public const double FadeS = 0.4;
    /// <summary>The fire's dip colour <c>#ff6a20</c>.</summary>
    public const string FireColour = "#ff6a20";
    /// <summary>The flicker phase step between the flames of one source (the golden angle): flame 0 keeps the source's phase.</summary>
    public const double FlamePhaseStep = 2.399963229728653;
    /// <summary>How many halos a light has: one per point, a light without points has one at the lamp.</summary>
    public static int FlameCount(ScenePropLight light) => Math.Max(1, light.Points.Length);

    /// <summary>
    /// <c>pickLights</c>: candidates are the sources with (when ≠ night or night &gt; .3), a shown room (or none) and a 3D
    /// distance to the focus ≤ range_m + 30; nearest first (stable), the first <paramref name="n"/> win; a previous slot
    /// whose id still wins keeps it, the other winners fill the empty slots in distance order; trailing empty slots go.
    /// </summary>
    public static List<string> PickLights(IReadOnlyList<LightSourceView> sources, Vec3 focus, int n, double night,
                                          ISet<string> visibleRooms, IReadOnlyList<string>? previous = null)
    {
        double Distance(LightSourceView s)
        {
            double dx = s.Pos.X - focus.X, dy = s.Pos.Y - focus.Y, dz = s.Pos.Z - focus.Z;
            return Math.Sqrt(dx * dx + dy * dy + dz * dz);
        }
        var winners = sources.Where(s => (s.When != "night" || night > .3)
                                         && (s.RoomId.Length == 0 || visibleRooms.Contains(s.RoomId))
                                         && Distance(s) <= s.RangeM + 30)
                             .OrderBy(Distance)   // LINQ's OrderBy is stable, like Array.prototype.sort
                             .Take(Math.Max(0, n))
                             .Select(s => s.Id)
                             .ToList();
        return AssignSlots(winners, n, previous);
    }

    /// <summary>
    /// The slot keeping both selections share: a previous slot whose id still wins keeps it, the other winners fill the empty
    /// slots in their order; trailing empty slots go.
    /// </summary>
    public static List<string> AssignSlots(IReadOnlyList<string> winners, int n, IReadOnlyList<string>? previous)
    {
        var slots = new string[Math.Max(0, n)];
        var won = new HashSet<string>(winners);
        for (int i = 0; i < slots.Length; i++)
        {
            var prev = previous is not null && i < previous.Count ? previous[i] : null;
            slots[i] = prev is not null && won.Contains(prev) ? prev : "";
        }
        var free = new Queue<string>(winners.Where(id => !slots.Contains(id)));
        var assigned = slots.Select(id => id.Length > 0 ? id : free.Count > 0 ? free.Dequeue() : "").ToList();
        while (assigned.Count > 0 && assigned[^1].Length == 0) assigned.RemoveAt(assigned.Count - 1);
        return assigned;
    }

    /// <summary>The 3D distance of two points.</summary>
    public static double Distance(Vec3 a, Vec3 b)
    {
        double dx = a.X - b.X, dy = a.Y - b.Y, dz = a.Z - b.Z;
        return Math.Sqrt(dx * dx + dy * dy + dz * dz);
    }

    /// <summary>
    /// Paket 3 D6, the effect of a source at the viewer: <c>s = I·R²/max(d, 1)² · v</c> with <c>d</c> = the nearer of the
    /// camera and the focus, <c>v</c> = 1 when the source lies within half the field of view + 15° of the camera's forward
    /// axis or <c>d &lt; R</c> (the viewer stands in its light), else 0.35; a source that holds a slot counts ×1.5.
    /// </summary>
    public static double Effect(LightSourceView s, Vec3 focus, ViewCone? view, bool assigned)
    {
        double d = Distance(s.Pos, focus);
        double vis = 1;
        if (view is { } v)
        {
            d = Math.Min(d, Distance(s.Pos, v.Camera));
            if (d >= s.RangeM)
            {
                double tx = s.Pos.X - v.Camera.X, ty = s.Pos.Y - v.Camera.Y, tz = s.Pos.Z - v.Camera.Z;
                double len = Math.Sqrt(tx * tx + ty * ty + tz * tz);
                double cos = len > 1e-9 ? (tx * v.Forward.X + ty * v.Forward.Y + tz * v.Forward.Z) / len : 1;
                double angle = Math.Acos(Math.Clamp(cos, -1, 1)) * 180 / Math.PI;
                vis = angle <= v.HalfFovDeg + ViewMarginDeg ? 1 : OffViewWeight;
            }
        }
        double m = Math.Max(d, 1);
        double score = s.Intensity * s.RangeM * s.RangeM / (m * m) * vis;
        return assigned ? score * KeepBonus : score;
    }

    /// <summary>
    /// Paket 3 D6, the selection under a light budget: the candidates of <see cref="PickLights"/> (night gate, shown room,
    /// distance to the focus or the camera ≤ range_m + 30) ranked by <see cref="Effect"/>, highest first (ties: nearer to
    /// the focus first, then the registration order); the first <paramref name="n"/> win and keep their slots.
    /// </summary>
    public static List<string> PickByEffect(IReadOnlyList<LightSourceView> sources, Vec3 focus, ViewCone? view, int n,
                                            double night, ISet<string> visibleRooms, IReadOnlyList<string>? previous = null)
    {
        var held = previous is null ? new HashSet<string>() : new HashSet<string>(previous.Where(id => id.Length > 0));
        var winners = sources
            .Where(s => (s.When != "night" || night > .3)
                        && (s.RoomId.Length == 0 || visibleRooms.Contains(s.RoomId))
                        && Math.Min(Distance(s.Pos, focus), view is { } v ? Distance(s.Pos, v.Camera) : double.MaxValue)
                           <= s.RangeM + 30)
            .Select((s, i) => (s, i, e: Effect(s, focus, view, held.Contains(s.Id)), d: Distance(s.Pos, focus)))
            .OrderByDescending(x => x.e).ThenBy(x => x.d).ThenBy(x => x.i)
            .Take(Math.Max(0, n))
            .Select(x => x.s.Id)
            .ToList();
        return AssignSlots(winners, n, previous);
    }

    /// <summary>
    /// Paket 3 D2: a spot's direction as a unit vector — <c>dir_deg</c> a compass bearing (0 = south/+z, 90 = east/+x),
    /// <c>pitch_deg</c> −90 straight down … 90 straight up: <c>(sin d·cos p, sin p, cos d·cos p)</c>.
    /// </summary>
    public static Vec3 SpotDirection(double dirDeg, double pitchDeg)
    {
        double d = dirDeg * Math.PI / 180, p = pitchDeg * Math.PI / 180;
        return new Vec3(Math.Sin(d) * Math.Cos(p), Math.Sin(p), Math.Cos(d) * Math.Cos(p));
    }

    /// <summary>
    /// Paket 3 D7: the light pool on the ground under a source — radius <c>min(R, 2·drop + 1)</c>, and a spot that looks
    /// down throws it ahead along its bearing by <c>min(R/2, drop/tan|pitch|)</c>; a spot level or upwards has none (null).
    /// Returns (dx, dz, radius) relative to the source.
    /// </summary>
    public static (double Dx, double Dz, double Radius)? PoolShape(string kind, Vec3 dir, double rangeM, double dropM)
    {
        double drop = Math.Max(0, dropM);
        double radius = Math.Min(rangeM, 2 * drop + 1);
        if (kind != "spot") return (0, 0, radius);
        if (dir.Y >= -1e-6) return null;
        double horiz = Math.Sqrt(dir.X * dir.X + dir.Z * dir.Z);
        if (horiz < 1e-6) return (0, 0, radius);
        double ahead = Math.Min(rangeM / 2, drop * horiz / -dir.Y);
        return (dir.X / horiz * ahead, dir.Z / horiz * ahead, radius);
    }

    /// <summary>Paket 3 (acceptance M1): the ground a light pool stands in for — a nominal Lambert albedo.</summary>
    public const double PoolGroundAlbedo = 0.25;

    /// <summary>
    /// Paket 3 (acceptance finding M1, 2026-12-19): the radiance the REAL light would give the ground at the pool's centre,
    /// as the pool decal's emission energy — so a source that drops out of the budget keeps its brightness on the ground
    /// instead of jumping. The light model is the pool's own (class doc of PropLightPool):
    /// <c>L = (albedo/π) · I · N·L · (1 − (d/R)⁴)₊² / d²</c> with N·L = drop/d for a level ground, d the distance from the
    /// source to the centre (<c>√(drop² + ahead²)</c>, ahead = the spot's throw of <see cref="PoolShape"/>; 0 for an
    /// omni), drop floored at 0.5 m (a lamp lying on the ground would otherwise burn white), albedo
    /// <see cref="PoolGroundAlbedo"/>. The radial map's falloff (1 → 0.35 at 0.55 of the radius, radius 2·drop + 1) already
    /// follows the cube law <c>(drop/d)³</c> within a few percent there.
    /// </summary>
    public static double PoolRadiance(double intensity, double rangeM, double dropM, double aheadM)
    {
        double drop = Math.Max(0.5, dropM);
        double d = Math.Sqrt(drop * drop + aheadM * aheadM);
        double window = rangeM > 0 ? Math.Pow(Math.Max(0, 1 - Math.Pow(d / rangeM, 4)), 2) : 1;
        return PoolGroundAlbedo / Math.PI * Math.Max(0, intensity) * (drop / d) * window / (d * d);
    }

    /// <summary>
    /// <c>flickerFactor</c>: two phased waves, candle 8 Hz ±.08, fire 4 Hz ±.25; Paket 3 D5 <c>neon</c> (<see cref="NeonFactor"/>)
    /// and <c>pulse</c> (3 s breathing 0.65…1: <c>0.825 + 0.175·sin(2π·t/3 + phase)</c>); Paket 5 <c>buzz</c>
    /// (<see cref="BuzzFactor"/>); anything else 1.
    /// </summary>
    public static double FlickerFactor(string kind, double t, double phase)
    {
        if (kind == "neon") return NeonFactor(t, phase);
        if (kind == "buzz") return BuzzFactor(t, phase);
        if (kind == "pulse") return 0.825 + 0.175 * Math.Sin(2 * Math.PI * t / 3 + phase);
        double hz = kind == "candle" ? 8 : 4;
        double a = kind == "candle" ? .08 : kind == "fire" ? .25 : 0;
        double t0 = t * hz * Math.PI * 2 + phase;
        return 1 + a * (Math.Sin(t0) + Math.Sin(t0 * Math.Sqrt(2))) / 2;
    }

    /// <summary>Paket 3 D5: the share of seconds in which a neon tube drops out (one in five → about every 5 s).</summary>
    public const double NeonOutageShare = 0.2;
    /// <summary>Paket 3 D5: how long one outage lasts, seconds.</summary>
    public const double NeonOutageS = 0.15;
    /// <summary>Paket 3 D5: what is left of the light during an outage.</summary>
    public const double NeonOutageLevel = 0.08;

    /// <summary>
    /// Paket 3 D5, <c>neon</c>: a steady tube with a faint hum (<c>1 + .02·sin(2π·1.3t + φ) + .01·sin(2π·7.1t + 3φ)</c>)
    /// and rare short outages: second <c>k = ⌊t⌋</c> of the source with seed <c>s = ⌊φ/2π · 65536⌋</c> has one when
    /// <c>Hash01(s, 2k) &lt; 0.2</c>, starting at <c>0.85·Hash01(s, 2k+1)</c> into the second and lasting 0.15 s at 0.08.
    /// A pure function of (t, φ); <see cref="WindowGlowMath.Hash01"/> is the shared hash.
    /// </summary>
    public static double NeonFactor(double t, double phase)
    {
        long k = (long)Math.Floor(t);
        double u = t - k;
        double turns = phase / (2 * Math.PI);
        int seed = (int)Math.Floor((turns - Math.Floor(turns)) * 65536);
        int slot = unchecked((int)(2 * k));
        if (WindowGlowMath.Hash01(seed, slot) < NeonOutageShare)
        {
            double start = 0.85 * WindowGlowMath.Hash01(seed, unchecked(slot + 1));
            if (u >= start && u < start + NeonOutageS) return NeonOutageLevel;
        }
        return 1 + .02 * Math.Sin(2 * Math.PI * 1.3 * t + phase) + .01 * Math.Sin(2 * Math.PI * 7.1 * t + 3 * phase);
    }

    /// <summary>Paket 5 D6: the share of seconds in which a failing tube stutters.</summary>
    public const double BuzzBurstShare = 0.6;
    /// <summary>Paket 5 D6: the share of dark eighths in a stuttering second.</summary>
    public const double BuzzDarkShare = 0.4;
    /// <summary>Paket 5 D6: what is left of the light in a dark eighth.</summary>
    public const double BuzzDarkLevel = 0.05;

    /// <summary>
    /// Paket 5 D6, <c>buzz</c>: a failing tube. With the seed <c>s</c> of <see cref="NeonFactor"/>, second <c>n = ⌊t⌋</c>
    /// stutters when <c>Hash01(s, n) &lt; 0.6</c>; the eighth <c>k = ⌊8t⌋</c> of such a second is dark (0.05) when
    /// <c>Hash01(s + 1, k) &lt; 0.4</c>. Otherwise the hum <c>1 + .04·sin(2π·9t + φ)</c>.
    /// </summary>
    public static double BuzzFactor(double t, double phase)
    {
        double turns = phase / (2 * Math.PI);
        int seed = (int)Math.Floor((turns - Math.Floor(turns)) * 65536);
        int n = unchecked((int)(long)Math.Floor(t));
        int k = unchecked((int)(long)Math.Floor(8 * t));
        if (WindowGlowMath.Hash01(seed, n) < BuzzBurstShare && WindowGlowMath.Hash01(seed + 1, k) < BuzzDarkShare) return BuzzDarkLevel;
        return 1 + .04 * Math.Sin(2 * Math.PI * 9 * t + phase);
    }

    /// <summary>three's <c>MathUtils.smoothstep</c>.</summary>
    public static double SmoothStep(double x, double lo, double hi)
    {
        if (x <= lo) return 0;
        if (x >= hi) return 1;
        double t = (x - lo) / (hi - lo);
        return t * t * (3 - 2 * t);
    }

    /// <summary><c>nightLightGain</c>: a night lamp fades in between night .3 and .6, every other lamp is at 1.</summary>
    public static double NightLightGain(string when, double night) => when == "night" ? SmoothStep(night, .3, .6) : 1;

    /// <summary><c>haloVisible</c>: the room is shown and (when ≠ night or night &gt; .3).</summary>
    public static bool HaloVisible(bool roomShown, string when, double night) => roomShown && (when != "night" || night > .3);

    /// <summary><c>fireColourMix</c>: how far a fire leans towards <see cref="FireColour"/> (0.1 at the deepest dip).</summary>
    public static double FireColourMix(double t, double phase) => Math.Max(0, (1 - FlickerFactor("fire", t, phase)) / .25) * .1;

    /// <summary><c>stepLightSlot</c>: the wanted id fades in; another id fades out first and is swapped only at gain 0.</summary>
    public static LightSlotState StepLightSlot(LightSlotState slot, string wanted, double dt)
    {
        if (slot.Id != wanted)
        {
            double gain = Math.Max(0, slot.Gain - dt / FadeS);
            return new LightSlotState(gain == 0 ? wanted : slot.Id, gain);
        }
        return new LightSlotState(slot.Id, Math.Min(1, slot.Gain + dt / FadeS));
    }

    /// <summary>
    /// <c>lightPositionInFrame</c> (<c>placementLightPosition</c>): the base anchor (anchor x, bottom, anchor z) through
    /// the parent's column-major world matrix, then + (offset x, height, offset z) in world metres.
    /// </summary>
    public static Vec3 LightPositionInFrame(IReadOnlyList<double> frame, double anchorX, double anchorZ, double bottom,
                                            double offsetX, double offsetZ, double heightM)
    {
        double ax = anchorX, ay = bottom, az = anchorZ;
        double w = frame[3] * ax + frame[7] * ay + frame[11] * az + frame[15];
        return new Vec3((frame[0] * ax + frame[4] * ay + frame[8] * az + frame[12]) / w + offsetX,
                        (frame[1] * ax + frame[5] * ay + frame[9] * az + frame[13]) / w + heightM,
                        (frame[2] * ax + frame[6] * ay + frame[10] * az + frame[14]) / w + offsetZ);
    }
}

/// <summary>What the pool asks the scene to show for one slot this frame (Paket 3: the kind, a spot's direction and cone).</summary>
public readonly record struct LightSlotOutput(string SourceId, Vec3 Pos, double RangeM, string Colour, double FireMix, double Intensity,
                                              string Kind = "omni", Vec3 Dir = default, double ConeDeg = 0);

/// <summary>What the pool asks the scene to show for one halo this frame; <c>Index</c> = the source's flame (light point).</summary>
public readonly record struct HaloOutput(string SourceId, bool Visible, double Opacity, int Index = 0);

/// <summary>
/// The per-frame state of <c>LightPool</c> (lightPool.ts) without a renderer: every registered source, the slots, the 5 Hz
/// selection and the per-frame fade/flicker. The Godot side (World/PropLightPool.cs) only copies the outputs onto its
/// lights, halo quads and light pools.
///
/// Paket 3 D1: without a <see cref="Budget"/> (the world sets no <c>light_budget</c>) everything is today's — six slots,
/// <see cref="PropLights.PickLights"/>, no light pools. With a budget the first <c>Budget</c> of <see cref="PropLights.MaxSlots"/>
/// slots are used, chosen by <see cref="PropLights.PickByEffect"/>, and every candidate gets a light pool whose opacity
/// is its flicker × night gain × (1 − the gain of its slot): a source fading out of its slot fades into its pool.
/// </summary>
public sealed class LightPoolState
{
    private sealed class Source
    {
        public required LightSourceView View;
        public required ScenePropLight Light;
        public double Phase;
        public bool Muted;
        /// <summary>Paket 6: what a screen's picture makes of the light — its colour (null = the light's own) and brightness.</summary>
        public string? Colour;
        public double Gain = 1;
    }

    private readonly Dictionary<string, Source> _sources = new();
    private readonly LightSlotState[] _slots = Enumerable.Repeat(new LightSlotState("", 0), PropLights.MaxSlots).ToArray();
    private List<string> _selected = new();
    private readonly List<PoolOutput> _pools = new();
    private double _elapsed = PropLights.SelectIntervalS;
    private double _time;
    private double _night = 1;
    private int _serial;
    private int? _budget;

    /// <summary>Paket 6 (<c>--shot-time</c>): the flicker clock stands at this second; null = it runs.</summary>
    public double? PinnedTime { get; set; }

    /// <summary>Paket 6 stage 4: what a passing train leaves of a source's light (id, position → 1 = all of it); null = no such train.</summary>
    public Func<string, Vec3, double>? ShakeOf { get; set; }
    private double Shake(Source s) => ShakeOf?.Invoke(s.View.Id, s.View.Pos) ?? 1;

    public int Count => _sources.Count;
    public IReadOnlyList<string> Selected => _selected;
    /// <summary>The slots in use: six without a budget, else the budget.</summary>
    public IReadOnlyList<LightSlotState> Slots => _slots.Take(SlotCount).ToArray();
    /// <summary>The light pools of the last update (empty without a budget).</summary>
    public IReadOnlyList<PoolOutput> Pools => _pools;

    /// <summary>
    /// Paket 3: the light budget in force (the world's <c>light_budget</c> capped by the graphics option), null = today's
    /// nearest-six selection without pools. A change selects again at the next update.
    /// </summary>
    public int? Budget
    {
        get => _budget;
        set
        {
            int? v = value is { } b ? Math.Clamp(b, 1, PropLights.MaxSlots) : null;
            if (v == _budget) return;
            _budget = v;
            _elapsed = PropLights.SelectIntervalS;
        }
    }

    /// <summary>How many slots the selection fills.</summary>
    public int SlotCount => _budget ?? PropLights.PoolSize;

    /// <summary><c>register</c>: a source keeps its place independently of any mesh; the next update selects again.</summary>
    public string Register(ScenePropLight light, Vec3 pos, string roomId, double phase, Vec3? dir = null)
    {
        var id = (++_serial).ToString(System.Globalization.CultureInfo.InvariantCulture);
        var d = dir ?? PropLights.SpotDirection(light.DirDeg, light.PitchDeg);
        _sources[id] = new Source
        {
            View = new LightSourceView(id, pos, light.RangeM, light.When, roomId, light.Intensity, light.Kind, d,
                                       Math.Max(0.3, light.HeightM)),
            Light = light, Phase = phase,
        };
        _elapsed = PropLights.SelectIntervalS;
        return id;
    }

    public void Move(string id, Vec3 pos)
    {
        if (_sources.TryGetValue(id, out var s)) s.View = s.View with { Pos = pos };
    }

    /// <summary>Paket 6: a spot shines another way (unit direction) from another height over the ground.</summary>
    public void Aim(string id, Vec3 dir, double dropM)
    {
        if (_sources.TryGetValue(id, out var s)) s.View = s.View with { Dir = dir, DropM = Math.Max(0.3, dropM) };
    }

    public Vec3? PositionOf(string id) => _sources.TryGetValue(id, out var s) ? s.View.Pos : null;

    public ScenePropLight? LightOf(string id) => _sources.TryGetValue(id, out var s) ? s.Light : null;

    public LightSourceView? ViewOf(string id) => _sources.TryGetValue(id, out var s) ? s.View : null;

    /// <summary>
    /// Paket 5 D5: the source's own brightness at the last update — flicker × night gain, without the slot fade — so a
    /// sign's tubes follow its light whether or not the light holds a slot. Null for an unknown source.
    /// </summary>
    public double? FactorOf(string id) => _sources.TryGetValue(id, out var s)
        ? PropLights.FlickerFactor(s.Light.Flicker, _time, s.Phase) * PropLights.NightLightGain(s.View.When, _night) * s.Gain * Shake(s) : null;

    /// <summary>
    /// Paket 6 D8: the source takes the colour (null = its own) and the brightness of a moving picture until told otherwise —
    /// in its slot, its halo and its light pool alike. The selection keeps going by the light's own strength.
    /// </summary>
    public void Drive(string id, string? colour, double gain)
    {
        if (_sources.TryGetValue(id, out var s)) (s.Colour, s.Gain) = (colour, gain);
    }

    /// <summary>The colour the source shines in now.</summary>
    public string? ColourOf(string id) => _sources.TryGetValue(id, out var s) ? s.Colour ?? s.Light.Color : null;

    /// <summary>A muted source keeps its place but lights nothing: no slot, halo or pool (the <c>no-signs</c> switch).</summary>
    public void Mute(string id, bool muted)
    {
        if (!_sources.TryGetValue(id, out var s) || s.Muted == muted) return;
        s.Muted = muted;
        _elapsed = PropLights.SelectIntervalS;
    }

    /// <summary><c>remove</c>: once; the next update selects again.</summary>
    public bool Remove(string id)
    {
        if (!_sources.Remove(id)) return false;
        _elapsed = PropLights.SelectIntervalS;
        return true;
    }

    /// <summary>
    /// <c>update(dt, focus, night, visibleRooms)</c>: select at 5 Hz, fade and flicker every frame. Returns one output per
    /// slot of <see cref="PropLights.MaxSlots"/> (an unused or empty slot has intensity 0) and one halo output per flame;
    /// the light pools are in <see cref="Pools"/>. <paramref name="view"/> is the camera for the effect selection (a
    /// budget only).
    /// </summary>
    public (LightSlotOutput[] Slots, List<HaloOutput> Halos) Update(double dt, Vec3 focus, double night, ISet<string> visibleRooms,
                                                                   ViewCone? view = null)
    {
        _time = PinnedTime ?? _time + dt;
        _night = night;
        _elapsed += dt;
        int n = SlotCount;
        if (_elapsed >= PropLights.SelectIntervalS)
        {
            _elapsed = 0;
            var views = _sources.Values.Where(s => !s.Muted).Select(s => s.View).ToList();
            _selected = _budget is null
                ? PropLights.PickLights(views, focus, n, night, visibleRooms, _selected)
                : PropLights.PickByEffect(views, focus, view, n, night, visibleRooms, _selected);
        }
        bool Active(Source s) => !s.Muted && (s.View.RoomId.Length == 0 || visibleRooms.Contains(s.View.RoomId));
        double Factor(Source s) => PropLights.FlickerFactor(s.Light.Flicker, _time, s.Phase) * PropLights.NightLightGain(s.View.When, night) * s.Gain * Shake(s);
        var halos = new List<HaloOutput>();
        foreach (var s in _sources.Values)
            if (s.Light.GlowM > 0)
            {
                bool visible = PropLights.HaloVisible(Active(s), s.View.When, night);
                double gain = PropLights.NightLightGain(s.View.When, night) * s.Gain * Shake(s);
                for (int k = 0, fl = PropLights.FlameCount(s.Light); k < fl; k++)
                    halos.Add(new HaloOutput(s.View.Id, visible,
                        PropLights.FlickerFactor(s.Light.Flicker, _time, s.Phase + k * PropLights.FlamePhaseStep) * gain, k));
            }
        var outs = new LightSlotOutput[PropLights.MaxSlots];
        var slotGain = new Dictionary<string, double>();
        for (int i = 0; i < _slots.Length; i++)
        {
            var wanted = i < n && i < _selected.Count ? _selected[i] : "";
            _slots[i] = PropLights.StepLightSlot(_slots[i], wanted, dt);
            if (!_sources.TryGetValue(_slots[i].Id, out var s))
            {
                outs[i] = new LightSlotOutput("", default, 0, "#ffffff", 0, 0);
                continue;
            }
            slotGain[s.View.Id] = Math.Max(slotGain.GetValueOrDefault(s.View.Id), _slots[i].Gain);
            double mix = s.Light.Flicker == "fire" ? PropLights.FireColourMix(_time, s.Phase) : 0;
            outs[i] = new LightSlotOutput(s.View.Id, s.View.Pos, s.View.RangeM, s.Colour ?? s.Light.Color, mix,
                                          Active(s) ? s.Light.Intensity * _slots[i].Gain * Factor(s) : 0,
                                          s.Light.Kind, s.View.Dir, s.Light.ConeDeg);
        }
        _pools.Clear();
        var pools = new List<(PoolOutput Pool, double D)>();
        if (_budget is not null)
            foreach (var s in _sources.Values)
            {
                if (!Active(s) || (s.View.When == "night" && night <= .3)) continue;
                if (s.Light.Kind == "spot" && s.View.Dir.Y >= -1e-6) continue;
                double d = PropLights.Distance(s.View.Pos, focus);
                if (view is { } v) d = Math.Min(d, PropLights.Distance(s.View.Pos, v.Camera));
                if (d > s.View.RangeM + 30) continue;
                double opacity = Factor(s) * (1 - slotGain.GetValueOrDefault(s.View.Id));
                if (opacity > 1e-3) pools.Add((new PoolOutput(s.View.Id, opacity), d));
            }
        // At most MaxPools, the nearest to the viewer (a stable sort: ties keep the registration order).
        _pools.AddRange(pools.OrderBy(p => p.D).Take(PropLights.MaxPools).Select(p => p.Pool));
        return (outs, halos);
    }
}
