using System;
using System.Collections.Generic;
using System.Linq;
using AnimaNative.Effects;
using AnimaNative.Figures;
using AnimaNative.Orders;
using AnimaNative.Overview;
using Xunit;

namespace AnimaNative.Tests;

public sealed class DropletSimTests
{
    private static FinaleEffect MakeEffect(
        IReadOnlyList<double>? pulsesS = null,
        int count = 4,
        V3? axis = null,
        double speedMS = 2.0,
        double decay = 0.8,
        double spreadDeg = 0.0,
        double sizeM = 0.006,
        double stickS = 20.0,
        double runM = 0.03)
        => new(
            "droplets",
            "mixamorig:RightHand",
            axis ?? new V3(0, 1, 0),
            pulsesS ?? new[] { 0.0 },
            count,
            speedMS,
            decay,
            spreadDeg,
            sizeM,
            "#f2efe6",
            0.8,
            stickS,
            runM);

    [Fact]
    public void PulsesRespectRunningAndFrozenClockAndDecaySpeed()
    {
        // Hand derivation:
        //   pulses_s = [0.4, 0.9, 1.5], count = 3, speed_m_s = 2.0, decay = 0.5, spread_deg = 0, axis = (1, 0, 0).
        //   - t = 0.30 s (running): 0.30 < 0.40 -> 0 pulses fired, 0 droplets.
        //   - 2.00 s while frozen: clock stays at 0.30 s -> still 0 pulses fired.
        //   - +0.10 s running -> t = 0.40 s: pulse 0 fires 3 droplets at speed 2.0 * 0.5^0 = 2.0 m/s.
        //   - 0.50 s while frozen: clock stays at 0.40 s, droplets hold exact position (0, 2, 0).
        //   - +0.50 s running -> t = 0.90 s: pulse 1 fires 3 droplets at speed 2.0 * 0.5^1 = 1.0 m/s.
        //   - +0.60 s running -> t = 1.50 s: pulse 2 fires 3 droplets at speed 2.0 * 0.5^2 = 0.5 m/s.
        var fx = MakeEffect(pulsesS: new[] { 0.4, 0.9, 1.5 }, count: 3, axis: new V3(1, 0, 0),
                            speedMS: 2.0, decay: 0.5, spreadDeg: 0.0);
        var sim = new DropletSim("fin-clock", fx);
        var emitter = Affine.Translation(0, 2, 0);
        var colliders = Array.Empty<DropletCollider>();

        sim.Step(0.30, frozen: false, emitter, colliders, fallbackRestY: -10);
        Assert.Equal(0.30, sim.ElapsedRealS, 9);
        Assert.Equal(0, sim.PulsesFired);
        Assert.Empty(sim.Flying);

        sim.Step(2.00, frozen: true, emitter, colliders, fallbackRestY: -10);
        Assert.Equal(0.30, sim.ElapsedRealS, 9);
        Assert.Equal(0, sim.PulsesFired);
        Assert.Empty(sim.Flying);

        sim.Step(0.10, frozen: false, emitter, colliders, fallbackRestY: -10);
        Assert.Equal(0.40, sim.ElapsedRealS, 9);
        Assert.Equal(1, sim.PulsesFired);
        Assert.Equal(3, sim.Flying.Count);
        Assert.Equal(2.0, sim.Flying[0].Velocity.X, 9);
        Assert.Equal(new V3(0, 2, 0), sim.Flying[0].Position);

        sim.Step(0.50, frozen: true, emitter, colliders, fallbackRestY: -10);
        Assert.Equal(0.40, sim.ElapsedRealS, 9);
        Assert.Equal(1, sim.PulsesFired);
        Assert.Equal(new V3(0, 2, 0), sim.Flying[0].Position);

        sim.Step(0.50, frozen: false, emitter, colliders, fallbackRestY: -10);
        Assert.Equal(0.90, sim.ElapsedRealS, 9);
        Assert.Equal(2, sim.PulsesFired);
        Assert.Equal(6, sim.Flying.Count);
        Assert.Equal(1.0, sim.Flying[3].Velocity.X, 9);

        sim.Step(0.60, frozen: false, emitter, colliders, fallbackRestY: -10);
        Assert.Equal(1.50, sim.ElapsedRealS, 9);
        Assert.Equal(3, sim.PulsesFired);
        Assert.Equal(9, sim.Flying.Count);
        Assert.Equal(0.5, sim.Flying[6].Velocity.X, 9);
    }

