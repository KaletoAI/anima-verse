#!/usr/bin/env node
/**
 * Ruling A212, the owner's procedure of 2026-11-20 and the objective of 2026-11-22: the TWO-KEY-FRAME Auto-align of
 * `packages/scene-render/src/pairAlign.ts` (solveAlign, alignByPasses, keyReport, keyLamp, keyReasons). Every expected
 * number is derived BY HAND below (§ B5a), never recorded from a run.
 *
 * THE OBJECTIVE (pairAlign THE RESIDUALS): at both key frames the shaft line's offset at the opening plane and the
 *   angle's lever L·(d − u) (L = 0.1 m); at the deep frame the DEPTH TARGET s_root* = min(−m, (depth − r_tip) − m −
 *   (s_tip − s_root)), m = 0.002. Every stroke below has its shaft 0.12 m long ALONG its direction and a channel of
 *   depth 0.15 with r_tip 0.015, so (depth − r_tip) − m − 0.12 = 0.135 − 0.002 − 0.12 = +0.013 > −0.002: the ROOT binds,
 *   s_root* = −0.002 (the root joint 2 mm in front of the opening, the tip 0.118 inside).
 *
 * Usage: node scripts/smoke_pair_align.mjs   (no server, no world; bundles scene-render with esbuild)
 *
 * FIXTURE (metres, degrees). The moving figure's clip frame is turned 30° about +Y: basis B with the columns
 *   side = (cos 30°, 0, −sin 30°), up = (0, 1, 0), forward = (sin 30°, 0, cos 30°); the body axes (root angle) are
 *   side/up, the partner's tilt/roll axes side/forward. The channel: opening O = (0, 0.9, 0.4), axis
 *   u = B·(0, −sin 15°, cos 15°), depth 0.15, the tip's radius 0.015 → the bottom condition s_tip ≤ 0.135.
 *   The part: 4 links of 0.03 (L = 0.12), raised 1. Its RAW direction (root angle 0/0) is d₀ = q(A*)⁻¹·u for the
 *   CORRECT root angle A* = (pitch 12°, yaw −5°), q = rootTurnQuat(body, ·) — so the part rendered with A* points along u.
 *   8 frames φ = k/8: tip s(φ) = 0.03 + 0.035·(1 − cos 2πφ) (shallow φ = 0: s = 0.03, deep φ = ½: s = 0.10), the
 *   root P_0 = O + (s − L)·u (deep: s_root = −0.02, outside), the chain P_k = P_0 + 0.03·k·q(A)·d₀, the pivot (hips)
 *   P_0 + B·(0, 0.1, −0.1). A misplacement by a partner shift e is P ↦ P + B·e for every point and the pivot.
 *   Cap: alignCap() = 8 cm in every direction (side, up, forward), tilt/roll 10°; root ranges ±60° / ±30°.
 *   [1] RECOVERY: measured with the root angle A_m = (4°, 3°) (error −8° / +8°) and the partner shift
 *       e = (2, 3 cos 15°, 3 sin 15°) cm = (2, 2.8978, 0.7765) cm (B·e ⊥ u: a misplacement ACROSS the axis — along u
 *       no lateral residual can see it, and none should). The unique zero of the lateral residuals: x = −e (the root
 *       joint back on the axis line at both key frames needs the shift; its across-axis part is 2-dimensional and so is
 *       −B·e) and the root angle A* (the shaft along u), tilt/roll 0 (the null direction: the ridge keeps them). ALONG
 *       the axis the depth target decides: the deep root sits at s = −0.02 and goes to −0.002, i.e. the figure moves
 *       0.018 along +u: x = −e + 0.018·(0, −sin 15°, cos 15°) = (−2, −2.8978 − 0.4659, −0.7765 + 1.7387) cm =
 *       (−2, −3.3637, 0.9622) cm (B·(0, −sin 15°, cos 15°) = u). Expect |x − that| < 1 mm, |root − A*| < 0.2°,
 *       |tilt|, |roll| < 0.2°; the report after (moveSample with the solution): root and tip off axis < 0.1 mm at both
 *       key frames, shaft 0° (< 0.05°), the deep root at −2 mm (±0.05) and the tip at 118 mm, lamp green, no hits.
 *       TWO RELATIONS on the same figure (a second, unrooted chain whose correct stroke lies on a second axis through
 *       O₂ = O + B·(0.08, 0.05, 0), measured with the same e and the same stroke depths; it sees the shift only): the
 *       same answer.
 *   [2] A CORRECT LINE, A SHALLOW STROKE (deep s_tip 0.10, s_root −0.02) goes to FULL DEPTH: measured at A* and e = 0
 *       the axis error is 0 at both frames; only the depth target costs, 0.018 along +u → x = 0.018·(0, −sin 15°,
 *       cos 15°) = (0, −0.46587, 1.73867) cm (±0.05 mm), root moved < 0.01°, tilt/roll < 0.01°; deep root −2 mm. (The
 *       objective of 2026-11-20 left such a stroke where it was — the diagnosis of 2026-11-21.)
 *   [3] ROOT INSIDE AT THE DEEP FRAME: the correct stroke moved 3 cm along +u (deep s_tip 0.13 ≤ 0.133, s_root +0.01 —
 *       inside). Laterally nothing is wrong, so only the hinge max(0, s_root + 0.002) costs: the solve moves the figure
 *       along −u by exactly 0.012 → x = −0.012·(0, −sin 15°, cos 15°) = (0, 0.31058, −1.15911) cm (±0.05 mm), deep
 *       s_root −2 mm (rootOutside), s_tip 0.118; lamp green.
 *   [4] CAPS: [1] with e = (10, 0, 0) cm: side needs −10 cm, the cap stops it at −8 cm → hits ∋ 'side', lamp not green, the
 *       reasons name 'caps'. (Roll and root yaw then take what they can of the rest at the cost of the angle's lever;
 *       how much is not asserted.) A* = (12°, −35°) measured at (12°, 0°): the yaw needs −35°, beyond its range ±30° →
 *       hits ∋ 'yaw', not green.
 *   [5] CONVERGENCE OF THE PASSES (alignByPasses): the "measured" chain carries only g = 0.85 of the root angle applied
 *       (a chain that follows its root turn only partly). The model turns the measured chain by q(new)·q(applied)⁻¹, so
 *       per pass the realised angle r obeys r_{k+1} = g·T + (1 − g)·r_k (T = A*): the error shrinks by 0.15 per pass —
 *       from 8° to 8·0.15⁴ ≈ 0.004° after four. Expect at most ALIGN_PASSES (5) passes, converged, the realised root
 *       angle g·A within 0.02° of A*, the increments shrinking (each pass's root step ≤ 0.2 × the one before, up to the
 *       ridge/Gauss–Newton tolerance), and the measured key frames green.
 *   [6] JOIN (end clips): [2]'s correct stroke, no tilt/roll axes (a group clip), the join Δ = B·(0.01, 0, 0), weight 1.
 *       Two key frames (N = 2). ALONG u the depth target (deep s_root −0.02 → −0.002, one frame, weight 1) and the join
 *       (which wants no shift there, weight N = 2) share: (a − 0.018)² + 2a² → a = 0.006, so the root joints stand at
 *       ρ_deep = 0.014 and ρ_shallow = 0.084 in front of the opening. ACROSS: a side shift y (B·side ⊥ u) moves the shaft
 *       line's crossing of the opening plane by y at both frames; a root yaw ψ turns the shaft about the body's up
 *       axis, up × u = cos 15°·side, so with ψ' = cos 15°·ψ (radians) the crossing moves by ρ_k·ψ' and the lever costs
 *       0.1·ψ' at both frames: cost Σ_k (y + ρ_k ψ')² + 2·(0.1ψ')² + 2(y − 0.01)². Least in ψ': ψ' = −y·Σρ/(Σρ² + 0.02)
 *       = −y·0.098/0.027252; left in y: Q·y² + 2(y − 0.01)² with Q = 2 − 0.098²/0.027252 = 1.647586 → y = 0.02/(Q + 2)
 *       = 0.0054831 (±2e-5; the small-angle steps are below 1e-6).
 *   [7] relativeOf / joinDelta: frame Ry(90°) row-major [0,0,1, 0,1,0, −1,0,0], anchor (1, 0, 2), hips (1, 0.1, 3):
 *       d = (0, 0.1, 1), frameᵀd = (−1, 0.1, 0); joinDelta of that rel from the same hips = (0, 0, 0); from hips
 *       (1, 0.1, 2.5) = (0, 0, 0.5).
 *   [8] THE RECEIVING FIGURE NEVER MOVES: hits {e 1, r 0}, {e 2, r 0}, {e 1, r 3} → alignMovers keys exactly {1, 2}.
 *   [9] keyFrames of tips s = 0.05, 0.02, 0.09, 0.02, 0.09 → deep 2 (first of the ties), shallow 1; alignCap(4) = side,
 *       up and forward 4 cm (the range is the only shift cap, the same in every direction).
 *   [10] REAL-SHAPED: THE AXIS TURNS BETWEEN THE KEY FRAMES (the a kneeling pair clip capture of 2026-11-21: the receiving
 *       axis 8° apart at the deep and the shallow frame, the two axis lines crossing about 0.2 m in front of the
 *       opening, a 0.107 m part). Basis B = I (side x, up y, forward z), shift only (no root angle, no tilt/roll axes —
 *       the part's direction cannot turn), C = cos 4°, S = sin 4°. The crossing X = (0, 0.9, 0.2); the deep axis
 *       u_d = (0, S, C), the shallow u_s = (0, −S, C); the openings O_d = X + 0.2·u_d, O_s = X + 0.2·u_s; the part along
 *       m = (0, 0, 1): root X + t·m, tip X + (t + 0.107)·m, t = 0.127 at the deep frame and 0.057 at the shallow one.
 *       Measured: deep s_root = 0.127·C − 0.2 = −0.073309, s_tip = 0.234·C − 0.2 = +0.033430 (≈ the capture's +34 mm);
 *       shallow s_tip = 0.164·C − 0.2 = −0.036400. A shift (a, b, f) moves the line to X + (a, b, 0) + t·m: it crosses
 *       the deep opening plane off the axis by (a, (b − 0.2·S)/C) in magnitude (the in-plane part is (b − 0.2S)·(n − (S/C)·m)
 *       with n = (0, 1, 0), length |b − 0.2S|/C), the shallow one by (a, |b + 0.2S|/C); the lever is 0.1·2 sin 2° at
 *       both, whatever the shift. Least at a = 0, b = 0: each frame keeps 0.2·S/C = 0.2·tan 4° = 13.985 mm (no shift can
 *       put ONE line through two openings 2·0.2·S = 27.9 mm apart). Along m only the depth target counts: s_root =
 *       (0.127 + f)·C − 0.2 = −0.002 (bottom: 0.133 − 0.107·C = 0.02626 > −0.002, the root binds) → f = 0.198/C − 0.127 =
 *       0.0714835 m (< the 8 cm cap). Expect x = (0, 0, 0.07148) (±0.05 mm), deep root −2.000 mm, deep tip −2 + 107·C =
 *       104.739 mm, opening offset 13.985 mm at both key frames, lever 6.980 mm, tip inside, root outside, no hits;
 *       the reasons only 'off_axis' (13.985 > 10 → red).
 *       FAILS ON THE OLD CODE (commit 99a32b3f3a82b83faf8357d2c59058131bbb259e, root joint and tip off the LINE at both
 *       frames): the four points' line distances are |t_i|·S at their own frame (t_i along m from X), least where the
 *       points crowd X — 0.2 m in front of the opening — and only "tip inside" max(0, m − s_tip) holds the part back:
 *       it engages below s_tip = m = 2 mm and its weight (10 per metre) against a lateral slope of order S²·Σt_i
 *       (≈ 2e-3) leaves the tip at most a few hundredths of a millimetre under it: 1.9 < s_tip ≤ 2.0 mm.
 *   [11] THE RECEIVING ROLE MOVES (`mover` 'receiver'): [1]'s correct stroke moved 0.018 along +u (deep s_root =
 *       −0.002 = s*: nothing to deepen), unrooted (d = u), no root angle. The receiving figure is misplaced: its channel
 *       turned by θ = 6° about the side axis through its pivot Q = O + B·(0, 0.3, 0.2) and then shifted by
 *       e_r = (1, 2, 0.5) cm: o_m = Q + R_θ(O − Q) + B·e_r, u_m = R_θ·u, the sample's pivot Q + B·e_r (the receiving
 *       figure's own). Solved with the tilt axis = side: the fix about that pivot gives o' = R_φ(o_m − p) + p + B·x =
 *       Q + R_φR_θ(O − Q) + B·(e_r + x), u' = R_φR_θ·u; zero error needs u' = u → φ = −θ (u ⊥ side, so any other φ turns
 *       it), then o' = O + B(e_r + x) on the axis and at the depth target → x = −e_r. Expect x = (−1, −2, −0.5) cm
 *       (±0.05 mm), tilt −6° (±0.01°), and the part's samples unchanged by moveSample (only o and u move).
 *   [12] THE AXIS ERROR IS CONTINUOUS in the shaft angle (`axisError`): o = 0, u = +Z, the root joint at (0, 0, −0.05)
 *       (s_root = −0.05), the shaft d = (sin θ, 0, cos θ), c = cos θ, c_min = 0.2. Q = P'_0 + t·d with
 *       t = 0.05·c / max(c², 0.04), so the offset is t·sin θ along +X:
 *         c = 0.5:  t = 0.05/0.5 = 0.1,           sin θ = √0.75 = 0.8660254  → 0.0866025 m (the exact crossing, z = 0)
 *         c = 0.2:  t = 0.05·0.2/0.04 = 0.25,     sin θ = √0.96 = 0.9797959  → 0.2449490 m (both sides of c_min agree:
 *                   c = 0.2 + 1e-9 gives 0.05/c = 0.25 too, within 1e-7)
 *         c = 0.1:  t = 0.05·0.1/0.04 = 0.125,    sin θ = √0.99 = 0.9949874  → 0.1243734 m (the taper)
 *         c = 0:    t = 0 → 0 (the root joint, which lies on the axis); c = −0.3: t = 0 → 0.
 *       The lever is L·|d − u| = 0.1·√(2 − 2c): c = 0.5 → 0.1 m.
 *   [13] THE CLEARANCE (owner 2026-11-22): [2]'s correct stroke unrooted, no tilt/roll axes, no root angle — shift only;
 *       the depth target wants a = 0.018 along u. The mover carries a capsule M (a point, r 0.05) at O + B·(0.3, 0, 0);
 *       another figure a capsule C (r 0.05) at M + 0.11·u: the start depth 0.1 − 0.11 = −0.01 (apart), the allowance
 *       clearAllowM(0) = max(0, 5 mm) = 0.005. A move a along u brings M to 0.11 − a from C: depth a − 0.01, over the
 *       allowance by a − 0.015, at the weight 100: (a − 0.018)² + 100²(a − 0.015)² least at
 *       a = (0.018 + 10⁴·0.015)/(1 + 10⁴) = 150.018/10001 = 0.0150003 m (a move across u only lengthens the distance to
 *       second order and costs the axis error to first, so it stays 0). Expect x = a·(0, −sin 15°, cos 15°) =
 *       (0, −0.38823, 1.44889) cm (±0.05 mm) and the overlap 0.0050003 at the allowance (±0.05 mm).
 *   [14] THE VERDICT, THE NOTES, THE ORDER, THE BUCKETS, BLOCKED (owner rules of 2026-11-23 evening) with hand-built
 *       reports (deep depth / opening offset, mm; the lever 0 and the shallow frame's offset 0, so the axis error = the
 *       opening offset; the shallow tip at 0, so the stroke = the deep depth; the root joint at depth − 60 against the
 *       target 0, so the depth error = |depth − 60|): a clearance row 5.6 mm against the allowance 5 + slack 0.5 →
 *       'overlap' naming C, 5.4 → applied ((50, 10) → (55, 5): axis 10 → 5 and depth error 10 → 5, both 5 mm).
 *       THE HARD CONDITION on the axis (slack 1 mm): (50, 10) → (40, 12) and → (55, 12): axis −2 → 'worse' (the depth
 *       no longer counts). THE MINIMUM GAIN (5 mm): → (40, 9): axis +1, depth −10 → unchanged (not applied, no discard,
 *       notes [no_change]); → (55, 9.5): +0.5 / +5 → applied; → (54, 9.5): +0.5 / +4 → unchanged; → (55, 10.8): −0.8
 *       (within the slack) / +5 → applied; → (40, 5): axis +5, depth −10 → applied with the note 'shallower' 10 mm,
 *       rootPulled false — and true with rendered {3 → −2, pulled 5 mm}. alignGain of (50, 10) → (55, 5) = {axisMm 5,
 *       depthMm 5}. THE SUPPORT (excess over the touch band, mm, before → after, slack 1): 0 → 1.2 'support', 0 → 0.9
 *       applied, 3 → 3.9 applied, 3 → 4.2 'support'; (50, 10) → (50, 10) with 8 → 2: a support correction of 6 ≥ 5 →
 *       applied, note 'support_corrected' 6; 8 → 4 → unchanged. THE RENDERED ROOT (visible root mm, before → after;
 *       never a discard): (50, 10) → (50, 10) with 1.8 → −2.5 → applied (the root came out); 1.8 → 5.4 → unchanged (no
 *       gain, no discard); 12 → 6 (pulled back as far as it went, 6 ≥ 5 nearer) → applied; 12 → 8 → unchanged.
 *       LITTLE DEPTH (20 mm / 20 mm): (50, 10, shallow 40) → (55, 5, shallow 40): stroke 15 → note little_depth
 *       {stroke 15, deep 55}; (15, 5) deep 15 → little_depth; (50, 10) → (55, 5) none. lampOf: 'shallower' alone and
 *       2 mm off → green; 'root_inside' → red; 25 mm → yellow; the limits of green and yellow (LAMP_GREEN / LAMP_YELLOW) on either side. compareCandidates: applied first, then the
 *       deep conditions, the clearance, the smaller axis error, the deeper tip; equal → 0. alignBucket: applied →
 *       improve (even from a shaft 61° off), applied but stuck → blocked, no report → mismatch, not applied with the
 *       shaft 61° before AND after → mismatch, 61° before and 5° after discarded → blocked, not applied without a
 *       discard → unchanged, with capUnmet → blocked. alignBlocked: not applied, posture-limited, a cap hit with the
 *       deep conditions unmet, or stuck.
 *   [18] THE ROOT PULL-BACK IN THE SOLVE (owner 2026-11-23 evening — the visible root a constraint depth yields to):
 *       [13]'s correct stroke unrooted (d = u), shift only. Frame 2 (phase ¼) gets a visible-root lead of 0.07: its tip
 *       at s = 0.065, its joint at −0.055, its visible root at +0.015 (inside); every other frame lead 0. The deep frame
 *       (phase ½, joint −0.02) wants a = +0.018 along u (THE DEPTH TARGET, weight 1); frame 2's visible root at
 *       0.015 + a costs 100·max(0, 0.015 + a + 0.002). Least squares: (a − 0.018)² + 100²(a + 0.017)² →
 *       a = (0.018 − 10⁴·0.017)/(1 + 10⁴) = −169.982/10001 = −0.0169965 m: the bodies move APART, frame 2's visible root
 *       at −1.9965 mm, the deep tip at 100 − 16.9965 = 83.0035 mm. Expect x = a·(0, −sin 15°, cos 15°) =
 *       (0, 0.43990, −1.64174) cm (±0.05 mm). FAILS ON THE OLD CODE (commit a34bc99056937965076b5ebd1452fc3539b8536a, the
 *       visible root held at the deep frame only): a = +0.018, frame 2's visible root at +33 mm.
 *   [16] THE ROLE TURN as rendered (owner 2026-11-23), frame I (side x, up y, forward z): roleTurnDelta(0 → yaw 90°)
 *       = (0, π/2, 0); yaw 90° → 180° = (0, π/2, 0) again (both about up); tilt 10° → 20° = (π/18, 0, 0) about side;
 *       0 → yaw 180° = (0, π, 0) (the half turn, matrixTurn's symmetric branch); roleTurnMatrix(yaw 90°) =
 *       [[0, 0, 1], [0, 1, 0], [−1, 0, 0]] (a turn about +y takes +z to +x).
 *   [17] THE SEEDS: a shaft standing 90° off its axis. Pivot P = (0, 0.9, 0), opening O = (0, 0.9, 0.25), u = +z; the
 *       correct shaft runs base (0, 0.9, 0.2) → tip (0, 0.9, 0.3) along u. Turned by a yaw of −90° about P (x' = −z,
 *       z' = x): base (−0.2, 0.9, 0), tip (−0.3, 0.9, 0). Only a yaw of +90° about P puts both back on the axis line
 *       (x = 0, y = 0.9), every other yaw leaves a lever; no support, so no turn cost. Range 5 cm / 120°. With
 *       `seeds`: yaw 90° (±0.01°), tilt and roll 0 (±0.01°), shift x and y 0 (±0.05 mm). Without them Gauss–Newton
 *       starts on the perpendicular, where the gradient of the yaw vanishes, and keeps yaw 0 (±0.01°) — why the
 *       multi-start exists. alignByPasses (measuring the samples exactly under each state) does the same: yaw 90° with
 *       its default, yaw 0° with `fixed.seeds` false (the page's re-run when a seeded result measured worse).
 *   [19] THE ROOT PULL-BACK's DIRECTION (pullDirection; a standing pair clip, run of 2026-11-24). o = 0, u = +Z; the shaft
 *       d = (sin 30°, 0, cos 30°) = (0.5, 0, 0.8660254), 0.12 long. Deep frame: root (0.05, 0, −0.01), tip = root +
 *       0.12·d (s_tip = 0.0939); shallow frame: the same line 0.06 further back, root (0.02, 0, −0.0619615). The shaft
 *       line crosses the opening plane z = 0 after t = 0.01/0.8660254 = 0.0115470 from the deep root, at x = 0.05 +
 *       0.5·0.0115470 = 0.0557735 → the offset 55.7735 mm at both frames (one line); the lever 0.1·2 sin 15° =
 *       51.7638 mm is smaller, so keyWorstMm = 55.7735. pullDirection = d (±1e-9). The part moved by −0.03·d: the line
 *       is the same line, keyWorstMm 55.7735 (±1e-6 mm). Moved by −0.03·b along the BENT chain's line b = (−0.5, 0,
 *       0.8660254) (it points from the root toward the axis, 60° from d): the root goes to (0.065, 0, −0.0359808), the
 *       line crosses z = 0 after t = 0.0359808/0.8660254 = 0.0415470 at x = 0.065 + 0.5·0.0415470 = 0.0857735 →
 *       85.7735 mm, 30 mm WORSE (= 0.03·sin 60°/cos 30°). No samples → null.
 *   [20] THE PLAIN SOLVE (2026-12-09; solveAlign `reduceOverlap`, wantsPlainSolve, plainSolveStands). Basis I, shift only,
 *       no support. One channel relation, u = +Z, opening O = (0, 0.9, 0.4), a straight part of 0.12 ALONG u, 4 frames
 *       with the tip at s = 0.05, 0.08, 0.118, 0.08 (deep = frame 2, its root at −0.002 = the depth target: nothing to
 *       do along u). The shaft lies on the axis, so a side shift a moves the shaft line's crossing of the opening plane
 *       by a at both key frames (the lever stays 0): the axis error costs 2a². One clearance frame: the mover's sphere
 *       (r 0.03) at (0, 0.9, 0), another figure's sphere (r 0.1) at (0.03, 0.9, 0): depth 0.13 − |0.03 − a|, 100 mm at
 *       the start, the allowance clearAllowM(0.100) = 0.100 (the wall closes a > 0), the excess over T = 40 mm: 60 mm.
 *       WITH the term (w = 0.5): 2a² + (0.5·(0.06 + a))² for a ≤ 0 → 4a + 0.5·(0.06 + a) = 0 → a = −0.03/4.5 =
 *       −6.6667 mm: axis error 6.6667 mm, overlap 93.3333 mm, excess left 53.3333 mm.
 *       PLAIN (`reduceOverlap` false): only 2a² and the wall → a = 0: axis error 0, overlap 100 mm, excess left 60 mm —
 *       not deeper than the start (the wall holds without the term).
 *       The term bought 6.6667 mm of overlap for 6.6667 mm of axis error; the plain solve gives both back.
 *       wantsPlainSolve(buckets, start excess): ['blocked'] with 60 → true; ['improve', 'mismatch'] with 60 → true;
 *       ['improve'] and ['unchanged'] with 60 → false (the term is the standard); ['blocked'] without an excess (the
 *       term is zero inside the wall: allowance max(start, 5 mm) ≤ T) → false. plainSolveStands(with, plain):
 *       ['blocked'] against ['improve'] → true; against ['blocked'], ['mismatch'] or ['unchanged'] → false (a second
 *       result that does not improve changes nothing, whatever its axis error); ['improve', 'blocked'] against
 *       ['improve', 'improve'] → true, against ['improve', 'unchanged'] → false; ['improve'] against ['improve'] → false.
 *       FAILS ON THE OLD CODE (commit ca9348df0419511437d85c53fc55476701b3e185, no `reduceOverlap`): the same call still
 *       reduces — a = −6.6667 mm.
 *   [21] THE SUPPORT FRAMES (2026-12-13; solveAlign `supportFrames`, wantsSupportSolve). [20]'s stroke (basis I, shift
 *       only, u = +Z, O = (0, 0.9, 0.4), a straight part of 0.12 along u, tips at s = 0.05, 0.08, 0.118, 0.08: deep =
 *       frame 2, shallow = frame 0), but the whole shaft 8 mm BELOW the axis (y = 0.892) and no clearance: an up shift b
 *       leaves the opening-plane offset 0.008 − b at both key frames (the lever stays 0): 2·(0.008 − b)². The mover is on
 *       a surface at y = 0 (mode 'surface'); its lowest support point (radius 0) lies per frame at y = 0, 0.006, 0, 0:
 *       gaps 0 / 6 / 0 / 0 mm, the touch band reaches up to SURFACE.floatM = 10 mm.
 *       KEY FRAMES ONLY (the standard): the key frames' gap is b ≤ 10 mm → no support cost → b = 8 mm, axis error 0;
 *       frame 1 then floats at 6 + 8 = 14 mm: excess 4 mm — THE VERDICT (support 0 → 4, slack 1): 'support'.
 *       WITH `supportFrames`: the extreme frames besides the key frames are frame 1 (largest gap) and frame 3 (smallest);
 *       frame 1 costs POSTURE.weight·(b + 0.006 − 0.010) = 300·(b − 0.004) for b > 4 mm, frame 3 nothing below 10 mm:
 *       2·(0.008 − b)² + (300·(b − 0.004))² → −4·(0.008 − b) + 180000·(b − 0.004) = 0 → b = 720.032/180004 =
 *       4.00009 mm: frame 1's excess 0.00009 mm (within the slack), axis error 3.99991 mm.
 *       wantsSupportSolve: ['support'] → true; [null, 'support'] → true; ['overlap'], ['worse'], [null], [] → false.
 *       FAILS ON THE OLD CODE (commit 7e89e6a42e9f4d03116e5a33cbba641a3e9a58cd, no `supportFrames`): the same call
 *       still ends at b = 8 mm.
 *   [15] THE VISIBLE ROOT AND THE DEPTH GATE (owner finding 2026-11-22, a kneeling pair clip). visibleRootDepth: o = 0,
 *       u = +Z, the joint at s = −0.01, the shaft 30° off the axis, lead 0.01, ring 0.02 → −0.01 + 0.01·cos 30° +
 *       0.02·sin 30° = 0.0086603; no lead/ring = the joint, −0.01. depthGate(e, ρ) = clamp((2ρ − e)/ρ, 0, 1):
 *       (10, 15) mm → 1, (22.5, 15) → ½, (30, 15) → 0, (25, none → 15) → ⅓.
 *       (d) [13]'s stroke with lead 0.01 (d = u, so cos θ = 1, sin θ = 0): the VISIBLE root goes to −2 mm, the joint to
 *       −12 mm: a = −0.012 − (−0.02) = 0.008 → x = (0, −0.20706, 0.77274) cm; deep visible root −2, joint −12 mm.
 *       (c) [13]'s stroke 4 cm off sideways (B·side ⊥ u), cap 2 cm: stage A (every gate 0) puts side on −2 cm and keeps
 *       the depth (the start, s_keep = min(−0.02, −0.002) = −0.02), leaving e = 0.02 → gate g = (0.03 − 0.02)/0.015 = ⅔.
 *       Stage B along u (a from the start): g(a − 0.018), (1 − g)(a − 0) and (1 − g)·10·max(0, a): least at
 *       a = g²·0.018/(g² + (1 − g)²·(1 + 10²)) = (4/9·0.018)/(4/9 + 101/9) = 0.072/105 = 0.00068571 → x =
 *       (−2, −0.0177474, 0.0662346) cm (±0.05 mm). Cap 1 cm: e = 0.03 → g = 0, the depth stays: x = (−1, 0, 0) cm, the
 *       deep root joint −20 mm. FAILS ON THE OLD CODE (commit 9d2ece2139b6ba8f3e7b500fca93239592db3276, no gate): the
 *       depth target pulls the root toward −2 mm regardless (forward capped at 1 cm: deeper than −15 mm).
 */
