using System;
using System.Collections.Generic;
using System.Globalization;
using AnimaNative.Figures;
using AnimaNative.Orders;
using AnimaNative.Overview;

namespace AnimaNative.Effects;

/// <summary>Identifies a skeleton bone on a named figure in the scene.</summary>
public readonly record struct DropletBone(string Figure, string Bone);

/// <summary>
/// One world-space collision capsule in the current frame, carrying a stable <see cref="Id"/> (for the 0.05 s spawn
/// grace window), the <see cref="Bone"/> it is bound to, and its world-space geometry <see cref="Capsule"/>.
/// </summary>
public readonly record struct DropletCollider(string Id, DropletBone Bone, CapsuleNow Capsule);

/// <summary>A ballistic droplet currently in flight.</summary>
public sealed class FlyingDroplet
{
    public V3 Position { get; internal set; }
    public V3 Velocity { get; internal set; }
    public double FlightAgeS { get; internal set; }
    public double RestPlaneY { get; init; }
    internal HashSet<string>? IgnoredCapsules { get; init; }
    internal long SpawnSerial { get; init; }
}

/// <summary>
/// A landed droplet: attached to a posed triangle <see cref="Anchor"/> on a figure's skinned mesh, to a figure
/// <see cref="Bone"/> (capsule fallback when the figure has no skinned surface), or to the horizontal rest plane
/// (both <see cref="Anchor"/> and <see cref="Bone"/> are null, stored directly in world coordinates with normal
/// <c>(0, 1, 0)</c>).
/// </summary>
public sealed class StuckDroplet
{
    public DropletBone? Bone { get; init; }
    public SurfaceAnchor? Anchor { get; internal set; }
    public double Slide1 { get; internal set; }
    public double Slide2 { get; internal set; }
    public V3 LocalPosition { get; internal set; }
    public V3 LocalNormal { get; internal set; }
    public double StickAgeS { get; internal set; }
    public double ImpactFlightS { get; init; }
    public double Alpha { get; internal set; } = 1.0;
    internal long StuckSerial { get; init; }

    /// <summary>Current world-space position given bone and surface lookups (null anchor and bone = rest plane).</summary>
    public V3 WorldPosition(Func<DropletBone, Affine?>? boneWorld = null, IDropletSurfaces? surfaces = null)
    {
        if (Anchor is { } anchor)
        {
            if (surfaces?.Triangle(anchor) is { } tri)
            {
                var (e1, e2, _) = DropletSurfaceMath.TriangleFrame(tri.A, tri.B, tri.C, clockwiseFront: true);
                return DropletSurfaceMath.AnchorPoint(tri.A, tri.B, tri.C, anchor.W0, anchor.W1, anchor.W2)
                       + e1 * Slide1 + e2 * Slide2;
            }
            return LocalPosition;
        }
        if (Bone is not { } b)
            return LocalPosition;
        var m = boneWorld?.Invoke(b) ?? Affine.Identity;
        return m.Apply(LocalPosition);
    }

    /// <summary>Current world-space outward unit normal given bone and surface lookups (null anchor and bone = (0, 1, 0)).</summary>
    public V3 WorldNormal(Func<DropletBone, Affine?>? boneWorld = null, IDropletSurfaces? surfaces = null)
    {
        if (Anchor is { } anchor)
        {
            if (surfaces?.Triangle(anchor) is { } tri)
                return DropletSurfaceMath.OutwardNormal(tri.A, tri.B, tri.C, clockwiseFront: true);
            return LocalNormal;
        }
        if (Bone is not { } b)
            return LocalNormal;
        var m = boneWorld?.Invoke(b) ?? Affine.Identity;
        return DropletSim.TransformNormal(m, LocalNormal);
    }
}

/// <summary>
/// Client-wide live droplet cap (<see cref="DropletSim.MaxLiveDroplets"/> = 1500): shared across all active
/// <see cref="DropletSim"/> instances on a client so total live droplets never exceed the cap. Oldest stuck droplets
/// are evicted first; only when no stuck droplets exist anywhere is the oldest flying droplet evicted.
/// </summary>
public sealed class DropletBudget
{
    public int Cap { get; }
    private readonly List<DropletSim> _sims = new();
    private long _nextSerial;

    public DropletBudget(int cap = DropletSim.MaxLiveDroplets)
    {
        Cap = Math.Max(1, cap);
    }

    internal long NextSerial() => ++_nextSerial;

    public int LiveCount
    {
        get
        {
            int total = 0;
            for (int i = 0; i < _sims.Count; i++)
                total += _sims[i].LiveCount;
            return total;
        }
    }

    internal void Register(DropletSim sim)
    {
        if (!_sims.Contains(sim))
            _sims.Add(sim);
    }

    public void Unregister(DropletSim sim) => _sims.Remove(sim);