    [Fact]
    public void DropletFromOneMetreLandsOnRestPlaneAtSqrtTwoOverG()
    {
        // Hand derivation:
        //   Initial height y0 = 1.0 m, initial velocity v0 = (0, 0, 0) along axis (0, -1, 0), rest plane y = 0.
        //   y(t) = 1.0 - 0.5 * 9.81 * t^2 = 0  =>  t = sqrt(2 / 9.81) = 0.4515236409857309 s (≈ 0.4515 s).
        double expectedT = Math.Sqrt(2.0 / 9.81);
        var fx = MakeEffect(pulsesS: new[] { 0.0 }, count: 1, axis: new V3(0, -1, 0), speedMS: 0.0, spreadDeg: 0.0);
        var sim = new DropletSim("fin-fall", fx);
        var emitter = Affine.Translation(0, 1.0, 0);
        var colliders = Array.Empty<DropletCollider>();

        // Trigger the t = 0 pulse at frame zero, then step in 1/120 s increments past landing.
        sim.Step(0.0, frozen: false, emitter, colliders, fallbackRestY: 0.0);
        Assert.Single(sim.Flying);
        Assert.Empty(sim.Stuck);

        const double dt = 1.0 / 120.0;
        while (sim.Flying.Count > 0 && sim.ElapsedRealS < 1.0)
        {
            if (sim.ElapsedRealS + dt < expectedT - 1e-9)
                Assert.Empty(sim.Stuck);
            sim.Step(dt, frozen: false, emitter, colliders, fallbackRestY: 0.0);
        }

        Assert.Empty(sim.Flying);
        var landed = Assert.Single(sim.Stuck);
        Assert.Null(landed.Bone);
        Assert.Equal(expectedT, landed.ImpactFlightS, 6);
        Assert.Equal(0.4515, landed.ImpactFlightS, 4);
        Assert.Equal(new V3(0, 0, 0), landed.WorldPosition());
        Assert.Equal(new V3(0, 1, 0), landed.WorldNormal());
    }

    [Fact]
    public void HorizontalDropletHitsVerticalCapsuleAtExpectedTimeAndRidesBone()
    {
        // Hand derivation:
        //   Emitter at (0, 1.0, 0), horizontal launch axis (1, 0, 0) at v_x = 2.0 m/s, spread = 0, r_d = 0.006 m.
        //   Vertical capsule at x = 0.5 m: A = (0.5, 0, 0), B = (0.5, 2, 0), r_c = 0.094 m.
        //   Combined radius r_c + r_d = 0.094 + 0.006 = 0.100 m.
        //   Horizontal contact when x(t) = 2 * t = 0.5 - (r_c + r_d) = 0.400 m
        //     => t = (0.5 - 0.094 - 0.006) / 2 = 0.200 s.
        //   At t = 0.200 s: y(0.2) = 1.0 - 0.5 * 9.81 * 0.04 = 0.8038 m (inside [0, 2] of the vertical axis),
        //   capsule skin contact point = (0.5 - 0.094, 0.8038, 0) = (0.406, 0.8038, 0), outward normal = (-1, 0, 0).
        const double rC = 0.094;
        const double rD = 0.006;
        double expectedT = (0.5 - rC - rD) / 2.0;

        var fx = MakeEffect(pulsesS: new[] { 0.0 }, count: 1, axis: new V3(1, 0, 0),
                            speedMS: 2.0, spreadDeg: 0.0, sizeM: rD, runM: 0.0);
        var sim = new DropletSim("fin-cap", fx);
        var emitter = Affine.Translation(0, 1.0, 0);
        var targetBone = new DropletBone("Partner", "Spine");
        var colliders = new[]
        {
            new DropletCollider("Partner:torso", targetBone, new CapsuleNow(new V3(0.5, 0, 0), new V3(0.5, 2, 0), rC)),
        };

        Affine bonePose = Affine.Translation(0.5, 0, 0);
        Affine? Lookup(DropletBone b) => b == targetBone ? bonePose : null;

        sim.Step(0.0, frozen: false, emitter, colliders, Lookup);
        for (int i = 0; i < 30 && sim.Flying.Count > 0; i++)
            sim.Step(0.01, frozen: false, emitter, colliders, Lookup);

        Assert.Empty(sim.Flying);
        var stuck = Assert.Single(sim.Stuck);
        Assert.Equal(targetBone, stuck.Bone);
        Assert.Equal(expectedT, stuck.ImpactFlightS, 6);

        var hitWorld = stuck.WorldPosition(Lookup);
        Assert.Equal(0.5 - rC, hitWorld.X, 6);
        Assert.Equal(1.0 - 0.5 * 9.81 * expectedT * expectedT, hitWorld.Y, 6);
        Assert.Equal(0.0, hitWorld.Z, 6);
        Assert.Equal(new V3(-1, 0, 0), stuck.WorldNormal(Lookup));

        // Move the bone by (+1.2, +0.3, -0.4): the stuck droplet moves rigidly with that bone.
        bonePose = Affine.Translation(0.5 + 1.2, 0.3, -0.4);
        var movedWorld = stuck.WorldPosition(Lookup);
        Assert.Equal(hitWorld.X + 1.2, movedWorld.X, 6);
        Assert.Equal(hitWorld.Y + 0.3, movedWorld.Y, 6);
        Assert.Equal(hitWorld.Z - 0.4, movedWorld.Z, 6);
    }