import assert from 'node:assert/strict'
import { mkdtemp, rm, writeFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { execFileSync } from 'node:child_process'

const ROOT = resolve(fileURLToPath(new URL('.', import.meta.url)), '..')
/** The scene-render bundle, or — `oldAt` = a commit — that commit's pairAlign.ts against today's modules (the [10] proof). */
async function loadSR(oldAt = null) {
  const dir = await mkdtemp(join(ROOT, 'scripts/.smoke-pair-align-'))
  try {
    const esbuild = await import(join(ROOT, 'node_modules/esbuild/lib/main.js'))
    const stdin = oldAt
      ? { contents: execFileSync('git', ['show', `${oldAt}:packages/scene-render/src/pairAlign.ts`], { cwd: ROOT, encoding: 'utf8' }),
        resolveDir: join(ROOT, 'packages/scene-render/src'), loader: 'ts' }
      : { contents: "export * from '@anima/scene-render';", resolveDir: ROOT, loader: 'ts' }
    const built = await esbuild.build({
      stdin,
      bundle: true, platform: 'node', format: 'esm', write: false,
      outfile: join(dir, 'sr.mjs'), external: ['three', 'three/*'], logLevel: 'error',
    })
    const file = join(dir, 'sr.mjs')
    await writeFile(file, built.outputFiles[0].text, 'utf8')
    return await import(`file://${file}`)
  } finally {
    await rm(dir, { recursive: true, force: true })
  }
}
const SR = await loadSR()
const near = (a, b, eps, msg) => assert.ok(Math.abs(a - b) <= eps, `${msg}: ${a} vs ${b}`)
let n = 0
const ok = (m) => { n++; console.log(`  PASS  ${m}`) }
const D2R = Math.PI / 180
const add = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]], sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
const mul = (a, k) => [a[0] * k, a[1] * k, a[2] * k]
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
const yaw = 30 * D2R
const B = [Math.cos(yaw), 0, Math.sin(yaw), 0, 1, 0, -Math.sin(yaw), 0, Math.cos(yaw)]
const col = (j) => [B[j], B[3 + j], B[6 + j]]
const side = col(0), up = col(1), fwd = col(2)
const Bv = (v) => add(add(mul(side, v[0]), mul(up, v[1])), mul(fwd, v[2]))
const s15 = Math.sin(15 * D2R), c15 = Math.cos(15 * D2R)
const U = Bv([0, -s15, c15])
const O1 = [0, 0.9, 0.4], O2 = add(O1, Bv([0.08, 0.05, 0]))
const body = { side, up }
const cap = SR.alignCap()
const conj = (q) => [-q[0], -q[1], -q[2], q[3]]
const L = 0.12
const sOf = (ph) => 0.03 + 0.035 * (1 - Math.cos(2 * Math.PI * ph))
/** The stroke: correct root angle aStar, rendered with aShown (realised share g), misplaced by e, moved along u. */
const stroke = ({ O = O1, aStar = { pitchDeg: 12, yawDeg: -5 }, aShown = aStar, g = 1, e = [0, 0, 0], along = 0, rooted = true } = {}) => {
  const d0 = rooted ? SR.quatRotate(conj(SR.rootTurnQuat(body, aStar)), U) : U
  const shown = { pitchDeg: g * aShown.pitchDeg, yawDeg: g * aShown.yawDeg }
  const d = rooted ? SR.quatRotate(SR.rootTurnQuat(body, shown), d0) : U
  return Array.from({ length: 8 }, (_, k) => {
    const ph = k / 8, s = sOf(ph) + along
    const p0 = add(add(O, mul(U, s - L)), Bv(e))
    const chain = Array.from({ length: 5 }, (_, j) => add(p0, mul(d, 0.03 * j)))
    return { tip: chain[4], base: chain[0], chain, o: O, u: U, pivot: add(p0, Bv([0, 0.1, -0.1])), raised: 1, channel: true,
      body, depthM: 0.15, tipRadiusM: 0.015, phase: ph }
  })
}
const problem = (relations, root, extra = {}) => ({ relations, basis: B, axes: [side, fwd], cap, root, ...extra })
const after = (samples, sol, from) => samples.map((s) => SR.moveSample(s, sol.fix, from, sol.root))
const e1 = [0.02, 0.03 * c15, 0.03 * s15]
const AM = { pitchDeg: 4, yawDeg: 3 }