    internal void MakeRoomForOne()
    {
        while (LiveCount >= Cap)
        {
            DropletSim? bestSim = null;
            int bestIdx = -1;
            double bestAge = -1.0;
            long bestSerial = long.MaxValue;

            for (int s = 0; s < _sims.Count; s++)
            {
                var stuck = _sims[s].StuckList;
                for (int i = 0; i < stuck.Count; i++)
                {
                    var d = stuck[i];
                    if (d.StickAgeS > bestAge || (d.StickAgeS == bestAge && d.StuckSerial < bestSerial))
                    {
                        bestAge = d.StickAgeS;
                        bestSerial = d.StuckSerial;
                        bestSim = _sims[s];
                        bestIdx = i;
                    }
                }
            }
            if (bestSim is not null)
            {
                bestSim.StuckList.RemoveAt(bestIdx);
                continue;
            }

            bestAge = -1.0;
            bestSerial = long.MaxValue;
            for (int s = 0; s < _sims.Count; s++)
            {
                var flying = _sims[s].FlyingList;
                for (int i = 0; i < flying.Count; i++)
                {
                    var f = flying[i];
                    if (f.FlightAgeS > bestAge || (f.FlightAgeS == bestAge && f.SpawnSerial < bestSerial))
                    {
                        bestAge = f.FlightAgeS;
                        bestSerial = f.SpawnSerial;
                        bestSim = _sims[s];
                        bestIdx = i;
                    }
                }
            }
            if (bestSim is not null)
            {
                bestSim.FlyingList.RemoveAt(bestIdx);
                continue;
            }
            break;
        }
    }
}

/// <summary>
/// Pure, Godot-free simulation for one <c>"droplets"</c> <see cref="FinaleEffect"/>:
/// pulse scheduling on a real-seconds finale clock (halted while frozen), deterministic cone emission seeded from the
/// finale id and pulse index, drag-free ballistic flight under <see cref="Gravity"/>, swept segment hit tests against
/// figure capsules (capsules containing the spawn point are ignored for the <see cref="SpawnIgnoreS"/> grace window and
/// after it until the droplet has left them) and the
/// scene's rest plane, local-frame attachment and downhill sliding (<c>run_m</c> over <c>stick_s</c>), linear alpha
/// fade over the final 25 % of <c>stick_s</c>, and the 1500 per-client live droplet cap.
/// </summary>
public sealed class DropletSim
{
    public const double Gravity = 9.81;
    public const int MaxLiveDroplets = 1500;
    public const double SpawnIgnoreS = 0.05;
    public const double FadeStartFraction = 0.75;
    public const double ReanchorSlideM = 0.003;
    public const double ReanchorMinSlideM = 0.001;
    private const double MaxFlightAgeS = 60.0;

    private readonly record struct SurfaceTarget(string Figure, bool HasBounds, V3 Center, double Radius);

    private readonly DropletBudget _budget;
    private readonly int _effectIndex;
    private readonly HashSet<string> _castFigures = new(StringComparer.Ordinal);
    private readonly List<SurfaceTarget> _stepTargets = new();
    private readonly HashSet<string> _reanchorFigures = new(StringComparer.Ordinal);
    private int _nextPulse;
    private bool _pulsesStopped;

    internal readonly List<FlyingDroplet> FlyingList = new();
    internal readonly List<StuckDroplet> StuckList = new();

    public string FinaleId { get; }
    public string EmitterFigure { get; }
    public FinaleEffect Effect { get; }
    public double ElapsedRealS { get; private set; }
    public int PulsesFired => _nextPulse;
    public int PulsesSuppressed { get; private set; }
    public int ReanchorsTotal { get; private set; }
    public IReadOnlyList<FlyingDroplet> Flying => FlyingList;
    public IReadOnlyList<StuckDroplet> Stuck => StuckList;
    public int LiveCount => FlyingList.Count + StuckList.Count;
    public bool AllPulsesFired => _pulsesStopped || _nextPulse >= Effect.PulsesS.Count;
    public bool IsFinished => AllPulsesFired && LiveCount == 0;

    public DropletSim(string finaleId, FinaleEffect effect, string emitterFigure = "", DropletBudget? budget = null,
                      int effectIndex = 0)
    {
        FinaleId = finaleId ?? "";
        EmitterFigure = emitterFigure ?? "";
        Effect = effect ?? throw new ArgumentNullException(nameof(effect));
        _effectIndex = effectIndex;
        _budget = budget ?? new DropletBudget(MaxLiveDroplets);
        _budget.Register(this);
    }

    /// <summary>Stop scheduling future unfired pulses (e.g. when a finale is cancelled early); live droplets finish.</summary>
    public void StopPulses() => _pulsesStopped = true;

    /// <summary>Clear all live droplets and detach from the client budget.</summary>
    public void Clear()
    {
        FlyingList.Clear();
        StuckList.Clear();
        _stepTargets.Clear();
        _pulsesStopped = true;
        _budget.Unregister(this);
    }