    [Fact]
    public void StuckDropletOnFortyFiveDegreeNormalSlidesRunMOverStickSDownhill()
    {
        // Hand derivation:
        //   45° capsule axis from A = (-1, 1, 0) to B = (1, -1, 0), radius r_c = 0.10 m.
        //   Droplet dropped straight down from (0, 0.5, 0) (speed 0, r_d = 0.005 m):
        //   For any point (0, y, 0) above the line x + y = 0, the closest axis point is (-y/2, y/2, 0),
        //   so the outward normal is (1/sqrt(2), 1/sqrt(2), 0) — exactly 45° from vertical.
        //   Gravity g = (0, -1, 0) projected onto the plane of N = (s, s, 0) (s = sqrt(2)/2):
        //     g_proj = (0, -1, 0) - (s, s, 0)*(-s) = (0.5, -0.5, 0)
        //     unit downhill tangent T = (s, -s, 0) = (sqrt(2)/2, -sqrt(2)/2, 0).
        //   With run_m = 0.12 m, stick_s = 20 s:
        //     After t = 5 s stuck, slide distance = 0.12 * (5 / 20) = 0.03 m along T:
        //       dx = +0.03 * sqrt(2)/2, dy = -0.03 * sqrt(2)/2.
        //     After t = 15 s stuck, slide distance = 0.12 * (15 / 20) = 0.09 m along T.
        double s45 = Math.Sqrt(0.5);
        const double runM = 0.12;
        const double stickS = 20.0;

        var fx = MakeEffect(pulsesS: new[] { 0.0 }, count: 1, axis: new V3(0, -1, 0),
                            speedMS: 0.0, spreadDeg: 0.0, sizeM: 0.005, stickS: stickS, runM: runM);
        var sim = new DropletSim("fin-slide", fx);
        var bone = new DropletBone("Ona", "Chest");
        var colliders = new[]
        {
            new DropletCollider("Ona:slope", bone, new CapsuleNow(new V3(-1, 1, 0), new V3(1, -1, 0), 0.10)),
        };

        // Step in small increments until the moment it lands, then record the landing point.
        sim.Step(0.0, frozen: false, Affine.Translation(0, 0.5, 0), colliders);
        while (sim.Flying.Count > 0)
            sim.Step(0.0005, frozen: false, Affine.Translation(0, 0.5, 0), colliders);

        var stuck = Assert.Single(sim.Stuck);
        var nrm = stuck.WorldNormal();
        Assert.Equal(s45, nrm.X, 6);
        Assert.Equal(s45, nrm.Y, 6);
        Assert.Equal(0.0, nrm.Z, 6);

        double age0 = stuck.StickAgeS;
        V3 pos0 = stuck.WorldPosition();

        // Advance by 5.0 s while stuck: total displacement from pos0 must be run_m * (5 / 20) = 0.03 m downhill.
        sim.Step(5.0, frozen: false, Affine.Translation(0, 0.5, 0), colliders);
        V3 pos5 = stuck.WorldPosition();
        V3 delta5 = pos5 - pos0;
        double expected5 = runM * (5.0 / stickS);
        Assert.Equal(expected5, delta5.Length(), 9);
        Assert.Equal(expected5 * s45, delta5.X, 9);
        Assert.Equal(-expected5 * s45, delta5.Y, 9);
        Assert.Equal(age0 + 5.0, stuck.StickAgeS, 9);

        // Advance another 10.0 s (15.0 s since pos0): total displacement = run_m * (15 / 20) = 0.09 m downhill.
        sim.Step(10.0 - age0, frozen: false, Affine.Translation(0, 0.5, 0), colliders);
        V3 deltaTotal = stuck.WorldPosition() - pos0 + new V3(s45, -s45, 0) * (runM * (age0 / stickS));
        double expected15 = runM * (15.0 / stickS);
        Assert.Equal(expected15, deltaTotal.Length(), 6);
    }