{ // [1]
  const meas = stroke({ aShown: AM, e: e1 })
  const sol = SR.solveAlign(problem([{ samples: meas, rooted: true }], AM))
  const want1 = add(mul(e1, -1), mul([0, -s15, c15], 0.018))
  const dx = Math.hypot(...sub(sol.x, want1))
  assert.ok(dx < 1e-3, `[1] x off by ${dx}`)
  near(sol.root.pitchDeg, 12, 0.2, '[1] pitch'); near(sol.root.yawDeg, -5, 0.2, '[1] yaw')
  near(sol.deg[0], 0, 0.2, '[1] tilt'); near(sol.deg[1], 0, 0.2, '[1] roll')
  assert.deepEqual(sol.hits, [])
  const rep = SR.keyReport(after(meas, sol, AM))
  for (const r of [rep.deep, rep.shallow]) {
    assert.ok(r.rootOffMm < 0.1 && r.tipOffMm < 0.1, `[1] off axis ${r.rootOffMm} / ${r.tipOffMm}`)
    assert.ok(r.shaftDeg < 0.05, `[1] shaft ${r.shaftDeg}`)
  }
  near(rep.deep.rootDepthMm, -2, 0.05, '[1] deep root'); near(rep.deep.depthMm, 118, 0.05, '[1] deep tip')
  assert.equal(rep.deep.index, 4); assert.equal(rep.shallow.index, 0)
  assert.equal(SR.keyLamp(rep, sol.hits, true), 'green')
  ok(`[1] recovery: x error ${(dx * 1000).toFixed(4)} mm, root ${sol.root.pitchDeg.toFixed(4)}° / ${sol.root.yawDeg.toFixed(4)}°, tilt/roll ${sol.deg.map((v) => v.toFixed(4)).join(' / ')}°`)
  const meas2 = stroke({ O: O2, e: e1, rooted: false })
  const two = SR.solveAlign(problem([{ samples: meas, rooted: true }, { samples: meas2 }], AM))
  const dx2 = Math.hypot(...sub(two.x, want1))
  assert.ok(dx2 < 1e-3, `[1] two relations x off by ${dx2}`)
  near(two.root.pitchDeg, 12, 0.2, '[1] two pitch'); near(two.root.yawDeg, -5, 0.2, '[1] two yaw')
  ok(`[1] two relations: x error ${(dx2 * 1000).toFixed(4)} mm, root ${two.root.pitchDeg.toFixed(4)}° / ${two.root.yawDeg.toFixed(4)}°`)
}
{ // [2]
  const A = { pitchDeg: 12, yawDeg: -5 }
  const meas = stroke()
  const sol = SR.solveAlign(problem([{ samples: meas, rooted: true }], A))
  ;[0, -0.018 * s15, 0.018 * c15].forEach((v, i) => near(sol.x[i], v, 5e-5, `[2] x[${i}]`))
  assert.ok(Math.abs(sol.root.pitchDeg - 12) < 0.01 && Math.abs(sol.root.yawDeg + 5) < 0.01, '[2] root')
  assert.ok(sol.deg.every((v) => Math.abs(v) < 0.01), '[2] tilt/roll')
  near(SR.keyReport(after(meas, sol, A)).deep.rootDepthMm, -2, 0.05, '[2] deep root')
  ok(`[2] a correct line, shallow stroke goes to full depth: x = ${sol.x.map((v) => (v * 100).toFixed(4)).join(' / ')} cm`)
}
{ // [3]
  const A = { pitchDeg: 12, yawDeg: -5 }
  const meas = stroke({ along: 0.03 })
  const before = SR.keyReport(meas)
  assert.equal(before.deep.rootOutside, false)
  const sol = SR.solveAlign(problem([{ samples: meas, rooted: true }], A))
  ;[0, 0.012 * s15, -0.012 * c15].forEach((v, i) => near(sol.x[i], v, 5e-5, `[3] x[${i}]`))
  const rep = SR.keyReport(after(meas, sol, A))
  near(rep.deep.rootDepthMm, -2, 0.05, '[3] root depth'); near(rep.deep.depthMm, 118, 0.05, '[3] tip depth')
  assert.equal(rep.deep.rootOutside, true)
  assert.equal(SR.keyLamp(rep, sol.hits, true), 'green')
  ok(`[3] root inside pushed out: x = ${sol.x.map((v) => (v * 100).toFixed(4)).join(' / ')} cm, root at ${rep.deep.rootDepthMm.toFixed(3)} mm`)
}
{ // [4]
  const meas = stroke({ aShown: AM, e: [0.1, 0, 0] })
  const sol = SR.solveAlign(problem([{ samples: meas, rooted: true }], AM))
  assert.ok(sol.hits.includes('side'), `[4] hits ${sol.hits}`); near(sol.x[0], -0.08, 1e-9, '[4] side on its cap')
  assert.notEqual(SR.keyLamp(SR.keyReport(after(meas, sol, AM)), sol.hits, true), 'green')
  assert.ok(SR.keyReasons(SR.keyReport(after(meas, sol, AM)), sol.hits, true).includes('caps'), '[4] reason caps')
  const aStar = { pitchDeg: 12, yawDeg: -35 }, a0 = { pitchDeg: 12, yawDeg: 0 }
  const m2 = stroke({ aStar, aShown: a0 })
  const s2 = SR.solveAlign(problem([{ samples: m2, rooted: true }], a0))
  assert.ok(s2.hits.includes('yaw'), `[4] hits ${s2.hits}`); near(s2.root.yawDeg, -30, 1e-9, '[4] yaw on its range')
  assert.notEqual(SR.keyLamp(SR.keyReport(after(m2, s2, a0)), s2.hits, true), 'green')
  ok(`[4] caps hit → never green and named: [${sol.hits}] and [${s2.hits}]`)
}
{ // [5]
  const g = 0.85, aStar = { pitchDeg: 12, yawDeg: -5 }
  const measure = (st) => ({ relations: [{ samples: stroke({ aStar, aShown: st.root, g, e: mul(e1, 1).map((v, i) => v + st.x[i]) }), rooted: true }], basis: B })
  const run = SR.alignByPasses(measure, { axes: [side, fwd], cap }, { x: [0, 0, 0], deg: [0, 0], root: AM })
  assert.ok(run.converged, 'converged'); assert.ok(run.trace.length <= SR.ALIGN_PASSES, 'passes')
  near(g * run.state.root.pitchDeg, 12, 0.02, '[5] realised pitch'); near(g * run.state.root.yawDeg, -5, 0.02, '[5] realised yaw')
  for (let k = 2; k < run.trace.length; k++) assert.ok(run.trace[k].rootDeg <= 0.2 * run.trace[k - 1].rootDeg + 2e-3, `[5] shrink ${k}`)
  const rep = SR.keyReport(run.last.relations[0].samples)
  assert.equal(SR.keyLamp(rep, run.sol.hits, true), 'green')
  ok(`[5] passes converge: root steps ${run.trace.map((t) => t.rootDeg.toFixed(4)).join(' → ')}°, shift steps ${run.trace.map((t) => t.shiftMm.toFixed(3)).join(' → ')} mm`)
}
{ // [6]
  const A = { pitchDeg: 12, yawDeg: -5 }
  const sol = SR.solveAlign(problem([{ samples: stroke(), rooted: true }], A, { axes: [], join: { deltaM: Bv([0.01, 0, 0]) } }))
  near(sol.x[0], 0.0054831, 2e-5, '[6] join side')
  ok(`[6] the join to the base end pose: side ${(sol.x[0] * 1000).toFixed(4)} mm`)
}
{ // [7]
  const F = [0, 0, 1, 0, 1, 0, -1, 0, 0]
  const rv = SR.relativeOf(F, [1, 0.1, 3], [1, 0, 2])
  ;[-1, 0.1, 0].forEach((v, i) => near(rv[i], v, 1e-12, '[7] rel'))
  SR.joinDelta(F, rv, [1, 0.1, 3], [1, 0, 2]).forEach((v) => near(v, 0, 1e-12, '[7] join 0'))
  const j = SR.joinDelta(F, rv, [1, 0.1, 2.5], [1, 0, 2]); [0, 0, 0.5].forEach((v, i) => near(j[i], v, 1e-12, '[7] join'))
  ok('[7] relativeOf / joinDelta')
}
{ // [8]
  const m = SR.alignMovers([{ e: 1, r: 0 }, { e: 2, r: 0 }, { e: 1, r: 3 }])
  assert.deepEqual([...m.keys()].sort(), [1, 2]); assert.equal(m.get(1).length, 2)
  ok('[8] only the figures with the attached part move')
}
{ // [9]
  const k = SR.keyFrames([0.05, 0.02, 0.09, 0.02, 0.09].map((s) => ({ tip: [0, 0, s], o: [0, 0, 0], u: [0, 0, 1] })))
  assert.deepEqual(k, { deep: 2, shallow: 1 })
  const c4 = SR.alignCap(4)
  near(c4.sideM, 0.04, 1e-12, '[9] side'); near(c4.upM, 0.04, 1e-12, '[9] up'); near(c4.forwardM, 0.04, 1e-12, '[9] fwd')
  ok('[9] key frames and the cap of a 4 cm range')
}
{ // [10]
  const C = Math.cos(4 * D2R), S = Math.sin(4 * D2R)
  const X = [0, 0.9, 0.2], m = [0, 0, 1]
  const I = [1, 0, 0, 0, 1, 0, 0, 0, 1]
  const frame = (u, t, phase) => {
    const o = add(X, mul(u, 0.2)), root = add(X, mul(m, t)), tip = add(X, mul(m, t + 0.107))
    const chain = Array.from({ length: 5 }, (_, j) => add(root, mul(m, 0.107 * j / 4)))
    return { tip, base: root, chain, o, u, pivot: add(root, [0, 0.1, -0.1]), raised: 1, channel: true,
      depthM: 0.15, tipRadiusM: 0.015, phase }
  }
  const samples = [frame([0, S, C], 0.127, 0.5), frame([0, -S, C], 0.057, 0)]
  const prob = { relations: [{ samples }], basis: I, axes: [], cap, root: null }
  const before = SR.keyReport(samples)
  near(before.deep.depthMm, 33.430, 0.01, '[10] measured deep tip'); near(before.deep.rootDepthMm, -73.309, 0.01, '[10] measured deep root')
  const sol = SR.solveAlign(prob)
  ;[0, 0, 0.198 / C - 0.127].forEach((v, i) => near(sol.x[i], v, 5e-5, `[10] x[${i}]`))
  assert.deepEqual(sol.hits, [])
  const rep = SR.keyReport(samples.map((s) => SR.moveSample(s, sol.fix)))
  near(rep.deep.rootDepthMm, -2, 0.05, '[10] deep root'); near(rep.deep.depthMm, -2 + 107 * C, 0.05, '[10] deep tip')
  for (const r of [rep.deep, rep.shallow]) {
    near(r.openOffMm, 200 * S / C, 0.01, '[10] opening offset'); near(r.leverMm, 200 * Math.sin(2 * D2R), 0.01, '[10] lever')
  }
  assert.ok(rep.deep.tipInside && rep.deep.rootOutside && !rep.deep.pastBottom, '[10] step 1')
  near(rep.loop.shaftDegMed, 4, 1e-3, '[10] median angle'); near(rep.loop.openOffMedMm, 200 * S / C, 0.01, '[10] median offset')
  assert.deepEqual(SR.keyReasons(rep, sol.hits, true, before), [])
  assert.equal(SR.keyLamp(rep, sol.hits, true, before), 'green')
  ok(`[10] axes 8° apart: full depth, tip ${rep.deep.depthMm.toFixed(3)} mm, root ${rep.deep.rootDepthMm.toFixed(3)} mm, opening offset ${rep.deep.openOffMm.toFixed(3)} mm`)
  const OLD = await loadSR('99a32b3f3a82b83faf8357d2c59058131bbb259e')
  const old = OLD.solveAlign(prob)
  const oldTip = OLD.keyReport(samples.map((s) => OLD.moveSample(s, old.fix))).deep.depthMm
  assert.ok(oldTip > 1.9 && oldTip <= 2.0, `[10] old deep tip ${oldTip}`)
  ok(`[10] fails on 99a32b3f: the old solve leaves the deep tip at ${oldTip.toFixed(3)} mm`)
}
{ // [11]
  const th = 6 * D2R
  const R6 = SR.turnMatrix(mul(side, th))
  const mv = (M, v) => [M[0] * v[0] + M[1] * v[1] + M[2] * v[2], M[3] * v[0] + M[4] * v[1] + M[5] * v[2], M[6] * v[0] + M[7] * v[1] + M[8] * v[2]]
  const Q = add(O1, Bv([0, 0.3, 0.2])), er = [0.01, 0.02, 0.005]
  const meas = stroke({ along: 0.018, rooted: false }).map((s) => ({ ...s, mover: 'receiver',
    o: add(add(Q, mv(R6, sub(s.o, Q))), Bv(er)), u: mv(R6, s.u), pivot: add(Q, Bv(er)) }))
  const sol = SR.solveAlign({ relations: [{ samples: meas }], basis: B, axes: [side], cap, root: null })
  er.forEach((v, i) => near(sol.x[i], -v, 5e-5, `[11] x[${i}]`))
  near(sol.deg[0], -6, 0.01, '[11] tilt')
  const moved = SR.moveSample(meas[3], sol.fix)
  assert.deepEqual(moved.chain, meas[3].chain); assert.deepEqual(moved.tip, meas[3].tip)
  near(Math.hypot(...sub(moved.o, O1)), 0, 1e-4, '[11] opening back'); near(dot(moved.u, U), 1, 1e-8, '[11] axis back')
  ok(`[11] the receiving role moves: x = ${sol.x.map((v) => (v * 100).toFixed(4)).join(' / ')} cm, tilt ${sol.deg[0].toFixed(4)}°`)
}
{ // [12]
  const at = (c) => { const sn = Math.sqrt(1 - c * c); return SR.axisError({ o: [0, 0, 0], u: [0, 0, 1], tip: [0.12 * sn, 0, -0.05 + 0.12 * c] }, [0, 0, -0.05]) }
  const cases = [[0.5, 0.0866025], [0.2, 0.2449490], [0.2 + 1e-9, 0.2449490], [0.1, 0.1243734], [0, 0], [-0.3, 0]]
  for (const [c, want] of cases) {
    const e = at(c)
    near(e.offset[0], want, 2e-7, `[12] offset at c = ${c}`); near(e.offset[1], 0, 1e-12, '[12] y'); near(e.offset[2], 0, 1e-12, '[12] z')
  }
  near(Math.hypot(...at(0.5).lever), 0.1, 1e-9, '[12] lever')
  ok('[12] the opening-plane offset is continuous: 86.603 / 244.949 / 244.949 / 124.373 / 0 / 0 mm')
}
{ // [13]
  const meas = stroke({ rooted: false })
  const PM = add(O1, Bv([0.3, 0, 0])), PC = add(PM, mul(U, 0.11))
  const clear = [{ pivot: meas[0].pivot, mover: [{ id: 'm', a: PM, b: PM, r: 0.05 }],
    others: [{ name: 'C', allowM: SR.clearAllowM(0), caps: [{ id: 'c', a: PC, b: PC, r: 0.05 }] }] }]
  near(SR.clearAllowM(0), 0.005, 1e-12, '[13] allowance floor'); near(SR.clearAllowM(0.02), 0.02, 1e-12, '[13] allowance = start')
  const sol = SR.solveAlign({ relations: [{ samples: meas }], basis: B, axes: [], cap, root: null, clear })
  const a = 150.018 / 10001
  ;[0, -a * s15, a * c15].forEach((v, i) => near(sol.x[i], v, 5e-5, `[13] x[${i}]`))
  const moved = add(PM, sol.fix.shift)
  near(0.1 - Math.hypot(...sub(PC, moved)), 0.005, 5e-5, '[13] overlap at the allowance')
  ok(`[13] the clearance holds the move at the allowance: x = ${sol.x.map((v) => (v * 100).toFixed(4)).join(' / ')} cm (a = ${(a * 1000).toFixed(4)} mm)`)
}
{ // [14]
  const rep = (depth, open, shaft = 5, shallow = 0) => ({ deep: { depthMm: depth, openOffMm: open, leverMm: 0, pastBottom: false, shaftDeg: shaft,
    rootOutside: true, tipInside: true, rootDepthMm: depth - 60, rootTargetMm: 0 }, shallow: { openOffMm: 0, leverMm: 0, depthMm: shallow },
    loop: { shaftDegMed: shaft, openOffMedMm: open, lineOffMedMm: open, cone: null } })
  const row = (afterM) => [{ name: 'C', startM: 0.002, allowM: 0.005, afterM, worst: 'm ↔ c' }]
  let v = SR.alignVerdict(rep(50, 10), rep(55, 5), true, row(0.0056))
  assert.equal(v.why, 'overlap'); assert.equal(v.collide.name, 'C'); assert.equal(v.applied, false)
  assert.equal(SR.alignVerdict(rep(50, 10), rep(55, 5), true, row(0.0054)).applied, true)
  assert.equal(SR.alignVerdict(rep(50, 10), rep(40, 12), true, []).why, 'worse')
  assert.equal(SR.alignVerdict(rep(50, 10), rep(55, 12), true, []).why, 'worse')
  const un = (x) => { assert.equal(x.applied, false); assert.equal(x.why, null); assert.equal(x.unchanged, true)
    assert.ok(x.notes.some((q) => q.code === 'no_change')) }
  un(SR.alignVerdict(rep(50, 10), rep(40, 9), true, []))
  assert.equal(SR.alignVerdict(rep(50, 10), rep(55, 9.5), true, []).applied, true)
  un(SR.alignVerdict(rep(50, 10), rep(54, 9.5), true, []))
  assert.equal(SR.alignVerdict(rep(50, 10), rep(55, 10.8), true, []).applied, true)
  v = SR.alignVerdict(rep(50, 10), rep(40, 5), true, [])
  assert.equal(v.applied, true); assert.deepEqual(v.notes, [{ code: 'shallower', mm: 10, rootPulled: false }])
  v = SR.alignVerdict(rep(50, 10), rep(40, 5), true, [], { beforeMm: 3, afterMm: -2, pulledMm: 5 })
  assert.deepEqual(v.notes, [{ code: 'shallower', mm: 10, rootPulled: true }])
  const gn = SR.alignGain(rep(50, 10), rep(55, 5), true)
  near(gn.axisMm, 5, 1e-12, '[14] gain axis'); near(gn.depthMm, 5, 1e-12, '[14] gain depth')
  assert.equal(SR.alignVerdict(rep(50, 10), rep(55, 5), true, [], null, { beforeMm: 0, afterMm: 1.2 }).why, 'support')
  assert.equal(SR.alignVerdict(rep(50, 10), rep(55, 5), true, [], null, { beforeMm: 0, afterMm: 0.9 }).applied, true)
  assert.equal(SR.alignVerdict(rep(50, 10), rep(55, 5), true, [], null, { beforeMm: 3, afterMm: 3.9 }).applied, true)
  assert.equal(SR.alignVerdict(rep(50, 10), rep(55, 5), true, [], null, { beforeMm: 3, afterMm: 4.2 }).why, 'support')
  v = SR.alignVerdict(rep(50, 10), rep(50, 10), true, [], null, { beforeMm: 8, afterMm: 2 })
  assert.equal(v.applied, true); assert.deepEqual(v.notes, [{ code: 'support_corrected', mm: 6 }])
  un(SR.alignVerdict(rep(50, 10), rep(50, 10), true, [], null, { beforeMm: 8, afterMm: 4 }))
  const same = (r) => SR.alignVerdict(rep(50, 10), rep(50, 10), true, [], r)
  assert.equal(same({ beforeMm: 1.8, afterMm: -2.5 }).applied, true)
  un(same({ beforeMm: 1.8, afterMm: 5.4 }))
  assert.equal(same({ beforeMm: 12, afterMm: 6 }).applied, true)
  un(same({ beforeMm: 12, afterMm: 8 }))
  v = SR.alignVerdict(rep(50, 10, 5, 40), rep(55, 5, 5, 40), true, [])
  assert.deepEqual(v.notes, [{ code: 'little_depth', strokeMm: 15, deepMm: 55 }])
  assert.equal(SR.alignVerdict(rep(50, 10), rep(15, 5), true, []).notes.find((q) => q.code === 'little_depth')?.deepMm, 15)
  assert.deepEqual(SR.alignVerdict(rep(50, 10), rep(55, 5), true, []).notes, [])
  const lr = rep(50, 2)
  assert.equal(SR.lampOf(lr, ['shallower'], true), 'green'); assert.equal(SR.lampOf(lr, ['root_inside'], true), 'red')
  assert.equal(SR.lampOf(rep(50, 25), ['off_axis'], true), 'yellow')
  // the limits themselves: 10°/20 mm green, 10.1° or 20.1 mm yellow, 25°/40 mm yellow, 25.1° or 40.1 mm red; a cap: yellow
  const lamp = (off, deg, why = []) => SR.lampOf(rep(50, off, deg), why, true)
  assert.deepEqual([lamp(20, 10), lamp(20, 10.1), lamp(20.1, 10), lamp(40, 25), lamp(40, 25.1), lamp(40.1, 25), lamp(20, 10, ['caps'])],
    ['green', 'yellow', 'yellow', 'yellow', 'red', 'red', 'yellow'])
  const med = rep(50, 5, 10); med.loop.shaftDegMed = 15.1
  assert.equal(SR.lampOf(med, [], true), 'yellow')
  const c = (o) => ({ applied: true, deepOk: true, clearOk: true, axisMm: 5, depthMm: 50, ...o })
  assert.ok(SR.compareCandidates(c({}), c({ applied: false, axisMm: 0 })) < 0, '[14] applied first')
  assert.ok(SR.compareCandidates(c({ deepOk: false, axisMm: 0 }), c({})) > 0, '[14] deep conditions')
  assert.ok(SR.compareCandidates(c({ clearOk: false, axisMm: 0 }), c({})) > 0, '[14] clearance')
  assert.ok(SR.compareCandidates(c({ axisMm: 4 }), c({ depthMm: 90 })) < 0, '[14] axis error')
  assert.ok(SR.compareCandidates(c({ depthMm: 60 }), c({})) < 0, '[14] deeper'); assert.equal(SR.compareCandidates(c({}), c({})), 0)
  const yes = { applied: true, why: null }, no = { applied: false, why: null }
  assert.equal(SR.alignBucket(rep(50, 10, 61), rep(55, 5), true, yes), 'improve')
  assert.equal(SR.alignBucket(rep(50, 10), rep(55, 5), true, yes, { stuck: true }), 'blocked')
  assert.equal(SR.alignBucket(null, rep(55, 5), true, yes), 'mismatch')
  assert.equal(SR.alignBucket(rep(50, 10, 61), rep(55, 5, 61), true, no), 'mismatch')
  assert.equal(SR.alignBucket(rep(50, 10, 61), rep(55, 5, 5), true, { applied: false, why: 'overlap' }), 'blocked')
  assert.equal(SR.alignBucket(rep(50, 10), rep(55, 5), true, no), 'unchanged')
  assert.equal(SR.alignBucket(rep(50, 10), rep(55, 5), true, no, { capUnmet: true }), 'blocked')
  const bl = (o) => SR.alignBlocked({ applied: true, postureLimited: false, hits: [], deepOk: true, ...o })
  assert.equal(bl({}), false); assert.equal(bl({ applied: false }), true); assert.equal(bl({ postureLimited: true }), true)
  assert.equal(bl({ hits: ['side'] }), false); assert.equal(bl({ hits: ['side'], deepOk: false }), true)
  assert.equal(bl({ stuck: true }), true)
  ok('[14] the verdict, the notes, the candidates\' order, the buckets and "blocked"')
}
{ // [16]
  const I = [1, 0, 0, 0, 1, 0, 0, 0, 1]
  const vnear = (a, b, msg) => a.forEach((v, i) => near(v, b[i], 1e-12, `${msg}[${i}]`))
  vnear(SR.roleTurnDelta([0, 0, 0], [0, 0, 90], I), [0, Math.PI / 2, 0], '[16] 0 → yaw 90')
  vnear(SR.roleTurnDelta([0, 0, 90], [0, 0, 180], I), [0, Math.PI / 2, 0], '[16] yaw 90 → 180')
  vnear(SR.roleTurnDelta([10, 0, 0], [20, 0, 0], I), [Math.PI / 18, 0, 0], '[16] tilt 10 → 20')
  vnear(SR.roleTurnDelta([0, 0, 0], [0, 0, 180], I), [0, Math.PI, 0], '[16] half turn')
  vnear(SR.roleTurnMatrix([0, 0, 90], I), [0, 0, 1, 0, 1, 0, -1, 0, 0], '[16] matrix')
  ok('[16] the role turn as rendered: yaw, tilt, the half turn')
}
{ // [17]
  const I = [1, 0, 0, 0, 1, 0, 0, 0, 1]
  const S = Array.from({ length: 6 }, () => ({ tip: [-0.3, 0.9, 0], base: [-0.2, 0.9, 0], o: [0, 0.9, 0.25], u: [0, 0, 1], pivot: [0, 0.9, 0] }))
  const prob = (seeds) => ({ relations: [{ samples: S }], basis: I, cap: SR.alignCap(5, 120), turn: { frame: I, offsetDeg: [0, 0, 0] }, seeds })
  const s = SR.solveAlign(prob(true))
  near(s.deg[2], 90, 0.01, '[17] yaw'); near(s.deg[0], 0, 0.01, '[17] tilt'); near(s.deg[1], 0, 0.01, '[17] roll')
  near(s.x[0], 0, 5e-5, '[17] x'); near(s.x[1], 0, 5e-5, '[17] y')
  const n = SR.solveAlign(prob(false))
  near(n.deg[2], 0, 0.01, '[17] no seeds: yaw')
  // alignByPasses: the measurement at a state is the samples under that state's shift and turn (exact, so the passes
  // agree with the model); seeds on its first pass unless `fixed.seeds` is false
  const measure = (st) => ({ basis: I, relations: [{ samples: S.map((q) => SR.moveSample(q, { shift: st.x, turn: SR.roleTurnDelta([0, 0, 0], st.deg, I) })) }] })
  const fixed = (seeds) => ({ cap: SR.alignCap(5, 120), turn: { frame: I, offsetDeg: [0, 0, 0] }, ...(seeds === undefined ? {} : { seeds }) })
  const st0 = { x: [0, 0, 0], deg: [0, 0, 0], root: null }
  near(SR.alignByPasses(measure, fixed(), st0).state.deg[2], 90, 0.01, '[17] passes with seeds: yaw')
  near(SR.alignByPasses(measure, fixed(false), st0).state.deg[2], 0, 0.01, '[17] passes, seeds false: yaw')
  ok(`[17] the seeds turn a perpendicular shaft round: yaw ${s.deg[2].toFixed(4)}° (without seeds ${n.deg[2].toFixed(4)}°, side ${(n.x[0] * 100).toFixed(2)} cm)`)
}
{ // [15]
  const th = 30 * D2R, P = [0, 0, -0.01], T = add(P, mul([Math.sin(th), 0, Math.cos(th)], 0.1))
  near(SR.visibleRootDepth({ o: [0, 0, 0], u: [0, 0, 1], tip: T, rootLeadM: 0.01, rootRingM: 0.02 }, P), 0.0086603, 1e-7, '[15] visible root')
  near(SR.visibleRootDepth({ o: [0, 0, 0], u: [0, 0, 1], tip: T }, P), -0.01, 1e-12, '[15] no lead = the joint')
  near(SR.depthGate(0.01, 0.015), 1, 1e-12, '[15] gate 1'); near(SR.depthGate(0.0225, 0.015), 0.5, 1e-12, '[15] gate ½')
  near(SR.depthGate(0.03, 0.015), 0, 1e-12, '[15] gate 0'); near(SR.depthGate(0.025, 0), 1 / 3, 1e-12, '[15] default radius')
  // (d) the visible root 10 mm beyond the joint (d = u): the joint's target is −12 mm → a = 0.008 along u
  const vis = stroke({ rooted: false }).map((s) => ({ ...s, rootLeadM: 0.01, rootRingM: 0.02 }))
  const sv = SR.solveAlign({ relations: [{ samples: vis }], basis: B, axes: [], cap, root: null })
  ;[0, -0.008 * s15, 0.008 * c15].forEach((v, i) => near(sv.x[i], v, 5e-5, `[15] visible x[${i}]`))
  const rv = SR.keyReport(vis.map((s) => SR.moveSample(s, sv.fix)))
  near(rv.deep.visRootMm, -2, 0.05, '[15] visible root at −2 mm'); near(rv.deep.rootDepthMm, -12, 0.05, '[15] joint at −12 mm')
  // (c) the shaft 4 cm off the opening sideways, the cap 2 cm: stage A leaves 2 cm → gate ⅔
  const off = stroke({ rooted: false, e: [0.04, 0, 0] })
  const s2 = SR.solveAlign({ relations: [{ samples: off }], basis: B, axes: [], cap: SR.alignCap(2), root: null })
  const a2 = 0.072 / 105
  ;[-0.02, -a2 * s15, a2 * c15].forEach((v, i) => near(s2.x[i], v, 5e-5, `[15] gate ⅔ x[${i}]`))
  // cap 1 cm: 3 cm left → gate 0, the root keeps its start depth (−20 mm)
  const s1 = SR.solveAlign({ relations: [{ samples: off }], basis: B, axes: [], cap: SR.alignCap(1), root: null })
  ;[-0.01, 0, 0].forEach((v, i) => near(s1.x[i], v, 5e-5, `[15] gate 0 x[${i}]`))
  const r1 = SR.keyReport(off.map((s) => SR.moveSample(s, s1.fix)))
  near(r1.deep.rootDepthMm, -20, 0.05, '[15] gate 0 keeps the depth')
  ok(`[15] visible root and depth gate: x = ${sv.x.map((v) => (v * 100).toFixed(4)).join(' / ')} cm; gate ⅔ along u ${(a2 * 1000).toFixed(4)} mm; gate 0 root ${r1.deep.rootDepthMm.toFixed(3)} mm`)
  const OLD = await loadSR('9d2ece2139b6ba8f3e7b500fca93239592db3276')
  const o1 = OLD.solveAlign({ relations: [{ samples: off }], basis: B, axes: [], cap: OLD.alignCap(1), root: null })
  const or1 = OLD.keyReport(off.map((s) => OLD.moveSample(s, o1.fix)))
  assert.ok(or1.deep.rootDepthMm > -15, `[15] old root ${or1.deep.rootDepthMm}`)
  ok(`[15] fails on 9d2ece21: the old solve takes the root of a shaft 3 cm off the opening to ${or1.deep.rootDepthMm.toFixed(3)} mm`)
}
{ // [18]
  const meas = stroke({ rooted: false }).map((s, k) => (k === 2 ? { ...s, rootLeadM: 0.07 } : s))
  near(SR.visibleRootDepth(meas[2], meas[2].base), 0.015, 1e-9, '[18] frame 2 visible root at the start')
  const sol = SR.solveAlign({ relations: [{ samples: meas }], basis: B, axes: [], cap, root: null })
  const a = -169.982 / 10001
  ;[0, -a * s15, a * c15].forEach((v, i) => near(sol.x[i], v, 5e-5, `[18] x[${i}]`))
  const moved = after(meas, sol, null)
  near(SR.visibleRootDepth(moved[2], moved[2].base) * 1000, -1.9965, 0.05, '[18] frame 2 visible root after')
  near(SR.keyReport(moved).deep.depthMm, 83.0035, 0.05, '[18] the deep tip yields')
  ok(`[18] the visible root holds every frame: x = ${sol.x.map((v) => (v * 100).toFixed(4)).join(' / ')} cm, frame 2 at ${(SR.visibleRootDepth(moved[2], moved[2].base) * 1000).toFixed(3)} mm`)
  const OLD = await loadSR('a34bc99056937965076b5ebd1452fc3539b8536a')
  const os = OLD.solveAlign({ relations: [{ samples: meas }], basis: B, axes: [], cap: OLD.alignCap(), root: null })
  const om = meas.map((s) => OLD.moveSample(s, os.fix, null, os.root))
  const ov = OLD.visibleRootDepth(om[2], om[2].base) * 1000
  assert.ok(ov > 30, `[18] old frame 2 visible root ${ov}`)
  ok(`[18] fails on a34bc990: the old solve leaves frame 2's visible root at ${ov.toFixed(3)} mm`)
}
{ // [19]
  const c30 = Math.cos(30 * D2R), d = [0.5, 0, c30], b = [-0.5, 0, c30]
  const frame = (root, ph) => { const chain = [0, 1, 2, 3, 4].map((j) => add(root, mul(d, 0.03 * j)))
    return { tip: chain[4], base: chain[0], chain, o: [0, 0, 0], u: [0, 0, 1], pivot: add(root, [0, 0.1, -0.1]), raised: 1, channel: true, phase: ph } }
  const smp = [frame([0.02, 0, -0.01 - 0.06 * c30], 0), frame([0.05, 0, -0.01], 0.5)]
  near(SR.keyWorstMm(SR.keyReport(smp), true), 55.7735, 1e-3, '[19] the start offset')
  const pd = SR.pullDirection(smp)
  pd.forEach((v, i) => near(v, d[i], 1e-9, `[19] pullDirection[${i}]`))
  const mv = (dir) => SR.keyWorstMm(SR.keyReport(smp.map((s) => SR.moveSample(s, { shift: mul(dir, -0.03), turn: [0, 0, 0] }))), true)
  near(mv(pd), 55.7735, 1e-3, '[19] along the rigid shaft the offset stays')
  near(mv(pd) - SR.keyWorstMm(SR.keyReport(smp), true), 0, 1e-6, '[19] exactly')
  near(mv(b), 85.7735, 1e-3, '[19] along the bent chain it grows by 30 mm')
  assert.equal(SR.pullDirection([]), null, '[19] no samples')
  ok(`[19] the pull-back direction is the rigid shaft: offset ${mv(pd).toFixed(4)} mm along it, ${mv(b).toFixed(4)} mm along the bent chain`)
}
{ // [20]
  const O = [0, 0.9, 0.4], U = [0, 0, 1]
  const smp = [0.05, 0.08, 0.118, 0.08].map((s, k) => {
    const root = [O[0], O[1], O[2] + s - 0.12]
    const chain = [0, 1, 2, 3, 4].map((j) => [root[0], root[1], root[2] + 0.03 * j])
    return { tip: chain[4], base: chain[0], chain, o: O, u: U, pivot: [0, 0.9, 0], raised: 1, channel: true, phase: k / 4 }
  })
  const clear = [{ pivot: [0, 0.9, 0], mover: [{ id: 'm', a: [0, 0.9, 0], b: [0, 0.9, 0], r: 0.03 }],
    others: [{ name: 'Q', allowM: SR.clearAllowM(0.1), caps: [{ id: 'c', a: [0.03, 0.9, 0], b: [0.03, 0.9, 0], r: 0.1 }] }] }]
  const run = (lib, reduceOverlap) => {
    const sol = lib.solveAlign({ relations: [{ samples: smp }], basis: [1, 0, 0, 0, 1, 0, 0, 0, 1], cap: lib.alignCap(), clear, reduceOverlap })
    const rep = lib.keyReport(smp.map((s) => lib.moveSample(s, sol.fix)))
    const depthM = 0.13 - Math.abs(0.03 - sol.x[0])
    return { a: sol.x[0], sol, cand: { applied: true, deepOk: true, clearOk: depthM <= 0.1 + 5e-4, axisMm: lib.keyWorstMm(rep, true),
      depthMm: rep.deep.depthMm, overlapMm: lib.overlapExcessMm([depthM]) } }
  }
  const w = run(SR, undefined), pl = run(SR, false)
  near(w.a, -0.03 / 4.5, 2e-5, '[20] with the term: a'); near(w.cand.axisMm, 6.6667, 0.02, '[20] with: axis'); near(w.cand.overlapMm, 53.3333, 0.02, '[20] with: excess left')
  near(pl.a, 0, 1e-6, '[20] plain: a'); near(pl.sol.x[1], 0, 1e-6, '[20] plain: y'); near(pl.sol.x[2], 0, 1e-6, '[20] plain: z')
  near(pl.cand.axisMm, 0, 1e-3, '[20] plain: axis'); near(pl.cand.overlapMm, 60, 1e-3, '[20] plain: excess left = the start')
  assert.ok(pl.cand.clearOk, '[20] plain: not deeper than the start')
  assert.equal(SR.wantsPlainSolve(['blocked'], 60), true, '[20] blocked with an excess')
  assert.equal(SR.wantsPlainSolve(['improve', 'mismatch'], 60), true, '[20] one relation mismatched')
  assert.equal(SR.wantsPlainSolve(['improve'], 60), false, '[20] improve'); assert.equal(SR.wantsPlainSolve(['unchanged'], 60), false, '[20] unchanged')
  assert.equal(SR.wantsPlainSolve(['blocked'], 0), false, '[20] no excess: the term is zero inside the wall')
  assert.equal(SR.plainSolveStands(['blocked'], ['improve']), true, '[20] the plain solve improves')
  for (const b of ['blocked', 'mismatch', 'unchanged']) assert.equal(SR.plainSolveStands(['blocked'], [b]), false, `[20] plain ${b}: the solve with the term stays`)
  assert.equal(SR.plainSolveStands(['improve', 'blocked'], ['improve', 'improve']), true, '[20] two relations')
  assert.equal(SR.plainSolveStands(['improve', 'blocked'], ['improve', 'unchanged']), false, '[20] two relations, one unchanged')
  assert.equal(SR.plainSolveStands(['improve'], ['improve']), false, '[20] the term is the standard')
  ok(`[20] the plain solve: a ${(w.a * 1000).toFixed(4)} mm with the term (axis ${w.cand.axisMm.toFixed(3)} mm, excess ${w.cand.overlapMm.toFixed(3)} mm), ${(pl.a * 1000).toFixed(4)} mm without (excess ${pl.cand.overlapMm.toFixed(3)} mm)`)
  const OLD = await loadSR('ca9348df0419511437d85c53fc55476701b3e185')
  near(run(OLD, false).a, -0.03 / 4.5, 2e-5, '[20] old code ignores reduceOverlap')
  ok('[20] fails on ca9348df: the old solve reduces whatever `reduceOverlap` says')
}
{ // [21]
  const O = [0, 0.9, 0.4], U = [0, 0, 1], H = [0, 0.006, 0, 0]
  const smp = [0.05, 0.08, 0.118, 0.08].map((s, k) => {
    const root = [0, 0.892, O[2] + s - 0.12]
    const chain = [0, 1, 2, 3, 4].map((j) => [root[0], root[1], root[2] + 0.03 * j])
    return { tip: chain[4], base: chain[0], chain, o: O, u: U, pivot: [0, 0.9, 0], raised: 1, channel: true, phase: k / 4,
      support: { ids: ['hips'], pts: [[0, H[k], 0]], r: [0], surface: 0, mode: 'surface', low: { pts: [[0, H[k], 0]], r: [0] } } }
  })
  const run = (lib, supportFrames) => {
    const sol = lib.solveAlign({ relations: [{ samples: smp }], basis: [1, 0, 0, 0, 1, 0, 0, 0, 1], cap: lib.alignCap(), supportFrames })
    const rep = lib.keyReport(smp.map((s) => lib.moveSample(s, sol.fix)))
    return { sol, rep, b: sol.x[1], axisMm: lib.keyWorstMm(rep, true),
      excessMm: SR.surfaceExcess(0.006 + sol.x[1]) * 1000 }
  }
  const std = run(SR, undefined), sup = run(SR, true)
  near(std.b, 0.008, 2e-5, '[21] key frames only: b'); near(std.sol.x[0], 0, 1e-5, '[21] std x'); near(std.sol.x[2], 0, 1e-5, '[21] std z')
  near(std.axisMm, 0, 0.02, '[21] std: axis'); near(std.excessMm, 4, 0.02, '[21] std: frame 1 floats 4 mm over the band')
  const rep0 = SR.keyReport(smp)
  near(SR.keyWorstMm(rep0, true), 8, 1e-3, '[21] the start offset')
  assert.equal(SR.alignVerdict(rep0, std.rep, true, [], null, { beforeMm: 0, afterMm: std.excessMm }).why, 'support', '[21] std: discarded')
  near(sup.b, 720.032 / 180004, 2e-5, '[21] with the support frames: b'); near(sup.sol.x[0], 0, 1e-5, '[21] sup x'); near(sup.sol.x[2], 0, 1e-5, '[21] sup z')
  near(sup.axisMm, 3.99991, 0.02, '[21] sup: axis'); assert.ok(sup.excessMm < 0.02, `[21] sup: frame 1 excess ${sup.excessMm}`)
  assert.equal(SR.alignVerdict(rep0, sup.rep, true, [], null, { beforeMm: 0, afterMm: sup.excessMm }).why, null, '[21] sup: not discarded')
  assert.equal(SR.wantsSupportSolve(['support']), true, '[21] discarded for the support'); assert.equal(SR.wantsSupportSolve([null, 'support']), true, '[21] one of two')
  for (const d of [['overlap'], ['worse'], [null], []]) assert.equal(SR.wantsSupportSolve(d), false, `[21] ${JSON.stringify(d)}`)
  ok(`[21] the support frames: b ${(std.b * 1000).toFixed(4)} mm at the key frames only (frame 1 excess ${std.excessMm.toFixed(3)} mm), ${(sup.b * 1000).toFixed(4)} mm with them (excess ${sup.excessMm.toFixed(4)} mm, axis ${sup.axisMm.toFixed(3)} mm)`)
  const OLD = await loadSR('7e89e6a42e9f4d03116e5a33cbba641a3e9a58cd')
  near(run(OLD, true).b, 0.008, 2e-5, '[21] old code ignores supportFrames')
  ok('[21] fails on 7e89e6a4: the old solve holds the support at the key frames whatever `supportFrames` says')
}
console.log(`\n${n}/27 checks passed`)