    /// <summary>
    /// Stable 32-bit FNV-1a seed from <paramref name="finaleId"/> and <paramref name="pulseIndex"/> (process-independent,
    /// unlike <see cref="string.GetHashCode()"/>).
    /// </summary>
    public static int SeedFor(string finaleId, int pulseIndex, int effectIndex = 0)
    {
        unchecked
        {
            uint h = 2166136261u;
            if (finaleId is not null)
            {
                for (int i = 0; i < finaleId.Length; i++)
                {
                    h ^= finaleId[i];
                    h *= 16777619u;
                }
            }
            uint p = (uint)pulseIndex;
            for (int b = 0; b < 4; b++)
            {
                h ^= (p >> (b * 8)) & 0xFFu;
                h *= 16777619u;
            }
            if (effectIndex != 0)
            {
                uint e = (uint)effectIndex;
                for (int b = 0; b < 4; b++)
                {
                    h ^= (e >> (b * 8)) & 0xFFu;
                    h *= 16777619u;
                }
            }
            return (int)h;
        }
    }

    /// <summary>
    /// Deterministic unit launch directions in a cone of half-angle <paramref name="spreadDeg"/> around
    /// <paramref name="worldAxis"/>.
    /// </summary>
    public static V3[] SampleConeDirections(string finaleId, int pulseIndex, V3 worldAxis, double spreadDeg, int count,
                                            int effectIndex = 0)
    {
        if (count <= 0)
            return Array.Empty<V3>();
        var dir = worldAxis.Normalized();
        if (dir.LengthSq() < 1e-12)
            dir = new V3(0, 1, 0);
        double halfRad = Math.Max(0.0, spreadDeg) * (Math.PI / 180.0);
        var result = new V3[count];
        if (halfRad <= 1e-12)
        {
            Array.Fill(result, dir);
            return result;
        }
        V3 refUp = Math.Abs(dir.Y) < 0.99 ? new V3(0, 1, 0) : new V3(1, 0, 0);
        V3 t1 = refUp.Cross(dir).Normalized();
        V3 t2 = dir.Cross(t1);
        double cosMax = Math.Cos(halfRad);
        var rng = new Random(SeedFor(finaleId, pulseIndex, effectIndex));
        for (int i = 0; i < count; i++)
        {
            double cosTheta = 1.0 - rng.NextDouble() * (1.0 - cosMax);
            double sinTheta = Math.Sqrt(Math.Max(0.0, 1.0 - cosTheta * cosTheta));
            double phi = rng.NextDouble() * (2.0 * Math.PI);
            result[i] = (dir * cosTheta + t1 * (sinTheta * Math.Cos(phi)) + t2 * (sinTheta * Math.Sin(phi))).Normalized();
        }
        return result;
    }

    /// <summary>
    /// Lowest point (world Y) of all capsules in the scene; <paramref name="fallbackY"/> when there are no capsules.
    /// </summary>
    public static double LowestCapsuleY(IReadOnlyList<DropletCollider>? colliders, double fallbackY = 0.0)
    {
        if (colliders is null || colliders.Count == 0)
            return fallbackY;
        double lowest = double.PositiveInfinity;
        for (int i = 0; i < colliders.Count; i++)
        {
            var c = colliders[i].Capsule;
            double bottom = Math.Min(c.A.Y, c.B.Y) - c.R;
            if (bottom < lowest)
                lowest = bottom;
        }
        return double.IsFinite(lowest) ? lowest : fallbackY;
    }

    /// <summary>
    /// Alpha fade of a stuck droplet: 1 until 75 % of <paramref name="stickS"/>, then linear to 0 at
    /// <paramref name="stickS"/>.
    /// </summary>
    public static double FadeAlpha(double stickAgeS, double stickS)
    {
        if (!(stickS > 0) || stickAgeS >= stickS)
            return 0.0;
        double fadeStart = FadeStartFraction * stickS;
        if (stickAgeS <= fadeStart)
            return 1.0;
        return Math.Clamp((stickS - stickAgeS) / ((1.0 - FadeStartFraction) * stickS), 0.0, 1.0);
    }

    /// <summary>Parse a validated <c>"#rrggbb"</c> string into sRGB channels in [0, 1].</summary>
    public static (double R, double G, double B) ParseHexRgb(string color)
    {
        if (color is null || color.Length != 7 || color[0] != '#')
            return (1.0, 1.0, 1.0);
        if (!byte.TryParse(color.AsSpan(1, 2), NumberStyles.HexNumber, CultureInfo.InvariantCulture, out byte r)
            || !byte.TryParse(color.AsSpan(3, 2), NumberStyles.HexNumber, CultureInfo.InvariantCulture, out byte g)
            || !byte.TryParse(color.AsSpan(5, 2), NumberStyles.HexNumber, CultureInfo.InvariantCulture, out byte b))
            return (1.0, 1.0, 1.0);
        return (r / 255.0, g / 255.0, b / 255.0);
    }