    [Fact]
    public void FadeAlphaHoldsOneUntilSeventyFivePercentThenFadesLinearlyAndRemovesAtStickS()
    {
        // Hand derivation (stick_s = 20 s):
        //   - 0.75 * 20 = 15.0 s  -> alpha = 1.0
        //   - 0.875 * 20 = 17.5 s -> alpha = (20 - 17.5) / (0.25 * 20) = 2.5 / 5.0 = 0.5
        //   - >= 20.0 s           -> alpha = 0.0 and droplet is removed from Stuck.
        const double stickS = 20.0;
        Assert.Equal(1.0, DropletSim.FadeAlpha(0.0, stickS), 9);
        Assert.Equal(1.0, DropletSim.FadeAlpha(0.75 * stickS, stickS), 9);
        Assert.Equal(0.5, DropletSim.FadeAlpha(0.875 * stickS, stickS), 9);
        Assert.Equal(0.0, DropletSim.FadeAlpha(stickS, stickS), 9);

        // Verify live simulation lifecycle by spawning directly on the rest plane (y = 0) at t = 0.
        var fx = MakeEffect(pulsesS: new[] { 0.0 }, count: 1, axis: new V3(0, -1, 0),
                            speedMS: 1.0, spreadDeg: 0.0, stickS: stickS);
        var sim = new DropletSim("fin-fade", fx);
        var onPlane = Affine.Translation(0, 0, 0);
        var colliders = Array.Empty<DropletCollider>();

        // Tiny initial step lands immediately at y = 0 with StickAgeS ≈ 0.
        sim.Step(1e-6, frozen: false, onPlane, colliders, fallbackRestY: 0.0);
        var stuck = Assert.Single(sim.Stuck);

        sim.Step(0.75 * stickS - stuck.StickAgeS, frozen: false, onPlane, colliders, fallbackRestY: 0.0);
        Assert.Single(sim.Stuck);
        Assert.Equal(1.0, stuck.Alpha, 9);

        sim.Step(0.125 * stickS, frozen: false, onPlane, colliders, fallbackRestY: 0.0);
        Assert.Single(sim.Stuck);
        Assert.Equal(0.875 * stickS, stuck.StickAgeS, 9);
        Assert.Equal(0.5, stuck.Alpha, 9);

        sim.Step(0.125 * stickS, frozen: false, onPlane, colliders, fallbackRestY: 0.0);
        Assert.Empty(sim.Stuck);
        Assert.True(sim.IsFinished);
    }

