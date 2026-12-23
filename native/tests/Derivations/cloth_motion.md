# cloth_motion

- Origin: none — native-first derivation (the cloth motion of worn pieces, `native/Core/Figures/ClothMotion.cs`;
  contract `docs/schnittstellen-3d.md` § A3a `garment.cloth`)
- Executed by: `native/tests/ClothMotionVectorTests.cs` (`ClothParts.Of`, `ClothMotion` build, `Step`, `ToBind`) and
  `scripts/smoke_cloth_motion.mjs` (the Game-Admin preview's port `clothMotion.ts`)
- Vectors: `shared/test-vectors/cloth_motion.json`

## Derivation

```text
THE QUAD (fixture QUAD): four vertices (0, 0.1, 0), (0.1, 0.1, 0), (0, 0, 0), (0.1, 0, 0), normals (0, 0, 1),
faces [0, 2, 1, 1, 2, 3], one bind (0) with weight 1. THE BODY (fixture PLANE): the points (0.01 i, 0.01 j, -0.05),
i, j = 0..10, normals (0, 0, 1), bind 0; ClothBody.Build with reach 0.12.

[1] ClothParts.Of: "mixamorig:Neck" and "Head" -> Neck (1); "mixamorig:LeftForeArm", "LeftHand" -> LeftArm (2);
    "mixamorig:RightArm" -> RightArm (3); "mixamorig:LeftUpLeg", "LeftToeBase" -> LeftLeg (4); "RightFoot" ->
    RightLeg (5); "mixamorig:Hips", "Spine2", "LeftShoulder" -> Trunk (0) (a shoulder is no arm: "Shoulder" holds
    neither "Arm" nor "Hand").

[2] build, the quad as LeftArm: no vertex shares a place and no face lies opposite another (one layer), so 4
    particles; the threads are the 5 distinct edges (four sides and the diagonal 1-2); one bend joins the corners
    across the diagonal (0, 3). An arm carries the piece and the quad has no closed border ring of 8, so nothing is
    held: 0.
[3] build, the quad as Trunk: no shoulder, neck or arm carries it, so its upper edge is held: the centre is
    (0.05, 0, 0); vertices 0 and 2 lie at angle atan2(0, -0.05) = pi -> slice floor(2 pi / (pi / 12)) = 24, vertices 1
    and 3 at angle 0 -> slice 12; per slice the top y is 0.1, and y > 0.1 - 0.02 holds vertices 0 and 1: 2 held.

THE STEP (silk: bend 0.15, friction 0.2, drag 1.2, settle k = 25), identity bind matrix, dt = 1/60:
steps = round(dt * 60 * 5) = 5, h = dt / 5 = 1/300, keep = exp(-1.2 h) = 0.99600798934, soft = 1 / (1 + h^2 k) =
0.99972229936. Per substep j (t = j / 5) every free particle: v' = v keep + g_rel h; x <- (x + v' h + goal_j h^2 k)
soft; then the threads, the bend, the tethers and the contacts; v <- (x_new - x_old) / h. The first Step after the
build (or a Reset) puts every particle on its target and returns. When every particle of the quad is free (LeftArm)
and they all move alike, no thread, bend or tether changes length and the body plane stays 0.05 m behind the
cloth (it moves with the frame), so each particle follows the same 1-D recurrence and the output is the skinned
vertex plus that offset.

[4] at rest: 10 more frames with the identity matrix and no shift: g_rel = (up - (0, 1, 0)) g = 0, goal = x, so x
    stays: every output vertex equals its bind position (offset 0).
[5] a walk, shift s = (0.025, 0, 0) per frame for two frames after the first: X = x - rest along x starts at -s after
    the frame shift, goal_j = rest - s (1 - j / 5):
      frame 2: X = -0.024951630799, frame 3 (X -= s again, v carried): X = -0.049697933485;
    y and z offsets 0.
[6] the part tilted: the bind matrix turns 90 degrees about z (rows (0, -1, 0, 0), (1, 0, 0, 0), (0, 0, 1, 0)), so the
    part's up is its matrix's second column (-1, 0, 0) and g_rel = (-1, -1, 0) * 9.81; goal = target is fixed. One
    frame after the first: U_j per axis with a = -9.81: v' = v keep + a h; U <- (U + v' h) soft:
      U = -0.001624219236 on x and on y, 0 on z.
[8] a stretched pose holds its drape: the bind matrix scales x by 1.25 (rows (1.25, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0)),
    as skinning stretches a drape in a real pose. The target is (0, 0.1, 0), (0.125, 0.1, 0), (0, 0, 0), (0.125, 0, 0);
    the second column stays (0, 1, 0), so g_rel = 0; the body plane, posed alike, stays 0.05 m behind the cloth. The
    threads, bends and tethers take their lengths from the POSED drape (the 0.1 m edges are 0.125 m now), so the
    target meets every constraint, goal = x, and two frames after the first the output IS the target (to 1e-6).
    With the bind lengths (0.1 m) the horizontal threads would pull the quad's sides 0.025 m towards each other.
[9] the reach holds the tilted part: case [6] with the fixture SILK_SHORT (SILK with reach 0.001 m). Free, the
    particle would end 0.001624219236 m off its target on x and on y (length 0.002297 > 0.001); the leash runs after
    the tethers in every substep and puts each particle back on the sphere of radius reach about its goal (= the
    target, which does not move), and x and y stay equal (same gravity, same constraints), so the output is the
    skinned vertex plus -0.001 / sqrt(2) = -0.000707106781 on x and on y, 0 on z. The other cases use SILK with reach
    0.5 m, far above every offset they reach (0.05 m), so the leash changes none of them.
[10] / [11] the room by fit and opening (fn rooms: per particle how far it may move from its draped place). GRID is a
    7 x 5 grid of 0.01 m (rest (i 0.01, j 0.01, 0), vertex j 7 + i, two triangles per square), one particle per vertex,
    its one border ring = the 20 outer particles. FITTED: reach 0.03 (the opening's edge), body_reach 0.01,
    sleeve_reach 0.002, opening_band 0.02.
    [10] as LeftArm: every particle is an arm's, so the only ring is a cuff, not an opening: every room is
         sleeve_reach = 0.002.
    [11] as Trunk: the ring is the opening. Along the threads the shortest way from (i, j) to the border is straight
         along a grid line, d = 0.01 min(i, 6 - i, j, 4 - j) (a diagonal of 0.01414 never shortens it); room =
         0.03 + (0.01 - 0.03) d / 0.02 for d < 0.02, else 0.01: the border 0.03, the next ring (d 0.01) 0.02, the
         three middle particles (2..4, 2) with d = 0.02 the body's 0.01. (The top edge is also held here, a trunk
         nothing carries; the room is reported for every particle.)
[12] GRID_PAIR = GRID and a copy shifted by x 0.075 (its left column at 0.075, 0.015 from GRID's right column at 0.06):
    two border rings, both with their highest point at y 0.04; the first (GRID's, the lower particle indices) is the
    opening, and the copy's ring lies 0.015 < opening_band 0.02 from it, so it joins. The threads do not connect the
    two, so each grid measures from its own border: both get [11]'s 35 rooms. (Without the join the copy would have
    no opening within reach: every room 0.01.)
[13] / [14] the seam's particles (fn seamed: per particle whether it lies within SEAM_BAND_M = 0.015 of a border along the
    threads). [13] FITTED has seam 0: nothing is seamed. [14] SEAMED = FITTED with seam 0.5 on GRID: the border ring
    (d 0) and the next ring (d 0.01 < 0.015) are seamed, the three middle particles (2..4, 2) with d 0.02 are not:
    32 true, 3 false. A bend whose two particles are both seamed bends with 0.15 + 0.85 x 0.5 = 0.575, every other
    with the fabric's 0.15 (the bend numbers are not reported; [4]-[9] keep seam 0, so their numbers stand).
[15] a seam holds the tilted part: case [6] with SILK_SEAMED (SILK with seam 1). All four particles lie on the quad's
    border, so all are seamed, and each settles with 25 x 1000^1 = 25000; the same five substeps as [6] with
    soft = 1 / (1 + h^2 25000), h = 1/300: U = -0.000550632797 on x and on y, 0 on z (the constraints still hold:
    every particle moves alike).
    The SILK and SILK_SHORT fixtures carry body_reach = sleeve_reach = reach and opening_band 0, so [4]-[9] keep their
    numbers.
[7] ToBind: the matrix rows (0, -2, 0, 1), (2, 0, 0, 2), (0, 0, 2, 3) (turn 90 degrees about z, scale 2, then move
    (1, 2, 3)) sends the bind point (0.3, 0.5, 0.7) to (1 - 1.0, 2 + 0.6, 3 + 1.4) = (0, 2.6, 4.4); ToBind of the
    output (0, 2.6, 4.4) gives back (0.3, 0.5, 0.7), and of the normal (0, 1, 0) the unit (1, 0, 0) (M^-1 (0, 1, 0) =
    (0.5, 0, 0)).
```