    /// <summary>Covector transform of a local surface normal into world space (<c>(M⁻¹)ᵀ · n</c>, normalised).</summary>
    public static V3 TransformNormal(Affine boneToWorld, V3 localNormal)
    {
        var inv = boneToWorld.Inverted();
        var w = new V3(
            inv.Xx * localNormal.X + inv.Xy * localNormal.Y + inv.Xz * localNormal.Z,
            inv.Yx * localNormal.X + inv.Yy * localNormal.Y + inv.Yz * localNormal.Z,
            inv.Zx * localNormal.X + inv.Zy * localNormal.Y + inv.Zz * localNormal.Z);
        if (w.LengthSq() > 1e-18)
            return w.Normalized();
        var fallback = boneToWorld.ApplyLinear(localNormal);
        return fallback.LengthSq() > 1e-18 ? fallback.Normalized() : new V3(0, 1, 0);
    }

    /// <summary>Covector transform of a world surface normal into bone-local space (<c>Mᵀ · n</c>, normalised).</summary>
    public static V3 WorldToLocalNormal(Affine boneToWorld, V3 worldNormal)
    {
        var local = new V3(
            boneToWorld.Xx * worldNormal.X + boneToWorld.Xy * worldNormal.Y + boneToWorld.Xz * worldNormal.Z,
            boneToWorld.Yx * worldNormal.X + boneToWorld.Yy * worldNormal.Y + boneToWorld.Yz * worldNormal.Z,
            boneToWorld.Zx * worldNormal.X + boneToWorld.Zy * worldNormal.Y + boneToWorld.Zz * worldNormal.Z);
        return local.LengthSq() > 1e-18 ? local.Normalized() : new V3(0, 1, 0);
    }

    /// <summary>
    /// Advance the simulation by <paramref name="dt"/> real seconds. When <paramref name="frozen"/> is true, the
    /// finale clock, scheduled pulses and live droplets all pause.
    /// </summary>
    public void Step(double dt, bool frozen, Affine emitterBoneWorld, IReadOnlyList<DropletCollider>? colliders,
                     Func<DropletBone, Affine?>? boneWorld = null, double? fallbackRestY = null,
                     IDropletSurfaces? surfaces = null, IReadOnlyList<string>? surfaceFigures = null)
    {
        if (frozen || !double.IsFinite(dt) || dt < 0)
            return;

        _stepTargets.Clear();
        if (surfaces is not null)
        {
            _castFigures.Clear();
            if (surfaceFigures is not null)
            {
                for (int i = 0; i < surfaceFigures.Count; i++)
                    AddSurfaceTarget(surfaces, surfaceFigures[i]);
            }
            else if (colliders is not null)
            {
                for (int i = 0; i < colliders.Count; i++)
                    AddSurfaceTarget(surfaces, colliders[i].Bone.Figure);
            }
        }

        if (dt > 0)
        {
            // 1. Age, slide and fade already-stuck droplets.
            for (int i = StuckList.Count - 1; i >= 0; i--)
            {
                if (!AdvanceStuck(StuckList[i], dt, boneWorld, surfaces))
                    StuckList.RemoveAt(i);
            }

            // 2. Step already-flying droplets; any that land convert to stuck and age for the step remainder.
            for (int i = FlyingList.Count - 1; i >= 0; i--)
            {
                var f = FlyingList[i];
                if (AdvanceFlying(f, dt, colliders, boneWorld, surfaces, out var landed, out double remAfterHit))
                {
                    FlyingList.RemoveAt(i);
                    if (landed is not null && AdvanceStuck(landed, remAfterHit, boneWorld, surfaces))
                        StuckList.Add(landed);
                }
            }
        }

        // 3. Fire any scheduled pulses due up to t1 = ElapsedRealS + dt.
        double t1 = ElapsedRealS + dt;
        while (!_pulsesStopped && _nextPulse < Effect.PulsesS.Count && Effect.PulsesS[_nextPulse] <= t1 + 1e-12)
        {
            int pulseIdx = _nextPulse++;
            double pulseTime = Effect.PulsesS[pulseIdx];
            double rem = Math.Max(0.0, t1 - pulseTime);
            SpawnPulse(pulseIdx, rem, emitterBoneWorld, colliders, boneWorld, fallbackRestY ?? 0.0, surfaces);
        }

        ElapsedRealS = t1;

        if (surfaces is not null && StuckList.Count > 0)
            ReanchorStuck(surfaces);
    }

    private void AddSurfaceTarget(IDropletSurfaces surfaces, string fig)
    {
        if (string.IsNullOrEmpty(fig) || !_castFigures.Add(fig) || !surfaces.Has(fig))
            return;
        if (surfaces.Bounds(fig) is { } b)
            _stepTargets.Add(new SurfaceTarget(fig, true, b.Center, b.Radius));
        else
            _stepTargets.Add(new SurfaceTarget(fig, false, V3.Zero, 0.0));
    }