    [Fact]
    public void LiveDropletsCappedAt1500EvictingOldestStuckFirst()
    {
        // Hand derivation:
        //   Client cap = 1500.
        //   Sim A lands 1000 droplets on plane x = 0 at t = 0, then steps 2.0 s so their StickAgeS = 2.0 s.
        //   Sim B (sharing the same client DropletBudget) lands 400 droplets on plane x = 10 at t = 0, steps 0.5 s (StickAgeS = 0.5 s).
        //   Total live = 1400.
        //   Now Sim C launches 300 flying droplets high in the air (y = 50 m):
        //     1400 + 300 = 1700 -> 200 droplets must be evicted to stay at 1500.
        //     Oldest stuck go first: 200 of Sim A's 2.0 s-old stuck droplets are evicted (1000 - 200 = 800 left),
        //     all 400 of Sim B's newer stuck droplets remain, and all 300 of Sim C's flying droplets remain.
        //     800 + 400 + 300 = 1500.
        var budget = new DropletBudget(DropletSim.MaxLiveDroplets);
        var colliders = Array.Empty<DropletCollider>();

        var fx100 = MakeEffect(pulsesS: Enumerable.Range(0, 10).Select(i => i * 0.001).ToArray(),
                               count: 100, axis: new V3(0, -1, 0), speedMS: 1.0, stickS: 100.0);
        var simA = new DropletSim("cap-a", fx100, "A", budget);
        simA.Step(0.02, frozen: false, Affine.Translation(0, 0, 0), colliders, fallbackRestY: 0.0);
        simA.Step(2.0, frozen: false, Affine.Translation(0, 0, 0), colliders, fallbackRestY: 0.0);
        Assert.Equal(1000, simA.Stuck.Count);

        var fx400 = MakeEffect(pulsesS: new[] { 0.0, 0.001, 0.002, 0.003 },
                               count: 100, axis: new V3(0, -1, 0), speedMS: 1.0, stickS: 100.0);
        var simB = new DropletSim("cap-b", fx400, "B", budget);
        simB.Step(0.01, frozen: false, Affine.Translation(10, 0, 0), colliders, fallbackRestY: 0.0);
        simB.Step(0.5, frozen: false, Affine.Translation(10, 0, 0), colliders, fallbackRestY: 0.0);
        Assert.Equal(400, simB.Stuck.Count);
        Assert.Equal(1400, budget.LiveCount);

        var fx300 = MakeEffect(pulsesS: new[] { 0.0, 0.001, 0.002 },
                               count: 100, axis: new V3(0, 1, 0), speedMS: 2.0, stickS: 100.0);
        var simC = new DropletSim("cap-c", fx300, "C", budget);
        simC.Step(0.01, frozen: false, Affine.Translation(20, 50, 0), colliders, fallbackRestY: 0.0);

        Assert.Equal(DropletSim.MaxLiveDroplets, budget.LiveCount);
        Assert.Equal(800, simA.Stuck.Count);
        Assert.Equal(400, simB.Stuck.Count);
        Assert.Equal(300, simC.Flying.Count);
    }

    [Fact]
    public void SameFinaleIdProducesIdenticalLaunchDirectionsAndRespectsConeAngle()
    {
        // Hand derivation:
        //   spread_deg = 15° => every launch direction d satisfies dot(d, axis) >= cos(15°) ≈ 0.9659258.
        //   Two independent simulations with id "fin-det-1" produce bit-for-bit identical launch velocities;
        //   a simulation with id "fin-det-2" produces different launch directions.
        const double spreadDeg = 15.0;
        double minDot = Math.Cos(spreadDeg * Math.PI / 180.0);
        var axis = new V3(0, 1, 0);
        var fx = MakeEffect(pulsesS: new[] { 0.0, 0.5 }, count: 25, axis: axis, speedMS: 3.0, spreadDeg: spreadDeg);

        var sim1 = new DropletSim("fin-det-1", fx);
        var sim2 = new DropletSim("fin-det-1", fx);
        var simOther = new DropletSim("fin-det-2", fx);
        var emitter = Affine.Translation(0, 1, 0);
        var colliders = Array.Empty<DropletCollider>();

        sim1.Step(0.0, frozen: false, emitter, colliders, fallbackRestY: -10);
        sim2.Step(0.0, frozen: false, emitter, colliders, fallbackRestY: -10);
        simOther.Step(0.0, frozen: false, emitter, colliders, fallbackRestY: -10);

        Assert.Equal(25, sim1.Flying.Count);
        Assert.Equal(25, sim2.Flying.Count);
        bool anyDifferentFromOther = false;
        for (int i = 0; i < 25; i++)
        {
            Assert.Equal(sim1.Flying[i].Velocity, sim2.Flying[i].Velocity);
            V3 dir = sim1.Flying[i].Velocity.Normalized();
            Assert.True(dir.Dot(axis) >= minDot - 1e-12, $"droplet {i} outside {spreadDeg}° cone: dot={dir.Dot(axis)}");
            if (sim1.Flying[i].Velocity != simOther.Flying[i].Velocity)
                anyDifferentFromOther = true;
        }
        Assert.True(anyDifferentFromOther);
    }

