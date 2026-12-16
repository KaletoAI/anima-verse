# npc_walk

- Origin: the browser scene's deleted `smoke_npc_walk.mjs` @ 011cd048aa3cc2937186d7f35d2203af9491db8a
- Executed by: `native/tests/NpcWalkVectorTests.cs`
- Vectors: `shared/test-vectors/npc_walk.json`

## Derivation

```text
/**
 * Task 30: pure NPC walking vectors, derived BY HAND (never from output).
 * Source of npc_walk.json; world metres, seconds and radians throughout.
 *
 * [1] npcGoal retires each leading station at 3D distance < 1.5, then uses
 * the first remaining point or target. From (0,0,0), stations (1,0,0) and
 * (0,1,0) both retire (distance 1); (3,0,4) stays (sqrt(9+16)=5).
 * Delta ignores Y, so that goal has distance 5 and run distance 5+10=15.
 * A station at 1.5 stays: run distance 11.5. A station at (0,2,0) stays
 * (3D distance 2) but horizontal distance is zero: standing, run distance 10.
 * A custom stair radius 0.05 keeps a station at 0.1: run distance 10.1.
 * With no stations, target (10,2,0) gives delta (10,0,0), both distances 10.
 * Retiring the only station at 1 gives the same target with retired=1.
 * Distance exactly 0.05 is not moving (> is strict); target height 9 is ignored.
 *
 * [2] npcStepValue builds a plan with horizontal distance d and adds 10 only
 * while a waypoint remains. Run iff distance > 6, type walk_run, no reckoning.
 * Step = min(d, (run ? 3.5 : 1.5)*dt*pace)*paceLimit, only when d>0.05
 * and limit>0 (WALK_SPEED 1.5 m/s and RUN_SPEED 3.5 m/s since 2026-12-17,
 * user decision; 1.4 and 1.4*1.8 = 2.52 from 2026-12-10, 3.4 and 6.12
 * before). At dt=.1, walk=1.5*.1=.15, run=3.5*.1=.35; six metres walks,
 * seven runs, a station two metres away runs (2+10=12). Types
 * walk/swim/crawl and reckoning all walk at .15. Pace .4 gives
 * .15*.4=.06. For d=.1, dt=1, limit=.5: min(.1,1.5)*.5=.05, proving cap
 * BEFORE limit. Limit zero holds
 * even when running=true. d=.05 stands with step zero. A measured step .2
 * replaces nominal speed; with limit .5 it gives .1, without a run boost.
 *
 * [3] Neighbours are in a strict 3D sphere <4.5. Empty -> null. From origin,
 * (2,0,0), (0,2,2) are inside (2 and sqrt(8)); (4.5,0,0) is excluded at
 * equality, (0,5,0) by height. Centroid ((2+0)/2,(0+2)/2,(0+2)/2)=(1,1,1).
 *
 * [4] standingFacing: view yaw 0 yields (sin(0),0,cos(0))=(0,0,1),
 * ahead of marker (1,2,3). Without view the marker is copied, including Y=2.
 * Without either, position (1,2,3) toward neighbour (4,9,7) yields (3,0,4).
 * With none of the three requests it returns null (keep the current facing).
 * facingYaw ignores a vector when length squared <1e-6. (.0001,0,0)
 * has square 1e-8 -> null; (0,0,.001) has square 1e-6 -> atan2(0,.001)=0.
 * East atan2(1,0)=pi/2=1.5707963267948966; west is its negative.
 * Gate includes Y: (0,1,0) is accepted, atan2(0,0)=0.
 *
 * [5] Y = current+(target-current)*min(1,4*dt): (2,7,.1) gives
 * 2+5*.4=4; dt=.5 caps to 7; dt=0 leaves 2. Yaw uses 10*dt and wraps
 * delta to [-pi,pi], retaining BOTH endpoints. (0,1,.05) -> .5; dt=.2 ->1.
 * (3,-3,.05): delta=-6+2pi, half added to 3 gives pi=3.141592653589793.
 * (-3,3,.05) gives -pi. Exact +/-pi targets from zero give +/-pi/2.
 *
 * [6] liftStops reads source then destination, each falling back to level 0.
 * Fixture has level 0 at (2,0,1), level 2 at (2,6,1). 0->2 and missing
 * 1->2 both return those points in that order. 0->missing 3 returns level
 * zero twice (no deduplication). No stops returns []; with only level 2,
 * missing source 1 is skipped and destination (2,6,1) remains alone.
 *
 * Adapter npcStepValue(d, hasWaypoint, movement, reckoning, dt, pace, limit,
 * reckonedStep=null) constructs the plan as above and calls npcStep. liftStops
 * takes [level, point] pairs, converted to a Map. The existing prop_water.json
 * runs unchanged as a dependency, through exactly its source-smoke adapters.
 */
```