    private void ReanchorStuck(IDropletSurfaces surfaces)
    {
        _reanchorFigures.Clear();
        for (int i = 0; i < StuckList.Count; i++)
        {
            var s = StuckList[i];
            if (s.Anchor is not { } anc)
                continue;
            double slide = Math.Sqrt(s.Slide1 * s.Slide1 + s.Slide2 * s.Slide2);
            if (slide >= ReanchorSlideM)
                _reanchorFigures.Add(anc.Figure);
        }
        if (_reanchorFigures.Count == 0)
            return;

        for (int i = 0; i < StuckList.Count; i++)
        {
            var s = StuckList[i];
            if (s.Anchor is not { } anc || !_reanchorFigures.Contains(anc.Figure))
                continue;
            double slide = Math.Sqrt(s.Slide1 * s.Slide1 + s.Slide2 * s.Slide2);
            if (slide < ReanchorMinSlideM)
                continue;
            if (surfaces.Triangle(anc) is not { } tri)
                continue;
            var (e1, e2, n) = DropletSurfaceMath.TriangleFrame(tri.A, tri.B, tri.C, clockwiseFront: true);
            if (n.LengthSq() < 1e-12)
                continue;
            V3 p = DropletSurfaceMath.AnchorPoint(tri.A, tri.B, tri.C, anc.W0, anc.W1, anc.W2)
                   + e1 * s.Slide1 + e2 * s.Slide2;
            if (surfaces.Cast(anc.Figure, p + n * 0.01, p - n * 0.02) is { } hit)
            {
                s.Anchor = hit.Anchor;
                s.Slide1 = 0.0;
                s.Slide2 = 0.0;
                s.LocalPosition = hit.Point;
                s.LocalNormal = hit.Normal;
                ReanchorsTotal++;
            }
        }
    }

    private void SpawnPulse(int pulseIndex, double remainderS, Affine emitterBoneWorld,
                            IReadOnlyList<DropletCollider>? colliders, Func<DropletBone, Affine?>? boneWorld,
                            double fallbackRestY, IDropletSurfaces? surfaces)
    {
        V3 spawnPos = emitterBoneWorld.Position();
        V3 worldAxis = emitterBoneWorld.ApplyLinear(Effect.Axis);
        if (worldAxis.LengthSq() < 1e-18)
            worldAxis = Effect.Axis;
        worldAxis = worldAxis.Normalized();

        double pulseSpeed = Math.Max(0.0, Effect.SpeedMS) * Math.Pow(Effect.Decay, pulseIndex);
        double restY = LowestCapsuleY(colliders, fallbackRestY);
        double dropletR = Math.Max(0.0, Effect.SizeM);
        bool emitterHasSurface = surfaces is not null && EmitterFigure.Length > 0 && surfaces.Has(EmitterFigure);

        HashSet<string>? spawnCapsules = null;
        if (colliders is not null)
        {
            for (int i = 0; i < colliders.Count; i++)
            {
                var c = colliders[i];
                double distSq = PointSegmentDistSq(spawnPos, c.Capsule.A, c.Capsule.B);
                if (!string.Equals(c.Bone.Figure, EmitterFigure, StringComparison.Ordinal))
                {
                    double capR = c.Capsule.R;
                    if (capR > 0 && distSq <= capR * capR)
                    {
                        PulsesSuppressed++;
                        return;
                    }
                    continue;
                }
                if (emitterHasSurface)
                    continue;
                double r = c.Capsule.R + dropletR;
                if (r > 0 && distSq <= r * r)
                {
                    spawnCapsules ??= new HashSet<string>(StringComparer.Ordinal);
                    spawnCapsules.Add(c.Id);
                }
            }
        }

        var dirs = SampleConeDirections(FinaleId, pulseIndex, worldAxis, Effect.SpreadDeg, Effect.Count, _effectIndex);
        for (int i = 0; i < dirs.Length; i++)
        {
            _budget.MakeRoomForOne();
            var f = new FlyingDroplet
            {
                Position = spawnPos,
                Velocity = dirs[i] * pulseSpeed,
                FlightAgeS = 0.0,
                RestPlaneY = restY,
                // Per droplet: each one leaves its spawn capsules at its own moment.
                IgnoredCapsules = spawnCapsules is null ? null : new HashSet<string>(spawnCapsules, StringComparer.Ordinal),
                SpawnSerial = _budget.NextSerial(),
            };
            if (remainderS > 0 && AdvanceFlying(f, remainderS, colliders, boneWorld, surfaces, out var landed, out double remAfterHit))
            {
                if (landed is not null && AdvanceStuck(landed, remAfterHit, boneWorld, surfaces))
                    StuckList.Add(landed);
            }
            else
            {
                FlyingList.Add(f);
            }
        }
    }