    [Fact]
    public void SpawnCapsuleIsIgnoredForFirst50MillisecondsAndRestPlaneUsesLowestCapsulePoint()
    {
        // Hand derivation:
        //   Spawn capsule around origin: A = (0, 0.5, 0), B = (0, 1.5, 0), R = 0.20 m -> lowest point = 0.5 - 0.20 = 0.30 m.
        //   Droplet spawns at (0, 1.0, 0) (inside that capsule) moving horizontally at 10 m/s (+X):
        //   In 0.03 s (< 0.05 s grace) it travels 0.30 m (> 0.20 m radius), escaping the spawn capsule without sticking,
        //   and its pulse rest plane is captured as 0.30 m (the lowest capsule point).
        var fx = MakeEffect(pulsesS: new[] { 0.0 }, count: 1, axis: new V3(1, 0, 0),
                            speedMS: 8.0, spreadDeg: 0.0, sizeM: 0.005);
        var sim = new DropletSim("fin-grace", fx, "Self");
        var colliders = new[]
        {
            new DropletCollider("Self:trunk", new DropletBone("Self", "Spine"),
                                new CapsuleNow(new V3(0, 0.5, 0), new V3(0, 1.5, 0), 0.20)),
        };

        sim.Step(0.04, frozen: false, Affine.Translation(0, 1.0, 0), colliders, fallbackRestY: -5.0);
        var flying = Assert.Single(sim.Flying);
        Assert.Empty(sim.Stuck);
        Assert.Equal(0.30, flying.RestPlaneY, 9);

        // Continue stepping until it falls onto the captured rest plane y = 0.30 m.
        while (sim.Flying.Count > 0 && sim.ElapsedRealS < 2.0)
            sim.Step(0.01, frozen: false, Affine.Translation(0, 1.0, 0), colliders, fallbackRestY: -5.0);
        var landed = Assert.Single(sim.Stuck);
        Assert.Null(landed.Bone);
        Assert.Equal(0.30, landed.WorldPosition().Y, 6);
    }

    [Fact]
    public void SpawnCapsuleStaysIgnoredPastGraceUntilTheDropletHasLeftIt()
    {
        // Hand derivation (review 2026-12-15):
        //   Emitter limb capsule along +X: A = (-0.5, 1, 0), B = (0.5, 1, 0), R = 0.10 m; spawn at (0, 1, 0), inside.
        //   Droplet along the limb (+X) at 1 m/s, size 0.005 m: at 0.05 s it is 0.05 m out, still inside the capsule
        //   (axis distance 0 + fall 0.5·9.81·0.05² ≈ 0.012 m < 0.105 m). With the old fixed 50 ms grace the next step
        //   "hit" the own capsule from inside and stuck the droplet on its skin (Bone set, near t = 0.06 s).
        //   Now the capsule stays ignored until the droplet leaves it: the axis distance reaches 0.105 m when
        //   0.5·9.81·t² = 0.105 -> t ≈ 0.146 s, x ≈ 0.146 m (< 0.5, still over the limb), from inside out — no hit.
        //   It then falls to the rest plane = lowest capsule point 1 - 0.10 = 0.90 m without touching the capsule.
        var fx = MakeEffect(pulsesS: new[] { 0.0 }, count: 1, axis: new V3(1, 0, 0),
                            speedMS: 1.0, spreadDeg: 0.0, sizeM: 0.005);
        var sim = new DropletSim("fin-limb", fx, "Self");
        var colliders = new[]
        {
            new DropletCollider("Self:arm", new DropletBone("Self", "Arm"),
                                new CapsuleNow(new V3(-0.5, 1, 0), new V3(0.5, 1, 0), 0.10)),
        };
        sim.Step(0.0, frozen: false, Affine.Translation(0, 1, 0), colliders, fallbackRestY: -5.0);
        while (sim.Flying.Count > 0 && sim.ElapsedRealS < 2.0)
            sim.Step(0.01, frozen: false, Affine.Translation(0, 1, 0), colliders, fallbackRestY: -5.0);
        var landed = Assert.Single(sim.Stuck);
        Assert.Null(landed.Bone);
        Assert.Equal(0.90, landed.WorldPosition().Y, 6);
    }