    /// <summary>
    /// Advance one flying droplet by <paramref name="dt"/>. Returns true when the droplet should be removed from
    /// <see cref="FlyingList"/> (either because it landed as <paramref name="landed"/> or exceeded max flight lifetime).
    /// </summary>
    private bool AdvanceFlying(FlyingDroplet f, double dt, IReadOnlyList<DropletCollider>? colliders,
                               Func<DropletBone, Affine?>? boneWorld, IDropletSurfaces? surfaces,
                               out StuckDroplet? landed, out double remAfterHit)
    {
        landed = null;
        remAfterHit = 0.0;
        if (!(dt > 0))
            return false;

        // Split at SpawnIgnoreS when this step crosses out of the spawn-capsule grace window.
        if (f.IgnoredCapsules is { Count: > 0 } && f.FlightAgeS < SpawnIgnoreS && f.FlightAgeS + dt > SpawnIgnoreS)
        {
            double dt1 = SpawnIgnoreS - f.FlightAgeS;
            double dt2 = dt - dt1;
            if (AdvanceFlyingSubstep(f, dt1, colliders, boneWorld, surfaces, ignoreSpawn: true, out landed, out double rem1))
            {
                remAfterHit = rem1 + dt2;
                return true;
            }
            ReleaseLeftSpawnCapsules(f, colliders);
            return AdvanceFlyingSubstep(f, dt2, colliders, boneWorld, surfaces, ignoreSpawn: f.IgnoredCapsules.Count > 0,
                                        out landed, out remAfterHit);
        }

        // Past the grace window a spawn capsule stays ignored until the droplet has LEFT it once: a droplet
        // emitted along a limb is still inside that limb's capsule after 50 ms and would otherwise "hit" it from
        // inside and jump onto its skin.
        if (f.IgnoredCapsules is { Count: > 0 } && f.FlightAgeS >= SpawnIgnoreS)
            ReleaseLeftSpawnCapsules(f, colliders);
        bool ignore = f.IgnoredCapsules is { Count: > 0 };
        return AdvanceFlyingSubstep(f, dt, colliders, boneWorld, surfaces, ignore, out landed, out remAfterHit);
    }

    /// <summary>
    /// Drop from &lt;see cref="FlyingDroplet.IgnoredCapsules"/&gt; every spawn capsule the droplet no longer lies in
    /// (capsule radius + droplet radius, the spawn test's own measure); a capsule not among the colliders any more
    /// is dropped too.
    /// </summary>
    private void ReleaseLeftSpawnCapsules(FlyingDroplet f, IReadOnlyList<DropletCollider>? colliders)
    {
        if (f.IgnoredCapsules is not { Count: > 0 } ignored) return;
        double dropletR = Math.Max(0.0, Effect.SizeM);
        var inside = new HashSet<string>(StringComparer.Ordinal);
        if (colliders is not null)
            for (int i = 0; i < colliders.Count; i++)
            {
                var c = colliders[i];
                if (!ignored.Contains(c.Id)) continue;
                double r = c.Capsule.R + dropletR;
                if (r > 0 && PointSegmentDistSq(f.Position, c.Capsule.A, c.Capsule.B) <= r * r) inside.Add(c.Id);
            }
        ignored.IntersectWith(inside);
    }

    private bool AdvanceFlyingSubstep(FlyingDroplet f, double dt, IReadOnlyList<DropletCollider>? colliders,
                                      Func<DropletBone, Affine?>? boneWorld, IDropletSurfaces? surfaces, bool ignoreSpawn,
                                      out StuckDroplet? landed, out double remAfterHit)
    {
        landed = null;
        remAfterHit = 0.0;
        V3 p0 = f.Position;
        V3 v0 = f.Velocity;
        V3 g = new(0, -Gravity, 0);
        V3 p1 = p0 + v0 * dt + g * (0.5 * dt * dt);
        V3 v1 = v0 + g * dt;

        double bestU = double.PositiveInfinity;
        SurfaceAnchor? hitAnchor = null;
        DropletBone? hitBone = null;
        V3 hitWorldPos = default;
        V3 hitWorldNormal = new(0, 1, 0);

        if (surfaces is not null)
        {
            for (int i = 0; i < _stepTargets.Count; i++)
            {
                var target = _stepTargets[i];
                if (target.HasBounds
                    && (target.Radius < 0.0
                        || DropletSurfaceMath.PointSegmentDistanceSq(target.Center, p0, p1) > target.Radius * target.Radius))
                {
                    continue;
                }
                if (surfaces.Cast(target.Figure, p0, p1) is { } surfHit && surfHit.U < bestU)
                {
                    bestU = surfHit.U;
                    hitAnchor = surfHit.Anchor;
                    hitBone = null;
                    hitWorldPos = surfHit.Point;
                    hitWorldNormal = surfHit.Normal;
                }
            }
        }

        double dropletR = Math.Max(0.0, Effect.SizeM);
        if (colliders is not null)
        {
            for (int i = 0; i < colliders.Count; i++)
            {
                var col = colliders[i];
                if (surfaces is not null && surfaces.Has(col.Bone.Figure))
                    continue;
                if (ignoreSpawn && f.IgnoredCapsules!.Contains(col.Id))
                    continue;
                if (SweptSegmentCapsuleHit(p0, p1, col.Capsule, dropletR) is { } hit && hit.U < bestU)
                {
                    bestU = hit.U;
                    hitAnchor = null;
                    hitBone = col.Bone;
                    hitWorldPos = hit.SurfacePos;
                    hitWorldNormal = hit.Normal;
                }
            }
        }

        // Rest plane y = f.RestPlaneY (analytic parabolic root when y crosses below RestPlaneY).
        if (p0.Y <= f.RestPlaneY)
        {
            if (0.0 < bestU)
            {
                bestU = 0.0;
                hitAnchor = null;
                hitBone = null;
                hitWorldPos = new V3(p0.X, f.RestPlaneY, p0.Z);
                hitWorldNormal = new V3(0, 1, 0);
            }
        }
        else if (p1.Y <= f.RestPlaneY)
        {
            double disc = v0.Y * v0.Y + 2.0 * Gravity * (p0.Y - f.RestPlaneY);
            double tau = disc >= 0 ? (v0.Y + Math.Sqrt(disc)) / Gravity : dt;
            double uPlane = dt > 0 ? Math.Clamp(tau / dt, 0.0, 1.0) : 0.0;
            if (uPlane < bestU)
            {
                bestU = uPlane;
                hitAnchor = null;
                hitBone = null;
                double tHit = uPlane * dt;
                hitWorldPos = new V3(p0.X + v0.X * tHit, f.RestPlaneY, p0.Z + v0.Z * tHit);
                hitWorldNormal = new V3(0, 1, 0);
            }
        }

        if (!double.IsPositiveInfinity(bestU))
        {
            double impactFlight = f.FlightAgeS + bestU * dt;
            remAfterHit = Math.Max(0.0, (1.0 - bestU) * dt);
            if (hitAnchor is { } anchor)
            {
                landed = new StuckDroplet
                {
                    Bone = null,
                    Anchor = anchor,
                    Slide1 = 0.0,
                    Slide2 = 0.0,
                    LocalPosition = hitWorldPos,
                    LocalNormal = hitWorldNormal,
                    StickAgeS = 0.0,
                    ImpactFlightS = impactFlight,
                    Alpha = 1.0,
                    StuckSerial = _budget.NextSerial(),
                };
            }
            else if (hitBone is { } b)
            {
                Affine m = boneWorld?.Invoke(b) ?? Affine.Identity;
                Affine inv = m.Inverted();
                landed = new StuckDroplet
                {
                    Bone = b,
                    LocalPosition = inv.Apply(hitWorldPos),
                    LocalNormal = WorldToLocalNormal(m, hitWorldNormal),
                    StickAgeS = 0.0,
                    ImpactFlightS = impactFlight,
                    Alpha = 1.0,
                    StuckSerial = _budget.NextSerial(),
                };
            }
            else
            {
                landed = new StuckDroplet
                {
                    Bone = null,
                    LocalPosition = hitWorldPos,
                    LocalNormal = new V3(0, 1, 0),
                    StickAgeS = 0.0,
                    ImpactFlightS = impactFlight,
                    Alpha = 1.0,
                    StuckSerial = _budget.NextSerial(),
                };
            }
            return true;
        }

        f.Position = p1;
        f.Velocity = v1;
        f.FlightAgeS += dt;
        return f.FlightAgeS > MaxFlightAgeS;
    }

    /// <summary>
    /// Age, slide downhill and update fade alpha of one stuck droplet over <paramref name="dt"/>. Returns false when
    /// the droplet has finished its <c>stick_s</c> lifetime (or its surface triangle / bone vanished) and must be removed.
    /// </summary>
    private bool AdvanceStuck(StuckDroplet s, double dt, Func<DropletBone, Affine?>? boneWorld, IDropletSurfaces? surfaces)
    {
        (V3 A, V3 B, V3 C)? anchorTri = null;
        if (s.Anchor is { } anchor)
        {
            if (surfaces is null || surfaces.Triangle(anchor) is not { } foundTri)
                return false;
            anchorTri = foundTri;
        }

        Affine m = Affine.Identity;
        if (s.Bone is { } b && boneWorld is not null)
        {
            if (boneWorld(b) is not { } found)
                return false;
            m = found;
        }

        double nextAge = s.StickAgeS + Math.Max(0.0, dt);
        if (nextAge >= Effect.StickS)
        {
            s.StickAgeS = nextAge;
            s.Alpha = 0.0;
            return false;
        }

        // Slide along the downhill tangent (gravity projected onto the plane of the surface normal) by run_m / stick_s.
        double slideStep = dt > 0 && Effect.StickS > 0 && Effect.RunM > 0
            ? (Effect.RunM / Effect.StickS) * Math.Min(dt, Effect.StickS - s.StickAgeS)
            : 0.0;
        if (anchorTri is { } tri && s.Anchor is { } anc)
        {
            var (e1, e2, worldNormal) = DropletSurfaceMath.TriangleFrame(tri.A, tri.B, tri.C, clockwiseFront: true);
            if (slideStep > 0)
            {
                V3 gDir = new(0, -1, 0);
                V3 tangent = gDir - worldNormal * gDir.Dot(worldNormal);
                double tLen = tangent.Length();
                if (tLen >= 1e-6)
                {
                    V3 deltaWorld = tangent * (slideStep / tLen);
                    s.Slide1 += deltaWorld.Dot(e1);
                    s.Slide2 += deltaWorld.Dot(e2);
                }
            }
            s.LocalPosition = DropletSurfaceMath.AnchorPoint(tri.A, tri.B, tri.C, anc.W0, anc.W1, anc.W2)
                              + e1 * s.Slide1 + e2 * s.Slide2;
        }
        else if (slideStep > 0)
        {
            V3 worldNormal = s.Bone is not null ? TransformNormal(m, s.LocalNormal) : s.LocalNormal;
            V3 gDir = new(0, -1, 0);
            V3 tangent = gDir - worldNormal * gDir.Dot(worldNormal);
            double tLen = tangent.Length();
            if (tLen > 1e-6)
            {
                V3 deltaWorld = tangent * (slideStep / tLen);
                s.LocalPosition += s.Bone is not null ? m.Inverted().ApplyLinear(deltaWorld) : deltaWorld;
            }
        }

        s.StickAgeS = nextAge;
        s.Alpha = FadeAlpha(nextAge, Effect.StickS);
        return true;
    }