    [Fact]
    public void PulseInsideAnotherFiguresCapsuleConsumesPulseWithoutSpawningWhileOwnCapsuleSpawns()
    {
        // Hand derivation:
        //   Capsule segment A = (0, 0.5, 0) to B = (0, 1.5, 0), radius R = 0.20 m -> centre at (0, 1.0, 0).
        //   Spawn point = (0, 1.0, 0) -> distance to capsule axis = 0.0 m <= R (0.20 m).
        //   pulses_s = [0.4], count = 12, speed_m_s = 6.0 m/s (+X), size_m = 0.01 m:
        //   1) Capsule owned by figure "B" while emitter is "A" (Bone.Figure != EmitterFigure):
        //      At t = 0.42 s (past pulse time 0.40 s): pulse is consumed (PulsesFired == 1), 0 droplets spawned (LiveCount == 0).
        //   2) Same capsule owned by figure "A" while emitter is "A" (Bone.Figure == EmitterFigure):
        //      At t = 0.42 s (0.02 s into flight < 0.05 s own-capsule grace): PulsesFired == 1 and all 12 droplets are live (LiveCount == 12).
        //   3) Distance test uses capsule R WITHOUT droplet radius: spawn at (0.205, 1.0, 0) against "B"'s capsule
        //      has distance 0.205 m > R (0.20 m) (though <= R + r_d = 0.21 m) -> NOT suppressed, spawns 12 live droplets.
        const int count = 12;
        var fx = MakeEffect(pulsesS: new[] { 0.4 }, count: count, axis: new V3(1, 0, 0),
                            speedMS: 6.0, spreadDeg: 5.0, sizeM: 0.01);
        var capsule = new CapsuleNow(new V3(0, 0.5, 0), new V3(0, 1.5, 0), 0.20);
        var centerSpawn = Affine.Translation(0, 1.0, 0);

        var foreignColliders = new[]
        {
            new DropletCollider("B:torso", new DropletBone("B", "Spine"), capsule),
        };
        var simForeign = new DropletSim("fin-foreign", fx, emitterFigure: "A");
        simForeign.Step(0.42, frozen: false, centerSpawn, foreignColliders, fallbackRestY: -5.0);
        Assert.Equal(1, simForeign.PulsesFired);
        Assert.Equal(0, simForeign.LiveCount);

        var ownColliders = new[]
        {
            new DropletCollider("A:torso", new DropletBone("A", "Spine"), capsule),
        };
        var simOwn = new DropletSim("fin-own", fx, emitterFigure: "A");
        simOwn.Step(0.42, frozen: false, centerSpawn, ownColliders, fallbackRestY: -5.0);
        Assert.Equal(1, simOwn.PulsesFired);
        Assert.Equal(count, simOwn.LiveCount);

        var simJustOutsideR = new DropletSim("fin-edge", fx, emitterFigure: "A");
        simJustOutsideR.Step(0.42, frozen: false, Affine.Translation(0.205, 1.0, 0), foreignColliders, fallbackRestY: -5.0);
        Assert.Equal(1, simJustOutsideR.PulsesFired);
        Assert.Equal(count, simJustOutsideR.LiveCount);
    }
}