    /// <summary>
    /// Analytical swept segment <c>P(u) = p0 + u·(p1 − p0)</c> (<c>u ∈ [0, 1]</c>) against <paramref name="cap"/>
    /// expanded by <paramref name="dropletRadius"/>. Returns the first contact fraction <c>U</c>, the contact point on
    /// the capsule's skin (<c>cap.R</c>) and the outward unit normal.
    /// </summary>
    public static (double U, V3 SurfacePos, V3 Normal)? SweptSegmentCapsuleHit(V3 p0, V3 p1, CapsuleNow cap, double dropletRadius)
    {
        double r = cap.R + Math.Max(0.0, dropletRadius);
        if (!(r > 0))
            return null;

        V3 c0 = ClosestPointOnSegment(p0, cap.A, cap.B);
        V3 diff0 = p0 - c0;
        double distSq0 = diff0.LengthSq();
        V3 d = p1 - p0;
        if (distSq0 <= r * r)
        {
            V3 n0 = distSq0 > 1e-18
                ? diff0 * (1.0 / Math.Sqrt(distSq0))
                : (d.LengthSq() > 1e-18 ? (d * -1.0).Normalized() : new V3(0, 1, 0));
            return (0.0, c0 + n0 * cap.R, n0);
        }

        double dLenSq = d.LengthSq();
        if (dLenSq <= 1e-18)
            return null;

        double bestU = double.PositiveInfinity;
        V3 ab = cap.B - cap.A;
        double axisLenSq = ab.LengthSq();

        if (axisLenSq > 1e-18)
        {
            double axisLen = Math.Sqrt(axisLenSq);
            V3 axis = ab * (1.0 / axisLen);
            V3 m = p0 - cap.A;
            double md = m.Dot(axis);
            double dd = d.Dot(axis);
            V3 mPerp = m - axis * md;
            V3 dPerp = d - axis * dd;
            double a = dPerp.LengthSq();
            double b = mPerp.Dot(dPerp);
            double c = mPerp.LengthSq() - r * r;
            if (a > 1e-18 && c > 0)
            {
                double disc = b * b - a * c;
                if (disc >= 0)
                {
                    double u = (-b - Math.Sqrt(disc)) / a;
                    if (u >= 0.0 && u <= 1.0)
                    {
                        double s = md + u * dd;
                        if (s >= 0.0 && s <= axisLen)
                            bestU = Math.Min(bestU, u);
                    }
                }
            }
        }

        void CheckSphere(V3 center)
        {
            V3 mc = p0 - center;
            double cc = mc.LengthSq() - r * r;
            double bc = mc.Dot(d);
            double disc = bc * bc - dLenSq * cc;
            if (disc < 0)
                return;
            double u = (-bc - Math.Sqrt(disc)) / dLenSq;
            if (u >= 0.0 && u <= 1.0)
                bestU = Math.Min(bestU, u);
        }

        CheckSphere(cap.A);
        if (axisLenSq > 1e-18)
            CheckSphere(cap.B);

        if (double.IsPositiveInfinity(bestU))
            return null;

        V3 pHit = p0 + d * bestU;
        V3 cHit = ClosestPointOnSegment(pHit, cap.A, cap.B);
        V3 diff = pHit - cHit;
        double diffLen = diff.Length();
        V3 normal = diffLen > 1e-12 ? diff * (1.0 / diffLen) : (d * -1.0).Normalized();
        return (bestU, cHit + normal * cap.R, normal);
    }

    private static V3 ClosestPointOnSegment(V3 p, V3 a, V3 b)
    {
        V3 ab = b - a;
        double lenSq = ab.LengthSq();
        if (lenSq <= 1e-18)
            return a;
        double t = Math.Clamp((p - a).Dot(ab) / lenSq, 0.0, 1.0);
        return a + ab * t;
    }

    private static double PointSegmentDistSq(V3 p, V3 a, V3 b) => (p - ClosestPointOnSegment(p, a, b)).LengthSq();
}
