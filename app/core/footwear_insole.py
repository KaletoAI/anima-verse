"""Insole and heel analysis of a shoe mesh, pure numpy (plan
``docs/superpowers/plans/2026-11-10-footwear-rigid-shoes.md`` Task 5, spec
``docs/superpowers/specs/2026-11-10-footwear-rigid-shoes-design.md`` § 5.4).

A port of the spike's ``bl_shoe_rays.py`` + ``insole.py`` (``~/claude-out/shoe-spike/src``) without
Blender:

- **Frame** (``shoe_frame``): up = the mesher's +Y, x = the principal axis of the footprint, the
  provisional heel = the end whose rear ``HEEL_END_SHARE`` stands taller. After tracking, when the silhouette is
  ambiguous — the provisional heel end's height above the ground is less than ``SILHOUETTE_CLEAR_RATIO`` times the
  toe end's (``ShoeFrame.end_ratio``, INSOLE_VERSION 14: a shaft or tall counter is never overridden by a thicker lug
  sole at the toe) — the frame is flipped when the STACK at 0.90 L — the insole over the sole's underside (the lowest
  hit, median over the profile's middle columns) — stands at least ``FLIP_MIN_SHARE`` L above the stack at 0.10 L — a
  heel decides toe and heel by its rise; a flat shoe keeps the silhouette's heel (INSOLE_VERSION 8). Read on the stack,
  not on the insole alone (INSOLE_VERSION 9): a toe spring lifts the underside WITH the insole, a heel stands its
  underside on the ground ("Toe spring" below).
- **Vertical rays** (``vertical_hits``) on ``STATIONS`` stations x the lateral columns: every triangle's
  xz bounding box is binned into the station grid and each (triangle, ray) pair is tested with the 2D
  barycentric point-in-triangle test (vertical rays need no Möller–Trumbore); the height is the
  barycentric interpolation, ``normal_up`` the face normal's up component. Hits closer than 1e-5 L in
  one column are one hit (the spike's BVH restarted its ray 1e-5 L above the last hit).
- **Tracking** (the spike's ``insole.py`` verbatim): a candidate is an up-facing hit (``normal_up >
  0.3``) with at least ``AIR_SHARE`` L of air above it or nothing above; seeded on the surface OPEN to the
  shaft opening (``_seed_open``, INSOLE_VERSION 8: the station with the most open candidates, per column its
  highest open one) — without an open station at 0.55 of the stations, the lowest candidate (the spike's
  seed) — followed both ways with the slope-extrapolated prediction within ``TOL_SHARE``
  L; a second pass gives each lost cell the candidate nearest its station's median within 2 TOL.
  Profile = the median over the middle 50 % of a station's insole columns.
- **Topline** per station (tessellation-independent): every triangle edge is cut by the station plane;
  per lateral side the highest cut point with |z| >= ``TOPLINE_SIDE_SHARE`` x that side's max |z| at
  the station; the topline is the lower of the two sides. ("The station's max |z|" is read per side,
  so an asymmetric cross-section does not drop the narrower side.)
- **Nominal numbers**: per-item numbers need a size, so they are given at ``NOMINAL_LENGTH_M``
  (k = NOMINAL_LENGTH_M / length_raw); the fit recomputes them at the real scale. Heel seat = the
  profile ``HEEL_SEAT_M`` (nominal) from the heel end; ball = the profile at ``BALL_SHARE`` L; pitch =
  atan2(profile(``PITCH_HEEL_SHARE`` L) - profile(``BALL_SHARE`` L), (BALL - PITCH_HEEL) L); shank
  slope = the median station slope between the heel seat and the ball (negative: falling to the toe).
- **Outsole footprint** (``footprint_ground``, INSOLE_VERSION 2 — boots spec
  ``docs/superpowers/specs/2026-11-11-footwear-boots-mens-design.md`` § 6.1): the footprint columns whose
  LOWEST hit is a sole underside — its face normal's up component <= ``DOWN_MAX`` (``UP_MIN`` mirrored).
  It is the denominator of ``insole_cover`` (the insole cells counted are the ones within it, so the share
  stays <= 1) and the polygon of ``footprint_outline`` (what the cut hides under the shoe);
  ``footprint_ground`` in insole.json is its share of every column with a hit. A flared shaft adds columns
  whose lowest hit is the leaning wall — neither insole nor underside (spec § 5 F5: a synthetic knee boot
  read 0.891 under the round-1 rule, a perfectly closed shoe pushed towards the 0.80 refusal, and the cut
  polygon widened to the flare). The spec's first wording — "within ``GROUND_SHARE`` L of the ground" — was
  measured on the Business Heels (``item_68c4d249/df44e2fa4177``, 2026-11-11) and rejected: a pump's waist
  hangs above the ground and its toe springs 2.7 % L up, so only 31.7 % of its columns stand on the ground
  and the outline lost the toe box (x 0.92 … 1.00 L) — the cut would have stopped hiding the toes. Facing
  keeps 93.1 % of the heels' columns, x 0.013 … 0.996 L (the round-1 footprint ran 0.004 … 1.0 L), the ball
  station's width unchanged and the median station 2.1 mm (one rim column of rounded sole edge) narrower;
  ``insole_cover`` 0.890 -> 0.929. Every synthetic shoe (pump, clog, sandal, shaft) reads 1.0.
- **Hollow platform soles** (``footbed_fill``, INSOLE_VERSION 12): a mesher may close a platform sole's silhouette
  and leave it an open box — the black platform boots (``item_black_platform_boots``, 2026-11-26): every ray down
  through the opening meets the outsole's own skin (0.4 mm above its underside) and nothing else, the platform's top
  is only a shelf along the rim (21–26 % L at the heel, 17–19 % L at the toe), so the tracking finds no insole
  (``insole_cover`` 0.17) and the provisional frame was even flipped by the floor's noise. The footbed of such a
  sole is its shelf: at least ``FOOTBED_SKIN_SHARE`` of the outsole columns meet the skin first (within AIR of the
  underside), at least ``FOOTBED_STATION_SHARE`` of those stations have a sheet above the floor on both sides (the
  outer quarter of the columns, the lower side's median), at least ``FOOTBED_EMPTY_SHARE`` of the middle columns
  are empty between the floor and the shelf; the footbed is a quadratic in x through the shelf points with
  outliers trimmed (a lace, an eyelet), spanning the inner walls the station's cross-section crosses at that height
  (``FOOTBED_INSET_SHARE`` off them), ``FOOTBED_COLUMNS`` points per row. ``footwear_source`` adds it to the
  prepared mesh only for an analysis refused for ``insole_cover`` and only when the filled mesh passes every gate
  (the boots: cover 0.88, heel seat 6.5 cm, ball 4.6 cm, not flipped). A shoe whose own analysis passes is never
  filled.
- **Shaft block** (``shaft``, INSOLE_VERSION 3 — boots spec § 6.1), measured in the shoe frame:
  ``collar_h_raw`` = the highest topline over the stations behind the THROAT (the first roofed station in the
  front half, ``footwear_cut``'s rule; every station without one) minus the insole at the HEEL SEAT. The
  spec's first wording, a per-station "wall top − insole profile", was dropped on the pump-shaped boot of the
  smoke fixtures: under a flat-topped shaft the insole falls from the heel seat to the ball, so the per-station
  difference at the shaft's front reads the shaft PLUS the heel rise (0.109 instead of 0.07 on a 16-cm shaft,
  one class up); the spec's own example — the pump's 13.1 − 9.1 cm, its counter above its heel seat — is the
  heel-seat reading. ``collar_h_nominal`` = ``collar_h_raw`` × k; ``class`` from the 7-decimal nominal value
  insole.json stores (``SHAFT_CLASS_M``: ``none`` ≤ 0.07, ``ankle`` ≤ 0.22, ``knee`` ≤ 0.48, else
  ``overknee`` — refused, ``OVERKNEE_REFUSED``, gate ``overknee``: an over-knee boot is a ``feet`` + ``legs`` piece and
  is fitted as clothing, ``garment_shaft``). The class is a label (Wardrobe, model
  overview); the fit treats every shaft alike.
  **Tube slabs**: horizontal planes every ``SHAFT_SLAB_SHARE`` L from the mesh's top down to max(the vamp
  roof's highest point in front of the throat, heel seat + ``SHAFT_CLASS_M["none"]`` / k) — the height a shaft
  begins to be one; a shoe whose walls stay under it has no slabs and its ``closed_share`` is ``None`` (not
  gated). The ceiling is the mesh's highest point, not the topline: the topline is the LOWER side and a shaft
  with one wall missing would otherwise not be looked at. Per slab the ring of edge-cut points: ``x_min`` /
  ``x_max`` / ``z_min`` / ``z_max``, ``gap_deg`` = the largest angular gap between neighbouring cut points about
  the ring's bbox centre (``None`` for a plane that cuts nothing), and ``closed`` (INSOLE_VERSION 4, P2 Ruling 8c)
  = cut points in all four quadrants about that centre (strict) AND ``gap_deg`` < ``RING_GAP_MAX_DEG`` (90°: a
  tube's neighbours sit a few degrees apart, a U or an arc leaves the opening as one gap) AND both bbox ranges
  ≥ ``RING_EXTENT_MIN_SHARE`` L (a pull tab's own loop is a closed ring 1.5 cm across — not the shaft). The
  version-3 test was the quadrants alone; on the P2 material it read the Work Shoes' tongue (gap 114–154°) and
  the Leather Boots' pull tab (1.2 × 1.5 cm) as the shaft top, 2.1 / 1.6 cm above the collar. ``top_raw`` = the
  highest closed slab (``None`` without one), ``closed_share`` = closed slabs / slabs at or below it (0.0 without
  one) — gate ``shaft_closed_share`` ≥ 0.9, refusal ``SHAFT_OPEN_REFUSED`` (an open-sided shaft is a mesher hole).
  **A shoe of class ``none`` has no shaft** (INSOLE_VERSION 6, boots plan Task 9 fix 5): its slabs, ``top_raw``
  and ``closed_share`` are recorded, but neither shaft gate (``SHAFT_GATES``) judges it — the gates carry None —
  and it has no cap (``cap_removed`` 0, ``cap_faces`` empty). Above the slab floor (heel seat + 7 cm nominal) a
  low shoe has only its tongue, laces or a raised heel counter, never a tube: the live sneakers (``item_3c60cf62``,
  collar 3.4 cm nominal) read 9 slabs up to the tongue's top, 2 of them closed rings of the tongue itself (gap
  82–87°; the 2 below them open, 111–115°), so ``closed_share`` 0.5 refused the shoe as "The boot shaft is not
  closed"; the same rings made the tongue's top 169 "cap" faces (x 0.53–0.64 L, y 0.33–0.38 L — the shoe's highest
  part), and on the live pumps (``item_7d91cd7a``, 4.8 cm) the counter's top lip ring made 105 (x 0.08–0.16 L,
  y 0.68–0.75 L). Neither is a mesher lid over an opening; both were holes cut into the shoe.
  **Cap**: a single-view mesher closes an opening it cannot see; the faces whose centroid lies within the top
  ``CAP_TOP_SHARE`` of the shaft height — from ``top_raw − CAP_TOP_SHARE × (top_raw − vamp_top_raw)`` up,
  nothing of a shaft lies above its top but a cap — whose normal's up component is ≥ ``CAP_UP_MIN`` (cos 30°)
  AND whose centroid lies INSIDE the opening (INSOLE_VERSION 5, P2 carry to Task 9) are the cap: ``cap_removed``
  counts them, ``strip_cap`` takes them out of the arrays and the insole step rewrites ``prepared.glb`` without
  them (``footwear_source._step_insole``); the shaft's material is marked double-sided at the fit. The opening
  is the ring the plane at the cap band's floor cuts out of the mesh (``_ring_cut``), reduced to its INNER loop —
  per ``CAP_RING_BINS`` angular bin about the ring's bbox centre the cut point of smallest radius — and read as a
  polygon (even-odd test on the centroid's (x, z)). The height-band rule alone (version 3 / 4) ate the collar
  RIM of a real mesh: a mesh has a wall thickness, its rounded rim's top faces are up-facing and inside the band
  (161 of 161 faces on the P2 Work Shoes, 10 cm²; 142 on the Leather Boots) and were stripped with the disc; the
  rim's faces lie BETWEEN the inner and the outer wall surface, i.e. outside the inner loop, and stay now. A
  tongue or pull tab standing above the collar inside the opening still counts as a cap where it faces up.
  Without a ring at the floor (fewer than 3 cut points) nothing is a cap.
- **Type gates** (``INSOLE_GATES``): ``insole_cover`` = insole cells within the outsole footprint / its
  cells (refusal ``INSOLE_REFUSED``); ``vamp_cover`` = the share of footprint cells at x >= ``BALL_SHARE`` L whose
  column has a hit above the insole (refusal ``OPEN_REFUSED``); ``opening_share`` = the share of
  profile stations whose topline stands at least ``AIR_SHARE`` L above the insole — a solid mesh (its
  top surface read as the insole, no side walls above it) has none (refusal ``SOLID_REFUSED``, judged
  before ``vamp_cover`` so a solid shoe never gets the sandal message). ``boot`` (``BOOT_MARGIN_M`` above the
  ankle, ``BOOT_REFUSED``) needs a body and is judged at the fit.
- **Open footwear** (A189; INSOLE_VERSION 13). ``kind`` = ``"open"`` for a shoe WITHOUT a shaft whose toes stand
  free (``open.toe_cover`` — the roofed share of the footprint in front of ``TOE_FROM_SHARE`` L — below
  ``OPEN_TOE_MAX``) or whose heel stands free (``open.heel_wall`` — the share of the stations behind
  ``HEEL_WALL_SHARE`` L with side walls — below ``OPEN_HEEL_MAX``); else ``"closed"`` (an ``insole.json`` without
  the key is closed). A low-cut shoe without a shaft that has a toe cap and a heel wall (``open.low_vamp`` —
  ``vamp_cover`` below ``INSOLE_GATES["vamp_cover"]``, e.g. a low-cut pump) stays ``"closed"`` and is judged by the
  closed gates without ``vamp_cover`` (kept at the top level of ``insole.json``) and with ``insole_step`` (refusal
  ``SOLID_REFUSED``). An open shoe is judged by ``OPEN_GATES`` instead of ``vamp_cover`` /
  ``opening_share`` (both stay at the top level of ``insole.json``, out of ``gates``): ``insole_cover`` as before;
  ``strap_share`` = the share of the profile stations with anything above the insole — a hit above it or side walls
  (refusal ``STRAPLESS_REFUSED``: a solid mesh whose top was read as the insole, or a bare sole); ``insole_step`` =
  the largest jump of the profile between neighbouring stations as a share of the length (refusal
  ``SOLID_REFUSED``: a mesh closed over part of its opening reads the lid as insole and drops into the rest).
  Measured 2026-11-17 on the six UniForge meshes of ``item_braided_leather_sandals`` (a slide: sole, block heel,
  one braided band): toe_cover 0.0, heel_wall 0.0, strap_share 0.52 – 0.55, insole_step 0.002 – 0.016,
  insole_cover 0.971 – 0.986 (vamp_cover 0.54 – 0.59 and opening_share 0.496 – 0.52 refused all six before);
  the closed shoes and boots of the same world: toe_cover 0.37 – 0.99, heel_wall 0.86 – 1.0, all still closed.
  ``OPEN_REFUSED`` is left for a BOOT whose vamp is open. The fit of an open shoe: ``footwear_fit`` "Open footwear".
- ``cavity_end_x``: the first roofed station in front of the ball whose insole-to-roof gap is below
  ``CAVITY_MIN_M`` (nominal), else the last insole station — where the insole arc for the scale ends.
- ``contacts`` (frame coordinates, on the sole): ``heel_tip`` = the centroid of the ground cells within
  ``CONTACT_BAND_SHARE`` L of the rearmost ground cell (the top-lift of a heel), ``ball`` = the ground
  cells within that band around ``BALL_SHARE`` L, ``toe_tip`` = the front-most footprint station.

Every length in ``insole.json`` is raw (mesh units) except ``nominal``; ``overlay`` is in the prepared
mesh's own coordinates.

Calibration: the spike's Black Stilettos (Blender rays) — insole cover 0.92, heel seat 9.3 cm (at the
fitted foot's heel point), heel rise 8.0 cm, insole ball 1.3 cm, foot-chord pitch 35.3 / 32.5 deg. This
port on the spike's raw mesh (93k tris, 0.4 s): profile within 0.6 mm of the Blender profile, insole
cover 0.918, nominal heel seat 9.62 cm, ball 1.37 cm, heel rise 8.25 cm, pitch 33.84 deg (the spike's
own profile gives 33.81 / 9.63 by these definitions), shank -35.7 deg, vamp cover 0.613, cavity end
0.222 m (spike 0.217 with the foot's 1.63 cm toes), shaft (max lower topline) 14.0 cm, opening share 0.915.

Boots round P2 (2026-11-11, the clone, UniForge3D-Multiview meshes of Qwen side-view edits of two 3/4-view item
images; nominal values at 26 cm): **Leather Boots** (``item_946db709``, a Chelsea ankle boot) — insole cover 0.932,
vamp 0.970, opening 0.996, pitch 14.6 deg, heel seat 3.58 cm, rise 3.37 cm; shaft ``ankle``, collar 13.97 cm,
``top_raw`` 19.11 cm, closed share 1.0 (26 of 27 slabs), cap 46 faces. **Work Shoes** (``item_fede24fa``, a laced
work boot) — insole cover 0.941, vamp 0.836, opening 0.954, pitch 5.4 deg, heel seat 3.54 cm, rise 1.23 cm; shaft
``ankle``, collar 10.28 cm, ``top_raw`` 15.87 cm, closed share 1.0 (21 of 22), cap 6 faces. Both pass, but the
four-quadrant ``closed`` test reads non-tube rings as closed on both (the cut points' largest angular gap about the
bbox centre, measured per slab): on the Work Shoes the 8 top "closed" slabs (14.05–15.87 cm) are the TONGUE above
the padded collar — a U open at the back, largest gap 114–154 deg, extent 0.7–6.8 cm × 2.0–6.2 cm against the
tube's 11 × 7 cm below, where the gap is 4.6–10.7 deg; on the Leather Boots the 4 top ones (18.33–19.11 cm) are
the PULL TAB's own small loop (1.2–1.4 × 1.5 cm, gap 54–72 deg) and two at the collar edge read 132 / 135 deg.
So ``top_raw`` sat on the tongue / the tab, 2.1 / 1.6 cm above the real collar ring (13.79 / 17.55 cm), and the
cap band was measured from there. INSOLE_VERSION 4 (the gap and extent rules above) puts ``top_raw`` on the collar
of both (fix-1 report: the numbers on the stored meshes are in the Task 8 fix-1 report of the SDD folder).

**Sole layers (INSOLE_VERSION 8, 2026-11-12).** The live Sneekers (``item_3c60cf62/7016df7faf79``, a flat low-top
sneaker) were measured in their sole: every column of the forefoot stacks 9–13 surfaces up to the footbed (an outsole
1–6 mm, a HOLLOW sole plate whose floor faces up at 5–6 mm with 17 mm of air above it, a footbed of three sheets at
23–27 mm, all at 26 cm) and the vamp roof is the 10th–14th hit. Three rules read it wrong together: (A) the insole at
0.10 L and 0.90 L differed by 1.1 mm (heel rise 0.57 mm), so the frame flipped and overrode the silhouette — the foot
stood backwards in the shoe; (B) the seed took the LOWEST candidate, the plate's floor; (C) ``MAX_HITS`` 12 dropped
the roof, so the footbed's top read as having nothing above. The stored "cavity" was the plate's 17–20 mm
everywhere, and the fit refused Kai's base ("The toe box is lower than the toes everywhere") and his outfit body
("toe box 22 mm, instep needs ~112 mm — regenerate the shoe") although the mesh matches its image to 2–6 mm. Now:
flip only on ``FLIP_MIN_SHARE``; seed on the open surface — a candidate at least ``AIR_SHARE`` L under the station's
topline whose air reaches up to it (nothing above, or the next hit within ``AIR_SHARE`` L of the topline): the
footbed seen through the collar is open, the plate's floor (the footbed's underside 17 mm above it) is not;
``MAX_HITS`` 48. Measured on copies (mm at 26 cm, share of the length from the toe 0.10 / 0.20 / 0.36 / 0.45 / 0.55):
the Sneekers' insole 29 / 27 / 26 / 26 / 27 (was 7 / 6 / 6 / 6 / 6) and cavity 10 / 17 / 23 / 34 / 46 (was 20 / 20 /
17 / 17 / 17), not flipped, insole cover 0.935, vamp cover 0.640 (the sole's rim outside the upper now has no roof;
was 0.968), opening 0.671 (was 1.0) — gates pass. The Black Stilettos (``item_7d91cd7a/a5671420fb76``) had the same
fault under the waist: insole at the ball 3.8 -> 12.5 mm, heel seat 10.4 -> 11.7 cm, insole cover 0.836 -> 0.932,
the "lining a few millimetres over the insole" (``footwear_fit.INSTEP_ROOF_SHARE``) was the insole itself. Unchanged
within 0.2 mm / 0.5 deg: the Business Heels, the Work Shoes and both knee-high boots (cavity +1.6 / +4 mm at 0.36 /
0.45 on the Work Shoes, the rest equal). The analysis takes 0.4–0.8 s per shoe (was 0.45–1.7 s); the most hits in
one column on this material is 44 (the clone's knee-high boots).

**Toe spring (INSOLE_VERSION 9, 2026-11-18).** A flat shoe whose sole curves up at the toe read its toe spring as a
heel rise: the insole at 0.90 L stood above the insole at 0.10 L, the frame flipped and the fit put the foot in
BACKWARDS — the heel under the toe straps, the toes in the heel counter. Measured on copies in the silhouette frame
(percent of L; insole 0.10 / 0.90 L, underside 0.10 / 0.90 L): Dario's braided fisherman sandals
(``item_braided_leather_sandals`` ``fad88e213cec`` / ``c062722cd315``) 10.34 / 11.74 and 10.16 / 13.37, underside
0.78 / 3.17 and 1.03 / 4.97 — insole rise +1.40 / +3.22 (flipped), stack rise −0.99 / −0.72; Kai's sneakers
``item_3c60cf62/dbb5faabb111`` +3.50 / −0.20 (both refused at the fit, "strap_push_max_mm 66.69 / 73.39 / 56.7 >
30"). The eight other shoe sources of the world keep their frame and every measured number (insole rise −41.6 …
+0.13, stack rise −9.96 … −1.24; their underside at 0.90 L stands 1.8 – 5.8 % L off the ground — every one has a toe
spring).

**Platform soles (INSOLE_VERSION 10, 2026-11-25).** The topline keeps per side only the cut points at least
``TOPLINE_SIDE_SHARE`` of that side's widest point out; on a platform boot the widest point is the SOLE, which stands
out beyond the shaft, so the shaft's walls fall under the filter and the topline (the lower side) reads the upper's
bulge just above the platform. Ylva's Black Platform Boots (``item_black_platform_boots/fe3442f72ebb``, a laced
ankle boot on a 6.6 cm platform, UniForge): at 0.15 L the sole reaches 0.118 L out on one side, the shaft 0.068 –
0.077 L (0.58 – 0.65 of it), so the collar read 3.5 cm and the class ``none`` — no boot split, and the fit refused the
foot ("deep_outside 0.1638 > 0.02", "visible_poke 0.1429 > 0.005"). Its tube slabs told the truth all along: 39 slabs,
closed share 1.0, the highest closed ring 15.7 cm above the heel seat, and the HIGHER side's topline 15.7 cm too. Now
a closed tube (``closed_share`` at the shaft gate's 0.9, its ring above the topline's collar) gives the collar
(``shaft.collar_source`` "slab_ring") and the fit's shaft height ``shaft_h_raw`` (its ring top): the boots read
``ankle``, 15.7 cm, ``shaft_h`` 22.3 cm nominal (was 10.1), and Ylva's fit is accepted. Every other stored shoe of the
world (sneakers, pumps, loafers, sandals, four boots incl. the knee-highs) gives a byte-identical analysis apart from
the version: on a real boot the topline's collar stands at or above its ring (11.9 / 11.4, 32.1 / 31.5, 21.8 / 21.7,
11.5 / 11.1 cm), and a low shoe has no closed ring at all.

**One wall above 10 cm, seed behind the opening (INSOLE_VERSION 11, 2026-11-25).** Two general rules replace the per-shoe
patches of versions 6 – 10 (measured on every stored shoe of the world on a copy, nine sources on eight bodies):
(1) a shoe of class ``none`` has a shaft only when its higher side stands above ``ONE_WALL_SHAFT_M`` 10 cm
(``has_shaft_of``; before: the class bound 7 cm) — a low shoe whose heel tab or tongue stands above 7 cm (Kai's
sneakers ``item_3c60cf62``: collar 6.4 cm, higher side 8.8 cm) was judged as a boot: the shaft gate
read the tongue's rings (closed share 0.571, refused), the cap rule cut 68 faces out of the tongue and the fit kept the
boot width cap ×1.10 although the foot needed ×1.18; (2) the open seed is searched behind ``SEED_BEHIND_SHARE`` of the
shoe first — under the closed toe box of a hollow sole plate the floor of the cavity is "open" (the rim stands 29 mm
there) and was taken for the footbed (2 mm instead of 22 mm). On the copy: Kai's insole passes (footbed 22.5 mm, no
cap), the Fur-Lined Boots' cap goes from 21 to 26 faces, every other source keeps its insole.

**Solid meshes (INSOLE_VERSION 15).** Some meshers (Direct3D-V3) deliver a flat shoe or boot as a closed outer skin
with no hollow cavity and no inner insole surface, so the normal tracking refuses it (``INSOLE_REFUSED``,
``SOLID_REFUSED`` or ``STRAPLESS_REFUSED``). For a closed shoe the fit does not need the hollow inside — the body's
foot and lower leg inside the shoe are cut and hidden anyway, only the outer skin is seen. When normal tracking (and
``footbed_fill``) refuses the mesh with one of those three refusals, ``analyse_solid_arrays`` checks in the silhouette
frame whether the underside is flat: per station the median lowest hit over the middle 50 % of the footprint columns,
whose highest point across ``0.15–0.85 L`` (``0.15–0.60 L`` from either end, so a heel at either end disqualifies)
must stay within ``SOLID_FLAT_MAX_M`` (4 cm nominal; flat shoes and boots measured 0.3 – 2.8 cm, heels 9.2 – 9.9 cm)
above the underside's minimum — heeled and wedge shoes whose underside rises under the arch return ``None`` and keep
today's refusal. Eligible flat meshes place a horizontal synthetic insole ``SOLID_STACK_M`` (2.5 cm nominal) above the
underside minimum over ``x`` in ``[SOLID_HEEL_INSET_SHARE * L, (1 - SOLID_TOE_INSET_SHARE) * L]`` (``[0.04 L,
0.90 L]``: a solid mesh's outer skin includes the heel counter's wall and the toe box's wall + toe room — an untrimmed
``[0, L]`` insole on the real Direct3D-V3 boot scaled the shoe as if the foot could use the full outer length,
``collar_conform`` 5.4 cm, refused; trimmed to ``[0.04 L, 0.90 L]``: ``collar_conform`` 0.8 / 1.1 cm, ``deep_outside``
2.1 % / 0.04 %) in every footprint column that has a hit at least ``AIR_SHARE`` L above it (that lowest hit is
``roof``; columns inside a cap-stripped closed shaft tube keep the synthetic insole with ``roof`` NaN; stations outside
``[0.04 L, 0.90 L]`` and any sole rim outside the upper stay NaN), keep the silhouette frame unflipped, and must pass
the normal closed gates as ``kind == "closed"``.
"""
import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from app.core.footwear_gates import check_gates

#: Bumped when the analysis changes what it measures (part of the footwear fsig).
#: 2: insole_cover and footprint_outline over the outsole footprint (footprint_ground);
#: 3: the shaft block (collar height, class, tube slabs, closed share, cap removal);
#: 4: a closed slab ring needs a largest angular gap < 90° and an extent ≥ 0.1 L (tongue / pull tab are no shaft);
#: 5: a cap face lies inside the opening's inner loop (the collar rim of a real mesh is no cap);
#: 6: a class-``none`` shoe has no shaft: its slabs recorded, the shaft gates not judged, no cap (Task 9 fix 5);
#: 7: the insole step measures the mesh step's own ``prepared.glb`` — one an older insole step stripped (a version-5
#:    "cap" cut out of a sneaker's tongue or a pump's counter) is re-made from ``raw.glb`` first
#:    (``footwear_source._step_insole``, Ruling 15g); the bump makes every stored insole run once more.
#: 8: the frame flips only on a clear insole rise (``FLIP_MIN_SHARE``), the tracking is seeded on the surface open to
#:    the shaft opening (``_seed_open``) and every ray keeps ``MAX_HITS`` 48 hits — a flat sneaker's hollow sole plate
#:    is no longer read as its insole (module docstring, "Sole layers"); stored insoles re-run on the CPU.
#: 9: the flip reads the stack (insole over the sole's underside), not the insole — a toe spring no longer flips a flat
#:    shoe (module docstring, "Toe spring"); stored insoles re-run on the CPU.
#: 10: a closed tube gives the collar when its ring stands above the topline's (``collar_source`` "slab_ring") — a
#:    platform sole wider than the shaft no longer reads a boot as a low shoe (module docstring, "Platform soles");
#:    stored insoles re-run on the CPU.
#: 11: the general rules of 2026-11-25 (module docstring, "One wall above 10 cm, seed behind the opening"): one wall alone
#:    is a shaft only above ``ONE_WALL_SHAFT_M`` (``has_shaft_of``), and the open seed is searched behind the middle
#:    of the shoe first
#:    (``SEED_BEHIND_SHARE``); stored insoles re-run on the CPU.
#: 12: a HOLLOW platform sole (the mesher left the platform an open box: the floor under the opening is the outsole's
#:    own skin, the platform's top only a shelf along its rim) gets a footbed at the shelf (``footbed_fill``,
#:    module docstring "Hollow platform soles") when its analysis is refused for ``insole_cover``; stored insoles
#:    re-run on the CPU.
#: 13: a shoe without a shaft is ``"open"`` only when its toes or its heel stand free (``toe_open`` or ``heel_open``);
#:    a low-cut shoe with a toe cap and a heel wall (``low_vamp`` alone) stays ``"closed"`` and is judged without
#:    ``vamp_cover`` and with ``insole_step`` (module docstring "Open footwear"); stored insoles re-run on the CPU.
#: 14: the stack flips the frame only when the silhouette is ambiguous — the provisional heel end's height above the
#:    ground is below ``SILHOUETTE_CLEAR_RATIO`` times the toe end's (``ShoeFrame.end_ratio``; a boot whose lug sole
#:    stands slightly thicker at the toe keeps its shaft at the heel); stored insoles re-run on the CPU.
#: 15: flat solid meshes (no hollow cavity) refused for ``INSOLE_REFUSED`` / ``SOLID_REFUSED`` / ``STRAPLESS_REFUSED``
#:    fall back to a synthetic insole ``SOLID_STACK_M`` above the underside trimmed to ``[SOLID_HEEL_INSET_SHARE * L,
#:    (1 - SOLID_TOE_INSET_SHARE) * L]`` when the underside rise across 0.15–0.85 L is at most ``SOLID_FLAT_MAX_M``
#:    (``analyse_solid_arrays``, module docstring "Solid meshes"; heeled shoes excluded); stored insoles re-run on the
#:    CPU.
INSOLE_VERSION = 15

#: Shoe length the per-item (nominal) numbers are given at.
NOMINAL_LENGTH_M = 0.26
#: Stations along the length (the lateral column count follows the aspect).
STATIONS = 240
#: Air above an up-facing hit that makes it an insole candidate, as a share of the length.
AIR_SHARE = 0.025
#: Tracking tolerance against the slope-extrapolated height, as a share of the length.
TOL_SHARE = 0.035
#: Up component of a hit's face normal above which it faces up.
UP_MIN = 0.3
#: Station (share of the count) where the tracking is seeded when no station shows a surface open to the shaft
#: opening (``_seed_open``; a mesher cap still on the shaft): the forepart, its lowest candidate (the spike's rule).
SEED_SHARE = 0.55
#: The open seed (``_seed_open``) needs at least this many open cells at its station; fewer is the spike's seed.
#: The open seed is searched first among the stations behind this share of the shoe (INSOLE_VERSION 11): only there does
#: one look down through the collar onto the footbed. Under a closed toe box the rim stands low (Kai's sneakers: 29 mm at
#: 0.77 L), so the floor of a hollow sole plate counts as open there and won the station count (the footbed at 22 mm read
#: as 2 mm). Every stored low shoe and boot has its opening behind 0.5 L; without an open station there, all stations.
SEED_BEHIND_SHARE = 0.5
#: A low shoe (class ``none``) whose HIGHER side stands above this is one boot wall alone — a mesher hole, a shaft the
#: shaft gate refuses (INSOLE_VERSION 11). The distribution of every stored shoe (2026-11-25): low shoes' higher side
#: 3.7 – 8.8 cm (a heel tab, a tongue: Kai's sneakers 8.8), real boots' collar 11.5 – 32 cm; 10 cm lies between with
#: room on both sides (8.8 x 1.14, 11.5 / 1.15). The ``none`` class bound (7 cm) it replaces read Kai's tongue as a boot.
ONE_WALL_SHAFT_M = 0.10
SEED_OPEN_MIN = 3
#: Recorded hits per ray. 12 (the spike's) truncated the column of a multi-layer sole: the live sneakers'
#: (``item_3c60cf62``) sole stacks 9–13 surfaces and the vamp roof above them is the 10th–14th hit (module docstring,
#: "Sole layers"). 48 keeps every hit of every material measured (the most in one column: 44, the clone's knee-high
#: boots; 36 on the sneakers); the hit search does not depend on it (every hit is computed, then ranked), only the
#: (stations, columns, MAX_HITS, 2) array — 240 x 93 x 48 x 2 floats = 17 MB on the sneakers.
MAX_HITS = 48
#: The frame is flipped (the insole says the heel is the other end) only when the stack (insole over the sole's
#: underside, INSOLE_VERSION 9) at 0.90 L stands at least this share of the length above the stack at 0.10 L; a
#: smaller difference leaves the silhouette's heel
#: (``shoe_frame``). A heel's rise is 4.7–35 % of the length (Work Shoes 1.2 cm, Business Heels 9.1 cm at 26 cm); a
#: flat sneaker's two ends differ by its sole's noise — 1.1 mm (0.4 %) on ``item_3c60cf62``, which flipped it.
FLIP_MIN_SHARE = 0.01
#: Share of the length at each end whose height decides the provisional heel.
HEEL_END_SHARE = 0.15
#: The stack (``FLIP_MIN_SHARE``) may override ``shoe_frame``'s provisional heel only when the silhouette is
#: ambiguous — the provisional heel end's max height above the ground is less than this multiple of the toe end's
#: (``ShoeFrame.end_ratio``, INSOLE_VERSION 14). Every real shoe source measured (19 meshes) has 1.81 – 8.46 and none
#: needs the flip; two flat hiking boots whose lug sole stands slightly thicker at the toe (stack rise +0.049 L and
#: +0.026 L) have 2.52 and 2.57 and were flipped backwards before; the synthetic fin fixture ([I7]) has 1.25 and keeps
#: being flipped.
SILHOUETTE_CLEAR_RATIO = 1.5
#: Topline: cut points per side with |z| >= this share of the side's max |z| at the station.
TOPLINE_SIDE_SHARE = 0.75
#: Heel seat: the insole this far (nominal metres) from the heel end.
HEEL_SEAT_M = 0.04
#: The ball station, as a share of the length.
BALL_SHARE = 0.62
#: The heel point of the pitch chord, as a share of the length.
PITCH_HEEL_SHARE = 0.10
#: Insole-to-roof gap (nominal metres) below which the toe box is too low for the toes.
CAVITY_MIN_M = 0.015
#: A lowest hit within this share of the length above the ground stands on the ground (the contacts).
GROUND_SHARE = 0.01
#: A column's lowest hit with a face normal up component at or below this is a sole underside: the column
#: belongs to the outsole footprint (``footprint_ground``). ``UP_MIN`` mirrored.
DOWN_MAX = -0.3
#: Contact bands (heel tip, ball) as a share of the length.
CONTACT_BAND_SHARE = 0.05

INSOLE_GATES: Dict[str, Tuple[str, Any, str]] = {
    "insole_cover": ("min", 0.80, "share of the footprint with a tracked insole"),
    "vamp_cover": ("min", 0.6, "share of the forefoot footprint under a vamp"),
    "opening_share": ("min", 0.5, "share of the insole stations whose side walls rise above the insole"),
}
#: Shaft class by the nominal collar height (metres above the heel seat at NOMINAL_LENGTH_M): a class's upper
#: bound, inclusive; above the last one the shaft is over-knee (boots spec § 6.1).
SHAFT_CLASS_M: Dict[str, float] = {"none": 0.07, "ankle": 0.22, "knee": 0.48}
#: Tube slabs every this share of the length (module docstring).
SHAFT_SLAB_SHARE = 0.01
#: A closed slab ring: largest angular gap between neighbouring cut points about the bbox centre below this, and
#: both bbox ranges at least this share of the length (module docstring, INSOLE_VERSION 4).
RING_GAP_MAX_DEG = 90.0
RING_EXTENT_MIN_SHARE = 0.10
#: The cap band: the top share of the shaft height (top_raw − vamp top) and the up component of a cap face.
CAP_TOP_SHARE = 0.02
CAP_UP_MIN = math.cos(math.radians(30.0))
#: The opening's inner loop: angular bins about the ring's bbox centre, the nearest cut point per bin (3°).
CAP_RING_BINS = 120
#: The shaft gates, judged with INSOLE_GATES at the insole step; neither judges a shoe of class ``none`` (no
#: shaft: a tongue or a counter lip above the slab floor is no tube, INSOLE_VERSION 6) — its gates carry None.
SHAFT_GATES: Dict[str, Tuple[str, Any, str]] = {
    "shaft_closed_share": ("min", 0.9, "share of the shaft's tube slabs with a closed ring"),
    "overknee": ("max", SHAFT_CLASS_M["knee"], "nominal collar height above the heel seat (m)"),
}
#: The boot gate (judged at the fit): a topline above the ankle joint + this margin.
BOOT_MARGIN_M = 0.03
BOOT_REFUSED = "Boots are not supported yet"
OPEN_REFUSED = "Open boots are not supported yet"
#: Open footwear (A189, module docstring "Open footwear"): the toe zone starts at this share of the length, the heel
#: zone ends at this share.
TOE_FROM_SHARE = 0.85
HEEL_WALL_SHARE = 0.25
#: A shoe without a shaft is OPEN when less than this share of its toe zone's footprint is under an upper (the six
#: slide sandals of ``item_braided_leather_sandals`` read 0.0, the closed shoes of the test world 0.37 – 0.99) ...
OPEN_TOE_MAX = 0.15
#: ... or less than this share of its heel zone's stations has side walls — no heel counter (the sandals 0.0, the
#: closed shoes 0.86 – 1.0).
OPEN_HEEL_MAX = 0.5
#: The kinds ``insole.json`` names (``kind``); a file without the key (INSOLE_VERSION 8 before A189) is closed.
KIND_CLOSED, KIND_OPEN = "closed", "open"
#: The gates of an open shoe (instead of ``vamp_cover`` / ``opening_share``, which describe a closed upper).
OPEN_GATES: Dict[str, Tuple[str, Any, str]] = {
    "insole_cover": ("min", 0.80, "share of the footprint with a tracked insole"),
    "strap_share": ("min", 0.08, "share of the insole stations with a strap, wall or upper above the insole"),
    "insole_step": ("max", TOL_SHARE, "largest jump of the insole between neighbouring stations, share of the length"),
}
#: Hollow platform soles (INSOLE_VERSION 12, module docstring): at least this share of the outsole columns meet the
#: sole's own skin first (the floor within AIR of the underside) ...
FOOTBED_SKIN_SHARE = 0.6
#: ... at least this share of those stations show a shelf on both sides (the platform's top rim) ...
FOOTBED_STATION_SHARE = 0.6
#: ... and at least this share of the middle columns is empty between the floor and the footbed.
FOOTBED_EMPTY_SHARE = 0.8
#: The quadratic footbed keeps the shelf points within max(2.5 robust spreads, this share of the length).
FOOTBED_TRIM_SHARE = 0.005
#: Lateral points per footbed row, and the gap to the inner wall (share of the length).
FOOTBED_COLUMNS = 16
FOOTBED_INSET_SHARE = 0.004
#: Solid flat shoe fallback (INSOLE_VERSION 15, module docstring "Solid meshes"): nominal synthetic insole height
#: above the underside minimum (metres at NOMINAL_LENGTH_M — a typical outsole + footbed).
SOLID_STACK_M = 0.025
#: Maximum nominal underside rise above the underside minimum across stations 0.15–0.85 L (0.15–0.60 L from either
#: end, median over the middle 50 % footprint columns per station as ``_measure``'s ``bottom``) for a mesh to qualify
#: as flat; above this the shoe has a heel or wedge under the arch and is NOT eligible for the solid fallback.
#: Measured 2026-12-07 on 19 real shoe meshes: flat shoes and boots rise 0.3 – 2.8 cm (a walking boot's waist, a low
#: heel), the heeled pumps / stilettos 9.2 – 9.9 cm.
SOLID_FLAT_MAX_M = 0.04
#: Share of the shoe length trimmed off the synthetic insole at the heel (x < 0.04 L: the heel counter's wall) and at
#: the toe (x > 0.90 L: the toe box's wall + toe room a solid outer skin hides). Measured on the real Direct3D-V3 boot
#: fitted on a real body: an untrimmed [0, L] insole scaled the shoe as if the foot could use the full outer length
#: (collar_conform 5.4 cm, refused); trimming to [0.04 L, 0.90 L] passes (collar_conform 0.8 / 1.1 cm, deep_outside
#: 2.1 % / 0.04 %).
SOLID_HEEL_INSET_SHARE = 0.04
SOLID_TOE_INSET_SHARE = 0.10
STRAPLESS_REFUSED = "Solid mesh or bare sole: nothing stands above the insole"
INSOLE_REFUSED = "No insole found in the shoe mesh"
SOLID_REFUSED = "Solid mesh: no shoe opening found"
#: An over-knee shaft is not this path's: a piece with the slots ``feet`` AND ``legs`` is fitted as clothing
#: (``garment_set.garment_kind_of``, ``garment_shaft`` — Ruling A122), so the refusal names that way.
OVERKNEE_REFUSED = "Over-knee boot: give the piece the slots Feet and Legs, then it is fitted as clothing (shoe part and leg part)"
SHAFT_OPEN_REFUSED = "The boot shaft is not closed"


@dataclass
class ShoeFrame:
    """The shoe's own frame in the mesh's coordinates.

    ``origin`` sits at the heel end on the ground (the lowest point), centred
    across the footprint; ``x_axis`` runs heel -> toe, ``up`` is the mesher's
    +Y, ``z_axis`` = ``x_axis`` x ``up``; ``length`` is the extent along
    ``x_axis`` in mesh units; ``end_ratio`` is the rear-to-front end height
    ratio above the ground in the provisional frame (``inf`` when the front
    end has zero height above the ground).
    """
    origin: np.ndarray
    x_axis: np.ndarray
    up: np.ndarray
    z_axis: np.ndarray
    length: float
    end_ratio: float = math.inf

    def to_frame(self, positions: np.ndarray) -> np.ndarray:
        """``(N, 3)`` frame coordinates ``(x, height, z)`` of ``positions``."""
        basis = np.stack([self.x_axis, self.up, self.z_axis])
        return (np.asarray(positions, np.float64).reshape(-1, 3) - self.origin) @ basis.T

    def to_mesh(self, points: np.ndarray) -> np.ndarray:
        """``(N, 3)`` mesh coordinates of frame points ``(x, height, z)``."""
        basis = np.stack([self.x_axis, self.up, self.z_axis])
        return np.asarray(points, np.float64).reshape(-1, 3) @ basis + self.origin

    def flipped(self) -> "ShoeFrame":
        """The same frame seen from the other end: the heel becomes the toe
        (x and z negated, the origin moved ``length`` along x)."""
        return ShoeFrame(origin=self.origin + self.length * self.x_axis, x_axis=-self.x_axis, up=self.up,
                         z_axis=-self.z_axis, length=self.length)


def shoe_frame(positions: np.ndarray, faces: np.ndarray) -> ShoeFrame:
    """The frame of a shoe mesh: up = +Y, x = the principal axis of the
    footprint (the surface's area second moments on the XZ plane), the
    provisional heel = the end whose rear ``HEEL_END_SHARE`` of the length
    stands taller (a tie keeps the PCA direction, sign-normalised so its
    largest component is positive). Only vertices used by a face count.
    """
    P = np.asarray(positions, np.float64).reshape(-1, 3)
    F = np.asarray(faces, np.int64).reshape(-1, 3)
    if len(F) == 0:
        raise ValueError("a shoe frame needs at least one triangle")
    used = P[np.unique(F)]
    up = np.array([0.0, 1.0, 0.0])

    # Exact second moments of the surface spread uniformly over the triangles,
    # projected on XZ (per triangle E[x x^T] = (sum v v^T + s s^T) / 12 with
    # s = the vertex sum): unlike centroids, independent of the tessellation.
    tri = P[F][:, :, [0, 2]]
    area = 0.5 * np.linalg.norm(np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]]), axis=1)
    if area.sum() <= 0:
        raise ValueError("a shoe frame needs a mesh with area")
    s = tri.sum(axis=1)
    second = (np.einsum("tvi,tvj->tij", tri, tri) + np.einsum("ti,tj->tij", s, s)) / 12.0
    mean = (area[:, None] * s / 3.0).sum(0) / area.sum()
    cov = (area[:, None, None] * second).sum(0) / area.sum() - np.outer(mean, mean)
    _, vecs = np.linalg.eigh(cov)
    axis2 = vecs[:, -1]
    if axis2[np.argmax(np.abs(axis2))] < 0:
        axis2 = -axis2
    x_axis = np.array([axis2[0], 0.0, axis2[1]])

    t = used @ x_axis
    t0, t1 = float(t.min()), float(t.max())
    length = t1 - t0
    band = HEEL_END_SHARE * length
    h = used[:, 1]
    ground = float(h.min())
    low_end = float(h[t <= t0 + band].max())
    high_end = float(h[t >= t1 - band].max())
    if high_end > low_end:
        x_axis = -x_axis
        t = -t
        t0 = float(t.min())
        rear_h, front_h = high_end - ground, low_end - ground
    else:
        rear_h, front_h = low_end - ground, high_end - ground
    end_ratio = rear_h / front_h if front_h > 0.0 else math.inf
    z_axis = np.cross(x_axis, up)
    zs = used @ z_axis
    z_mid = 0.5 * (float(zs.min()) + float(zs.max()))
    origin = t0 * x_axis + ground * up + z_mid * z_axis
    return ShoeFrame(origin=origin, x_axis=x_axis, up=up, z_axis=z_axis, length=float(length), end_ratio=end_ratio)


# --- rays -------------------------------------------------------------------------------------------------------------

#: (triangle, ray) pairs tested per vectorised batch (bounds the memory of large triangles).
_PAIR_BATCH = 2_000_000
#: A ray within this share of the grid span OUTSIDE a triangle's edge still hits it (``vertical_hits``).
EDGE_EPS_SHARE = 1e-6


def vertical_hits(p_frame: np.ndarray, faces: np.ndarray, gx: np.ndarray, gz: np.ndarray,
                  max_hits: int = MAX_HITS) -> np.ndarray:
    """Every hit of the vertical rays at ``(gx[i], gz[j])`` (frame coordinates ``(x, height, z)``) ->
    ``(nx, nz, max_hits, 2)`` = ``(height, normal_up)`` sorted by height, NaN where there is none.

    Each triangle's xz bounding box is binned into the station grid; every (triangle, ray) pair in it
    gets the 2D point-in-triangle test, inclusive by ``EDGE_EPS_SHARE`` x the grid span measured as a
    DISTANCE to each edge (barycentric weight x 2 area / edge length), the height by barycentric
    interpolation, ``normal_up`` = the unit face normal's up component. The outermost lateral columns
    lie exactly on the footprint's extreme vertices, so a ray on an edge must hit whatever rounding the
    coordinates went through (float32 GLB accessors, the 7-digit grid in ``insole.json``). Triangles
    without xz area (vertical faces) have no hit. Hits within 1e-5 x the grid span of the previous one
    in the same column (a ray through a shared edge) count once."""
    P = np.asarray(p_frame, np.float64).reshape(-1, 3)
    F = np.asarray(faces, np.int64).reshape(-1, 3)
    gx = np.asarray(gx, np.float64)
    gz = np.asarray(gz, np.float64)
    nx, nz = len(gx), len(gz)
    out = np.full((nx, nz, max_hits, 2), np.nan)
    if not len(F) or not nx or not nz:
        return out
    span = max(float(gx[-1] - gx[0]), float(gz[-1] - gz[0]), float(np.ptp(P[:, [0, 2]])), 1e-12)
    a, b, c = P[F[:, 0]], P[F[:, 1]], P[F[:, 2]]
    det = (b[:, 0] - a[:, 0]) * (c[:, 2] - a[:, 2]) - (c[:, 0] - a[:, 0]) * (b[:, 2] - a[:, 2])
    keep = np.abs(det) > 1e-14 * span * span
    a, b, c, det = a[keep], b[keep], c[keep], det[keep]
    n = np.cross(b - a, c - a)
    norm = np.linalg.norm(n, axis=1)
    nu = n[:, 1] / np.where(norm > 0, norm, 1.0)
    tri = np.stack([a, b, c], axis=1)
    tol = EDGE_EPS_SHARE * span
    # xz edge lengths opposite a, b, c: weight w_k x |det| / len_k = the distance to that edge
    lens = np.stack([np.hypot(c[:, 0] - b[:, 0], c[:, 2] - b[:, 2]), np.hypot(a[:, 0] - c[:, 0], a[:, 2] - c[:, 2]),
                     np.hypot(b[:, 0] - a[:, 0], b[:, 2] - a[:, 2])], axis=1)
    reach = tol * lens / np.abs(det)[:, None]
    i0 = np.searchsorted(gx, tri[:, :, 0].min(1) - tol, "left")
    i1 = np.searchsorted(gx, tri[:, :, 0].max(1) + tol, "right")
    j0 = np.searchsorted(gz, tri[:, :, 2].min(1) - tol, "left")
    j1 = np.searchsorted(gz, tri[:, :, 2].max(1) + tol, "right")
    ni, nj = np.maximum(i1 - i0, 0), np.maximum(j1 - j0, 0)
    count = ni * nj
    cells: List[np.ndarray] = []
    heights: List[np.ndarray] = []
    normals: List[np.ndarray] = []
    ends = np.cumsum(count)
    start = 0
    while start < len(count):
        base = ends[start - 1] if start else 0
        stop = int(np.searchsorted(ends, base + _PAIR_BATCH, "right"))
        stop = max(stop, start + 1)
        sel = np.arange(start, stop)
        cnt = count[sel]
        total = int(cnt.sum())
        start = stop
        if not total:
            continue
        t = np.repeat(sel, cnt)
        local = np.arange(total) - np.repeat(np.cumsum(cnt) - cnt, cnt)
        ii = i0[t] + local // nj[t]
        jj = j0[t] + local % nj[t]
        px, pz = gx[ii], gz[jj]
        ax, az = a[t, 0], a[t, 2]
        w1 = ((px - ax) * (c[t, 2] - az) - (c[t, 0] - ax) * (pz - az)) / det[t]
        w2 = ((b[t, 0] - ax) * (pz - az) - (px - ax) * (b[t, 2] - az)) / det[t]
        w0 = 1.0 - w1 - w2
        r = reach[t]
        inside = (w0 >= -r[:, 0]) & (w1 >= -r[:, 1]) & (w2 >= -r[:, 2])
        if not inside.any():
            continue
        t, ii, jj = t[inside], ii[inside], jj[inside]
        w0, w1, w2 = w0[inside], w1[inside], w2[inside]
        heights.append(w0 * a[t, 1] + w1 * b[t, 1] + w2 * c[t, 1])
        normals.append(nu[t])
        cells.append(ii * nz + jj)
    if not cells:
        return out
    cell = np.concatenate(cells)
    height = np.concatenate(heights)
    normal = np.concatenate(normals)
    order = np.lexsort((height, cell))
    cell, height, normal = cell[order], height[order], normal[order]
    dup = np.zeros(len(cell), bool)
    dup[1:] = (cell[1:] == cell[:-1]) & (height[1:] - height[:-1] <= 1e-5 * span)
    cell, height, normal = cell[~dup], height[~dup], normal[~dup]
    _, first, inverse = np.unique(cell, return_index=True, return_inverse=True)
    rank = np.arange(len(cell)) - first[inverse]
    ok = rank < max_hits
    out[cell[ok] // nz, cell[ok] % nz, rank[ok], 0] = height[ok]
    out[cell[ok] // nz, cell[ok] % nz, rank[ok], 1] = normal[ok]
    return out


# --- topline ----------------------------------------------------------------------------------------------------------

def _edges(F: np.ndarray) -> np.ndarray:
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    return np.unique(np.sort(e, axis=1), axis=0)


def topline_stations(p_frame: np.ndarray, faces: np.ndarray, gx: np.ndarray, *,
                     side_share: float = TOPLINE_SIDE_SHARE, min_abs: float = 0.0,
                     upper: Optional[np.ndarray] = None) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(topline, z_pos, z_neg)`` per station: every triangle edge cut by the plane x = gx[i]
    (an edge lying in the plane gives both its ends); per side (z > 0 / z < 0) the highest cut point
    with |z| >= ``side_share`` x that side's max |z| (default ``TOPLINE_SIDE_SHARE``) and |z| > ``min_abs``;
    ``topline`` = the lower of the two sides' heights, ``z_pos`` / ``z_neg`` = the lateral position of each
    side's point. NaN where a side has no cut point. (``side_share=0`` with a ``min_abs`` of a few mm is the
    spike's wall top — the true top edge of each side, a leaning heel counter included — which the cut uses.)
    ``upper`` (an array of ``len(gx)``, filled in place when given): the HIGHER of the two sides per station, or the
    one side that has a cut point — a shoe with one wall missing reads its standing wall there."""
    P = np.asarray(p_frame, np.float64).reshape(-1, 3)
    E = _edges(np.asarray(faces, np.int64).reshape(-1, 3))
    nx = len(gx)
    top = np.full(nx, np.nan)
    zp = np.full(nx, np.nan)
    zn = np.full(nx, np.nan)
    if not len(E):
        return top, zp, zn
    pa, pb = P[E[:, 0]], P[E[:, 1]]
    xlo, xhi = np.minimum(pa[:, 0], pb[:, 0]), np.maximum(pa[:, 0], pb[:, 0])
    dxe = pb[:, 0] - pa[:, 0]
    eps = 1e-9 * max(float(np.ptp(P[:, 0])), 1e-12)
    flat = np.abs(dxe) <= eps
    for i, s in enumerate(np.asarray(gx, np.float64)):
        m = (xlo <= s + eps) & (xhi >= s - eps)
        if not m.any():
            continue
        cut = m & ~flat
        tt = (s - pa[cut, 0]) / dxe[cut]
        pts = [pa[cut] + tt[:, None] * (pb[cut] - pa[cut])]
        inplane = m & flat
        if inplane.any():
            pts += [pa[inplane], pb[inplane]]
        q = np.concatenate(pts)
        heights = []
        for sign, zarr in ((1.0, zp), (-1.0, zn)):
            side = q[sign * q[:, 2] > 0]
            if not len(side):
                heights.append(np.nan)
                continue
            lat = sign * side[:, 2]
            side = side[(lat >= side_share * lat.max()) & (lat > min_abs)]
            if not len(side):
                heights.append(np.nan)
                continue
            k = int(np.argmax(side[:, 1]))
            heights.append(float(side[k, 1]))
            zarr[i] = float(side[k, 2])
        top[i] = min(heights) if not any(math.isnan(v) for v in heights) else np.nan
        if upper is not None:
            upper[i] = max((v for v in heights if not math.isnan(v)), default=np.nan)
    return top, zp, zn


# --- tracking ---------------------------------------------------------------------------------------------------------

def _seed_open(cand_mask: np.ndarray, hz: np.ndarray, above: np.ndarray, top: Optional[np.ndarray],
               air: float, tol: float) -> Optional[Tuple[int, np.ndarray]]:
    """The open seed (INSOLE_VERSION 8, module docstring "Sole layers"): ``(station, per-column seed index)`` —
    the index into the column's hits, -1 where the column gets no seed — or None when no station has
    ``SEED_OPEN_MIN`` open cells (the caller keeps the spike's seed).

    A candidate is OPEN when it lies at least ``air`` under its station's topline (inside the walls) and the air
    above it reaches up to the topline: nothing above it, or the next hit at most ``air`` under the topline — the
    footbed seen through the collar, or under a vamp whose underside is the roof. The floor of a hollow sole plate
    is a candidate too (its sheet above is more than ``air`` higher), but the footbed's underside closes it far under
    the walls' top: it is not open. The seed station is the one with the most open cells behind
    ``SEED_BEHIND_SHARE`` of the shoe (INSOLE_VERSION 11; any station when none there has ``SEED_OPEN_MIN``; ties: the
    one nearest ``SEED_SHARE``); per column the HIGHEST open candidate there, else the candidate nearest the station's median open
    height within 2 ``tol`` (a column whose ray hits a lace or a strap first), else -1: ``_track`` gives that
    column the spike's seed (its lowest candidate)."""
    if top is None:
        return None
    nx = hz.shape[0]
    t = np.asarray(top, np.float64).reshape(-1)[:, None, None]
    with np.errstate(invalid="ignore"):
        is_open = cand_mask & (hz <= t - air) & (np.isnan(above) | (above >= t - air))
    counts = is_open.any(axis=2).sum(axis=1)
    behind = counts.copy()
    behind[int(SEED_BEHIND_SHARE * nx):] = 0
    if int(behind.max()) >= SEED_OPEN_MIN:
        counts = behind  # INSOLE_VERSION 11: the footbed seen through the opening, never the floor under a toe box
    if int(counts.max()) < SEED_OPEN_MIN:
        return None
    best = np.nonzero(counts == counts.max())[0]
    i = int(best[np.argmin(np.abs(best - SEED_SHARE * nx))])
    heights = hz[i][is_open[i]]
    ref = float(np.median(heights))
    nz, K = hz.shape[1], hz.shape[2]
    pick = np.full(nz, -1, np.int64)
    for j in range(nz):
        ks = np.nonzero(is_open[i, j])[0]
        if len(ks):
            pick[j] = int(ks[np.argmax(hz[i, j, ks])])
            continue
        ks = np.nonzero(cand_mask[i, j])[0]
        if len(ks):
            k = int(ks[np.argmin(np.abs(hz[i, j, ks] - ref))])
            if abs(float(hz[i, j, k]) - ref) < 2 * tol:
                pick[j] = k
    return i, pick


def _track(H: np.ndarray, length: float, top: Optional[np.ndarray] = None) -> Tuple[np.ndarray, np.ndarray]:
    """The spike's ``insole.py``: ``(ins, roof)`` (nx, nz) — the tracked insole height per cell and the
    next hit above it (NaN where none). ``top`` (the topline per station, ``topline_stations``) seeds the
    tracking on the surface open to the shaft opening (``_seed_open``, INSOLE_VERSION 8); without it, or
    without an open station, the spike's seed: the lowest candidate at ``SEED_SHARE`` of the stations."""
    nx, nz, K = H.shape[:3]
    air, tol = AIR_SHARE * length, TOL_SHARE * length
    hz, hn = H[..., 0], H[..., 1]
    above = np.full_like(hz, np.nan)
    above[..., :-1] = hz[..., 1:]
    with np.errstate(invalid="ignore"):
        cand_mask = (hn > UP_MIN) & (np.isnan(above) | (above - hz > air))
    cand = np.where(cand_mask, hz, np.nan)
    ins = np.full((nx, nz), np.nan)
    pick = np.full((nx, nz), -1, np.int64)

    def candidates(i: int, j: int) -> Tuple[np.ndarray, np.ndarray]:
        k = np.nonzero(~np.isnan(cand[i, j]))[0]
        return cand[i, j, k], k

    opened = _seed_open(cand_mask, hz, above, top, air, tol)
    seed = int(SEED_SHARE * nx) if opened is None else opened[0]
    for j in range(nz):
        k0 = -1 if opened is None else int(opened[1][j])
        if k0 < 0:
            # the spike's seed: the lowest candidate (a column the open seed leaves empty keeps it too)
            c, ks = candidates(seed, j)
            if not len(c):
                continue
            k0 = int(ks[int(np.argmin(c))])
        z0 = float(hz[seed, j, k0])
        ins[seed, j], pick[seed, j] = z0, k0
        for step in (-1, 1):
            prev = [z0]
            i = seed + step
            while 0 <= i < nx:
                c, ks = candidates(i, j)
                pred = prev[-1] + (prev[-1] - prev[-3]) / 2 if len(prev) >= 3 else prev[-1]
                if not len(c):
                    break
                k = int(np.argmin(np.abs(c - pred)))
                if abs(c[k] - pred) > tol:
                    break
                ins[i, j], pick[i, j] = c[k], ks[k]
                prev.append(float(c[k]))
                i += step
    # Second pass: cells the per-column track lost (the insole curls up toward the walls) take the
    # candidate nearest the station's tracked median, within 2 TOL.
    for i in range(nx):
        tracked = ins[i][~np.isnan(ins[i])]
        if len(tracked) < 3:
            continue
        zc = float(np.median(tracked))
        for j in range(nz):
            if not np.isnan(ins[i, j]):
                continue
            c, ks = candidates(i, j)
            if not len(c):
                continue
            k = int(np.argmin(np.abs(c - zc)))
            if abs(c[k] - zc) < 2 * tol:
                ins[i, j], pick[i, j] = c[k], ks[k]
    roof = np.full((nx, nz), np.nan)
    ii, jj = np.nonzero(pick >= 0)
    nxt = pick[ii, jj] + 1
    has = nxt < K
    roof[ii[has], jj[has]] = hz[ii[has], jj[has], nxt[has]]
    return ins, roof


def _middle(js: np.ndarray) -> np.ndarray:
    """The middle 50 % of a station's insole column indices."""
    lo, hi = js.min(), js.max()
    return js[(js >= lo + 0.25 * (hi - lo)) & (js <= hi - 0.25 * (hi - lo))]


def _interp(x: float, xs: np.ndarray, ys: np.ndarray) -> Optional[float]:
    ok = ~np.isnan(ys)
    if not ok.any():
        return None
    return float(np.interp(x, xs[ok], ys[ok]))


def _r(v: Any, nd: int = 7) -> Any:
    """JSON-safe: floats rounded, NaN/inf -> None, arrays -> lists."""
    if isinstance(v, np.ndarray):
        return [_r(x, nd) for x in v.tolist()]
    if isinstance(v, (list, tuple)):
        return [_r(x, nd) for x in v]
    if isinstance(v, (float, np.floating)):
        f = float(v)
        return round(f, nd) if math.isfinite(f) else None
    if isinstance(v, np.integer):
        return int(v)
    return v


# --- the shaft ----------------------------------------------------------------------------------------------------------

def _slab_rings(p_frame: np.ndarray, faces: np.ndarray, levels: np.ndarray, eps: float,
                min_extent: float = 0.0) -> List[Dict[str, Any]]:
    """The tube slabs (module docstring): per height in ``levels`` the ring of edge-cut points of the plane
    y = level (an edge lying in the plane gives both ends) -> ``{y, x_min, x_max, z_min, z_max, gap_deg, closed}``;
    the ranges and ``gap_deg`` are ``None`` and ``closed`` False for a plane that cuts nothing. ``closed`` = four
    quadrants about the bbox centre AND ``gap_deg`` < ``RING_GAP_MAX_DEG`` AND both bbox ranges ≥ ``min_extent``."""
    P = np.asarray(p_frame, np.float64).reshape(-1, 3)
    E = _edges(np.asarray(faces, np.int64).reshape(-1, 3))
    out: List[Dict[str, Any]] = []
    empty = {"x_min": None, "x_max": None, "z_min": None, "z_max": None, "gap_deg": None, "closed": False}
    if not len(E):
        return [{"y": float(y), **empty} for y in levels]
    pa, pb = P[E[:, 0]], P[E[:, 1]]
    ylo, yhi = np.minimum(pa[:, 1], pb[:, 1]), np.maximum(pa[:, 1], pb[:, 1])
    dye = pb[:, 1] - pa[:, 1]
    flat = np.abs(dye) <= eps
    for y in levels:
        m = (ylo <= y + eps) & (yhi >= y - eps)
        slab: Dict[str, Any] = {"y": float(y), **empty}
        if m.any():
            cut = m & ~flat
            tt = (y - pa[cut, 1]) / dye[cut]
            pts = [pa[cut] + tt[:, None] * (pb[cut] - pa[cut])]
            inplane = m & flat
            if inplane.any():
                pts += [pa[inplane], pb[inplane]]
            q = np.concatenate(pts)[:, [0, 2]]
            lo, hi = q.min(0), q.max(0)
            c = 0.5 * (lo + hi)
            dx, dz = q[:, 0] - c[0], q[:, 1] - c[1]
            quadrants = bool(((dx > 0) & (dz > 0)).any() and ((dx > 0) & (dz < 0)).any()
                             and ((dx < 0) & (dz > 0)).any() and ((dx < 0) & (dz < 0)).any())
            ang = np.sort(np.degrees(np.arctan2(dz, dx)))
            gap = float(np.max(np.diff(np.concatenate([ang, ang[:1] + 360.0])))) if len(ang) > 1 else 360.0
            extent_ok = bool(min(hi[0] - lo[0], hi[1] - lo[1]) >= min_extent)
            slab.update({"x_min": float(lo[0]), "x_max": float(hi[0]), "z_min": float(lo[1]), "z_max": float(hi[1]),
                         "gap_deg": gap, "closed": quadrants and gap < RING_GAP_MAX_DEG and extent_ok})
        out.append(slab)
    return out


def _ring_cut(P: np.ndarray, F: np.ndarray, y: float, eps: float) -> np.ndarray:
    """The (x, z) points where the plane ``y`` cuts the edges of ``F`` (an edge lying in the plane gives both
    ends) — the ring of ``_slab_rings`` for one level, as points; (0, 2) when the plane cuts nothing."""
    E = _edges(F)
    if not len(E):
        return np.zeros((0, 2))
    pa, pb = P[E[:, 0]], P[E[:, 1]]
    ylo, yhi = np.minimum(pa[:, 1], pb[:, 1]), np.maximum(pa[:, 1], pb[:, 1])
    m = (ylo <= y + eps) & (yhi >= y - eps)
    if not m.any():
        return np.zeros((0, 2))
    dye = pb[:, 1] - pa[:, 1]
    flat = np.abs(dye) <= eps
    cut = m & ~flat
    tt = (y - pa[cut, 1]) / dye[cut]
    pts = [pa[cut] + tt[:, None] * (pb[cut] - pa[cut])]
    inplane = m & flat
    if inplane.any():
        pts += [pa[inplane], pb[inplane]]
    return np.concatenate(pts)[:, [0, 2]]


def _opening_polygon(ring: np.ndarray) -> np.ndarray:
    """The inner loop of a ring of cut points (module docstring): per ``CAP_RING_BINS`` angular bin about the
    ring's bbox centre the point of smallest radius, sorted by angle — the opening as a polygon (n, 2); (0, 2)
    for fewer than 3 points."""
    q = np.asarray(ring, np.float64).reshape(-1, 2)
    if len(q) < 3:
        return np.zeros((0, 2))
    c = 0.5 * (q.min(0) + q.max(0))
    d = q - c
    ang = np.arctan2(d[:, 1], d[:, 0])
    r = np.hypot(d[:, 0], d[:, 1])
    b = np.clip(((ang + math.pi) / (2.0 * math.pi) * CAP_RING_BINS).astype(int), 0, CAP_RING_BINS - 1)
    order = np.lexsort((r, b))
    first = np.concatenate([[True], b[order][1:] != b[order][:-1]])
    pick = order[first]
    pick = pick[np.argsort(ang[pick])]
    return q[pick] if len(pick) >= 3 else np.zeros((0, 2))


def _inside_polygon(pts: np.ndarray, poly: np.ndarray) -> np.ndarray:
    """Even-odd point-in-polygon test of ``pts`` (n, 2) against ``poly`` (m, 2)."""
    pts = np.asarray(pts, np.float64).reshape(-1, 2)
    inside = np.zeros(len(pts), bool)
    if len(poly) < 3 or not len(pts):
        return inside
    x, z = pts[:, 0], pts[:, 1]
    px, pz = poly[:, 0], poly[:, 1]
    qx, qz = np.roll(px, -1), np.roll(pz, -1)
    for i in range(len(poly)):
        crosses = (pz[i] > z) != (qz[i] > z)
        if not crosses.any():
            continue
        xi = px[i] + (z[crosses] - pz[i]) / (qz[i] - pz[i]) * (qx[i] - px[i])
        hit = np.zeros(len(pts), bool)
        hit[crosses] = x[crosses] < xi
        inside ^= hit
    return inside


def opening_polygon(positions: np.ndarray, faces: np.ndarray, y: float) -> np.ndarray:
    """The cross-section of a mesh at height ``y`` (its own coordinates, y up) as the inner-loop polygon (n, 2)
    of (x, z) — ``_ring_cut`` + ``_opening_polygon``; (0, 2) when the plane cuts fewer than 3 points. Used by the
    cap rule here and by ``garment_layers`` (a trouser leg tucked into a boot shaft)."""
    P = np.asarray(positions, np.float64).reshape(-1, 3)
    F = np.asarray(faces, np.int64).reshape(-1, 3)
    if not len(P) or not len(F):
        return np.zeros((0, 2))
    extent = float(np.ptp(P[:, 1]))
    return _opening_polygon(_ring_cut(P, F, float(y), 1e-9 * max(extent, 1e-12)))


def inside_polygon(points_xz: np.ndarray, polygon: np.ndarray) -> np.ndarray:
    """Even-odd test of (x, z) points against a polygon from ``opening_polygon`` (all False for an empty one)."""
    return _inside_polygon(points_xz, polygon)


def _cap_mask(p_frame: np.ndarray, faces: np.ndarray, top_raw: Optional[float],
              vamp_top_raw: Optional[float]) -> np.ndarray:
    """The cap faces (module docstring): centroid height >= ``top_raw − CAP_TOP_SHARE × (top_raw − vamp top)``
    (the cap band's floor), the face normal's up component >= ``CAP_UP_MIN``, and the centroid's (x, z) inside
    the opening — the inner loop of the ring the plane at the floor cuts out of the mesh. All False without a
    closed shaft top or without a ring at the floor."""
    F = np.asarray(faces, np.int64).reshape(-1, 3)
    if top_raw is None or not len(F):
        return np.zeros(len(F), bool)
    P = np.asarray(p_frame, np.float64).reshape(-1, 3)
    base = float(top_raw) if vamp_top_raw is None else float(vamp_top_raw)
    floor = float(top_raw) - CAP_TOP_SHARE * max(0.0, float(top_raw) - base)
    n = np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]])
    norm = np.linalg.norm(n, axis=1)
    nu = n[:, 1] / np.where(norm > 0, norm, 1.0)
    centroid = P[F].mean(1)
    band = (centroid[:, 1] >= floor) & (nu >= CAP_UP_MIN)
    if not band.any():
        return band
    poly = opening_polygon(P, F, floor)
    if not len(poly):
        return np.zeros(len(F), bool)
    return band & _inside_polygon(centroid[:, [0, 2]], poly)


def cap_faces(positions: np.ndarray, faces: np.ndarray, insole: Dict[str, Any]) -> np.ndarray:
    """Boolean mask over ``faces``: the shaft cap of a mesh measured as ``insole`` (``_cap_mask`` in the frame of
    ``insole`` with its ``shaft.top_raw`` / ``shaft.vamp_top_raw``)."""
    P = np.asarray(positions, np.float64).reshape(-1, 3)
    F = np.asarray(faces, np.int64).reshape(-1, 3)
    shaft = insole.get("shaft") or {}
    if not shaft.get("has_shaft", True):
        return np.zeros(len(F), bool)
    return _cap_mask(frame_of(insole).to_frame(P), F, shaft.get("top_raw"), shaft.get("vamp_top_raw"))


def strip_cap(positions: np.ndarray, faces: np.ndarray, insole: Dict[str, Any]) -> Tuple[np.ndarray, np.ndarray, int]:
    """``(positions, faces, removed)``: the mesh without its shaft cap (``cap_faces``); the vertices the remaining
    faces use are kept and re-indexed. The arrays come back unchanged (copies) when there is nothing to remove.
    (``footwear_source._step_insole`` filters the same mask itself to carry the UVs along.)"""
    P = np.asarray(positions, np.float64).reshape(-1, 3)
    F = np.asarray(faces, np.int64).reshape(-1, 3)
    cap = cap_faces(P, F, insole)
    removed = int(cap.sum())
    if not removed:
        return P.copy(), F.copy(), 0
    used, inverse = np.unique(F[~cap].reshape(-1), return_inverse=True)
    return P[used].copy(), inverse.reshape(-1, 3).astype(np.int64), removed


# --- hollow platform soles (INSOLE_VERSION 12) -------------------------------------------------------------------------

def _station_cuts(pf: np.ndarray, F: np.ndarray, s: float, h: float) -> np.ndarray:
    """The lateral positions (z) where the mesh's cross-section at x = ``s`` crosses the height ``h``: every face
    the plane cuts gives a segment, every segment that crosses ``h`` one z."""
    tri = pf[F]
    d = tri[:, :, 0] - s
    m = (d.min(1) < 0) & (d.max(1) > 0)
    T, dd = tri[m], d[m]
    ends = []
    for a, b in ((0, 1), (1, 2), (2, 0)):
        cr = (dd[:, a] < 0) != (dd[:, b] < 0)
        t = np.where(cr, dd[:, a] / np.where(cr, dd[:, a] - dd[:, b], 1.0), np.nan)
        ends.append(T[:, a] + t[:, None] * (T[:, b] - T[:, a]))
    E = np.stack(ends, 1)
    valid = ~np.isnan(E[:, :, 0])
    two = valid.sum(1) == 2
    E, valid = E[two], valid[two]
    if not len(E):
        return np.zeros(0)
    order = np.argsort(~valid, axis=1, kind="stable")[:, :2]
    seg = np.take_along_axis(E, order[:, :, None], axis=1)
    y0, y1 = seg[:, 0, 1], seg[:, 1, 1]
    cr = (y0 - h) * (y1 - h) < 0
    t = (h - y0[cr]) / (y1[cr] - y0[cr])
    return seg[cr, 0, 2] + t * (seg[cr, 1, 2] - seg[cr, 0, 2])


def footbed_fill(positions: np.ndarray, faces: np.ndarray) -> Optional[Dict[str, Any]]:
    """The footbed of a HOLLOW platform sole (module docstring, "Hollow platform soles"; INSOLE_VERSION 12), or None
    when the mesh is no such sole: ``{"positions": (n, 3) mesh coordinates, "faces": (m, 3) indices into them (face
    up), "heel_h_raw", "toe_h_raw", "stations"}``. Writes nothing; ``footwear_source`` appends it to the prepared mesh
    only when the analysis of the filled mesh passes."""
    P = np.asarray(positions, np.float64).reshape(-1, 3)
    F = np.asarray(faces, np.int64).reshape(-1, 3)
    if not len(F):
        return None
    frame = shoe_frame(P, F)
    L = frame.length
    if not L > 0:
        return None
    pf = frame.to_frame(P)
    used = pf[np.unique(F)]
    gx = np.linspace(0.0, L, STATIONS)
    zlo, zhi = float(used[:, 2].min()), float(used[:, 2].max())
    gz = np.linspace(zlo, zhi, max(8, int(STATIONS * (zhi - zlo) / L)))
    H = vertical_hits(pf, F, gx, gz)
    hz, hn = H[..., 0], H[..., 1]
    air = AIR_SHARE * L
    low = hz[:, :, 0]
    with np.errstate(invalid="ignore"):
        sole = ~np.isnan(low) & (hn[:, :, 0] <= DOWN_MAX)
        # the floor a ray meets first is the sole's own skin: up-facing, within AIR of the underside
        skin = sole & (hn[:, :, 1] > UP_MIN) & (hz[:, :, 1] - low <= air)
    n_sole = int(sole.sum())
    if not n_sole or skin.sum() < FOOTBED_SKIN_SHARE * n_sole:
        return None
    floor = np.where(skin, hz[:, :, 1], np.nan)

    def first_sheet(i: int, j: int) -> float:
        with np.errstate(invalid="ignore"):
            k = np.nonzero((hz[i, j] > floor[i, j] + air) & (np.abs(hn[i, j]) > UP_MIN))[0]
        return float(hz[i, j, k[0]]) if len(k) else float("nan")

    shelf = np.full(STATIONS, np.nan)
    rows = 0
    for i in range(STATIONS):
        js = np.nonzero(skin[i])[0]
        if len(js) < 8:
            continue
        rows += 1
        q = max(2, len(js) // 4)
        sides = []
        for cols in (js[:q], js[-q:]):
            v = [first_sheet(i, j) for j in cols]
            v = [x for x in v if x == x]
            if v:
                sides.append(float(np.median(v)))
        if len(sides) == 2:
            shelf[i] = min(sides)
    idx = np.nonzero(~np.isnan(shelf))[0]
    if not rows or len(idx) < FOOTBED_STATION_SHARE * rows:
        return None
    # one smooth footbed: a quadratic in x through the shelf, outliers (a lace, an eyelet, a strap) trimmed
    keep = np.ones(len(idx), bool)
    coef = np.polyfit(gx[idx], shelf[idx], 2)
    for _ in range(5):
        coef = np.polyfit(gx[idx][keep], shelf[idx][keep], 2)
        res = shelf[idx] - np.polyval(coef, gx[idx])
        spread = 1.4826 * float(np.median(np.abs(res[keep])))
        keep = np.abs(res) <= max(2.5 * spread, FOOTBED_TRIM_SHARE * L)
    h = np.polyval(coef, gx[idx])
    # hollow: the middle columns are empty between the floor and the footbed (a real stack would be hit there)
    empty, total = 0, 0
    for n_i, i in enumerate(idx):
        js = np.nonzero(skin[i])[0]
        q = max(2, len(js) // 4)
        for j in js[q:-q]:
            total += 1
            with np.errstate(invalid="ignore"):
                between = (hz[i, j] > floor[i, j] + air) & (hz[i, j] < h[n_i] - air)
            empty += int(not between.any())
    if not total or empty < FOOTBED_EMPTY_SHARE * total:
        return None
    floor_i = np.array([np.nanmedian(floor[i][skin[i]]) for i in idx])
    if float(np.median(h - floor_i)) < 2 * air:
        return None
    inset = FOOTBED_INSET_SHARE * L
    rows_v: List[np.ndarray] = []
    used_st: List[int] = []
    for n_i, i in enumerate(idx):
        z = _station_cuts(pf, F, float(gx[i]), float(h[n_i]))
        js = np.nonzero(skin[i])[0]
        zc = 0.5 * (gz[js[0]] + gz[js[-1]])
        left, right = z[z < zc], z[z > zc]
        if not len(left) or not len(right):
            continue
        zl, zr = float(left.max()) + inset, float(right.min()) - inset
        if zr - zl < 4 * inset:
            continue
        rows_v.append(np.stack([np.full(FOOTBED_COLUMNS, gx[i]), np.full(FOOTBED_COLUMNS, h[n_i]),
                                np.linspace(zl, zr, FOOTBED_COLUMNS)], axis=1))
        used_st.append(int(i))
    if len(rows_v) < 2:
        return None
    V = np.concatenate(rows_v)
    M = FOOTBED_COLUMNS
    tris = []
    for a in range(len(rows_v) - 1):
        for m in range(M - 1):
            p, q2 = a * M + m, (a + 1) * M + m
            tris += [(p, q2, p + 1), (p + 1, q2, q2 + 1)]
    T = np.asarray(tris, np.int64)
    n = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
    down = n[:, 1] < 0
    T[down] = T[down][:, [0, 2, 1]]
    return {"positions": frame.to_mesh(V), "faces": T, "stations": len(used_st),
            "heel_h_raw": float(np.polyval(coef, gx[used_st[0]])), "toe_h_raw": float(np.polyval(coef, gx[used_st[-1]])),
            "length_raw": float(L)}


def _shaft_block(pf: np.ndarray, F: np.ndarray, used: np.ndarray, gx: np.ndarray, top: np.ndarray,
                 prof: np.ndarray, cav: np.ndarray, roof: np.ndarray, seat: Optional[float], k: float,
                 L: float, top_hi: Optional[np.ndarray] = None) -> Dict[str, Any]:
    """The ``shaft`` block of insole.json (module docstring); every length raw but ``collar_h_nominal`` /
    ``upper_collar_h_nominal``. ``top_hi`` = the higher side's topline per station (``topline_stations(upper=)``)."""
    roofed = ~np.isnan(cav) & (gx > 0.5 * float(gx.max()))
    behind = gx < float(gx[roofed].min()) if roofed.any() else np.ones(len(gx), bool)
    vamp_top: Optional[float] = None
    if roofed.any():
        front = roof[gx >= float(gx[roofed].min())]
        if (~np.isnan(front)).any():
            vamp_top = float(np.nanmax(front))
    top_behind = top[behind & ~np.isnan(top)]
    collar = None if seat is None or not len(top_behind) else float(top_behind.max()) - float(seat)
    hi_behind = np.zeros(0) if top_hi is None else top_hi[behind & ~np.isnan(top_hi)]
    upper = None if seat is None or k != k or not len(hi_behind) else (float(hi_behind.max()) - float(seat)) * k
    slabs: List[Dict[str, Any]] = []
    y0 = None if seat is None else max(float(seat) + SHAFT_CLASS_M["none"] / k, vamp_top or -np.inf)
    eps = 1e-9 * max(L, 1e-12)
    if y0 is not None and len(used):
        ymax = float(used[:, 1].max())
        step = SHAFT_SLAB_SHARE * L
        n = int(math.floor((ymax - y0 + eps) / step)) + 1 if ymax >= y0 - eps else 0
        if n > 0:
            slabs = _slab_rings(pf, F, ymax - step * np.arange(n), eps, min_extent=RING_EXTENT_MIN_SHARE * L)
    closed = [s["closed"] for s in slabs]
    top_raw = next((s["y"] for s in slabs if s["closed"]), None)
    closed_share: Optional[float] = None
    if slabs:
        below = [c for s, c in zip(slabs, closed) if top_raw is not None and s["y"] <= top_raw + eps]
        closed_share = float(sum(below) / len(below)) if below else 0.0
    # a closed tube is a shaft (INSOLE_VERSION 10): when the slab rings close up to ``top_raw`` (the shaft gate's
    # closed share) and that ring stands higher than the topline's collar, the collar is the ring's — a platform sole
    # wider than the shaft keeps the shaft's walls out of the topline's 75 % lateral filter (module docstring,
    # "Platform soles")
    collar_source = "topline"
    if (top_raw is not None and seat is not None and closed_share is not None
            and closed_share >= SHAFT_GATES["shaft_closed_share"][1]
            and (collar is None or float(top_raw) - float(seat) > collar)):
        collar, collar_source = float(top_raw) - float(seat), "slab_ring"
    nominal = None if collar is None or k != k else collar * k
    cls = "none"
    if nominal is not None:
        rounded = _r(nominal)
        cls = next((name for name, limit in SHAFT_CLASS_M.items() if rounded <= limit), "overknee")
    # a low shoe has no shaft and so no cap: the closed rings above its slab floor are the tongue or the counter's
    # lip (INSOLE_VERSION 6); a wall that stands on ONE side only above ONE_WALL_SHAFT_M is still a shaft (a mesher
    # hole, refused; the bound from the distribution since INSOLE_VERSION 11)
    has_shaft = has_shaft_of(cls, upper)
    cap_removed = int(_cap_mask(pf, F, top_raw, vamp_top).sum()) if has_shaft else 0
    return {"collar_h_raw": collar, "collar_h_nominal": nominal, "collar_source": collar_source, "class": cls,
            "top_raw": top_raw,
            "vamp_top_raw": vamp_top, "slabs": slabs, "closed_share": closed_share, "cap_removed": cap_removed,
            "upper_collar_h_nominal": upper, "has_shaft": has_shaft}


def has_shaft_of(cls: Optional[str], upper_nominal: Optional[float]) -> bool:
    """Whether a shoe has a shaft the shaft gates judge, the cap rule reads and the boot width cap applies to: its
    shaft class is not ``none``, or its HIGHER side's collar (``upper_collar_h_nominal``) stands above
    ``ONE_WALL_SHAFT_M`` — one wall standing alone that high is a boot with a mesher hole (refused by the shaft gate).
    Until INSOLE_VERSION 10 the bound was the ``none`` class's 7 cm; measured on every stored shoe (2026-11-25) a low
    shoe's higher side is a heel tab or a tongue up to 8.8 cm (Kai's sneakers), a real boot's collar 11.5 – 32 cm."""
    if cls not in (None, "none"):
        return True
    return upper_nominal is not None and _r(upper_nominal) > ONE_WALL_SHAFT_M


# --- analysis ---------------------------------------------------------------------------------------------------------

def _underside_stations(H: np.ndarray) -> np.ndarray:
    """Per station the underside height ``b_i``: median of the lowest hits over the middle 50 % of the station's
    footprint columns (NaN where fewer than 4 footprint columns), matching ``_measure``'s ``bottom``."""
    low = H[:, :, 0, 0]
    footprint = ~np.isnan(low)
    b = np.full(H.shape[0], np.nan)
    for i in range(H.shape[0]):
        js = np.nonzero(footprint[i])[0]
        if len(js) < 4:
            continue
        c = _middle(js)
        if len(c):
            b[i] = float(np.median(low[i, c]))
    return b


def _solid_insole(pf: np.ndarray, F: np.ndarray, gx: np.ndarray, gz: np.ndarray, H: np.ndarray,
                  L: float) -> Tuple[np.ndarray, np.ndarray]:
    """Synthetic ``(ins, roof)`` for a flat solid mesh (INSOLE_VERSION 15): ``s = ground + SOLID_STACK_M / k`` over
    stations ``x`` in ``[SOLID_HEEL_INSET_SHARE * L, (1 - SOLID_TOE_INSET_SHARE) * L]`` (heel = x 0) in every footprint
    column that has a hit above ``s + AIR_SHARE * L`` (``roof`` = the lowest such hit) or lies inside an uncapped
    closed shaft tube's opening (``roof`` = NaN, after ``strip_cap`` removed the shaft lid); NaN outside."""
    nx, nz = H.shape[:2]
    ins = np.full((nx, nz), np.nan)
    roof = np.full((nx, nz), np.nan)
    if not L > 0:
        return ins, roof
    b = _underside_stations(H)
    if np.isnan(b).all():
        return ins, roof
    k = NOMINAL_LENGTH_M / L
    s = float(np.nanmin(b)) + SOLID_STACK_M / k
    air = AIR_SHARE * L
    hz = H[..., 0]
    footprint = ~np.isnan(hz[:, :, 0])
    in_span = ((gx >= SOLID_HEEL_INSET_SHARE * L) & (gx <= (1.0 - SOLID_TOE_INSET_SHARE) * L))[:, None]
    with np.errstate(invalid="ignore"):
        above = np.where(hz > s + air, hz, np.nan)
        has_roof = footprint & in_span & np.any(~np.isnan(above), axis=2)
    if has_roof.any():
        ins[has_roof] = s
        roof[has_roof] = np.nanmin(above[has_roof], axis=1)
    unroofed = footprint & in_span & ~has_roof
    if unroofed.any() and len(F):
        used = pf[np.unique(F)]
        front = roof[gx > 0.5 * float(gx.max())] if len(gx) else np.zeros(0)
        vamp_top = float(np.nanmax(front)) if front.size and (~np.isnan(front)).any() else None
        y0 = max(s + SHAFT_CLASS_M["none"] / k, vamp_top if vamp_top is not None else -np.inf)
        eps = 1e-9 * max(L, 1e-12)
        ymax = float(used[:, 1].max())
        step = SHAFT_SLAB_SHARE * L
        n = int(math.floor((ymax - y0 + eps) / step)) + 1 if ymax >= y0 - eps else 0
        if n > 0:
            slabs = _slab_rings(pf, F, ymax - step * np.arange(n), eps, min_extent=RING_EXTENT_MIN_SHARE * L)
            top_raw = next((sl["y"] for sl in slabs if sl["closed"]), None)
            below = [sl["closed"] for sl in slabs if top_raw is not None and sl["y"] <= top_raw + eps]
            closed_share = float(sum(below) / len(below)) if below else 0.0
            if top_raw is not None and closed_share >= SHAFT_GATES["shaft_closed_share"][1]:
                base = float(top_raw) if vamp_top is None else float(vamp_top)
                floor = float(top_raw) - CAP_TOP_SHARE * max(0.0, float(top_raw) - base)
                poly = opening_polygon(pf, F, floor)
                if len(poly) >= 3:
                    c = 0.5 * (poly.min(0) + poly.max(0))
                    d = poly - c
                    r = np.hypot(d[:, 0], d[:, 1])
                    poly_eps = c + d * ((r + EDGE_EPS_SHARE * L) / np.where(r > 0, r, 1.0))[:, None]
                    ui, uj = np.nonzero(unroofed)
                    inside = _inside_polygon(np.stack([gx[ui], gz[uj]], axis=1), poly_eps)
                    ins[ui[inside], uj[inside]] = s
    return ins, roof


def _measure(P: np.ndarray, F: np.ndarray, frame: ShoeFrame, solid: bool = False) -> Dict[str, Any]:
    """Every measurement in ``frame`` (raw units); ``flip`` = the insole says the heel is the other end (always
    False when ``solid``)."""
    L = frame.length
    pf = frame.to_frame(P)
    used = pf[np.unique(F)]
    gx = np.linspace(0.0, L, STATIONS)
    zlo, zhi = float(used[:, 2].min()), float(used[:, 2].max())
    nzc = max(8, int(STATIONS * (zhi - zlo) / L)) if L > 0 else 8
    gz = np.linspace(zlo, zhi, nzc)
    H = vertical_hits(pf, F, gx, gz)
    # the topline first: it seeds the tracking (``_seed_open``); rounded as insole.json stores it, so ``insole_map``
    # rebuilds the same map from the stored topline
    top_hi = np.full(len(gx), np.nan)
    top, zp, zn = topline_stations(pf, F, gx, upper=top_hi)
    ins, roof = _solid_insole(pf, F, gx, gz, H, L) if solid else _track(H, L, _stored(top))
    air = AIR_SHARE * L

    footprint = ~np.isnan(H[:, :, 0, 0])
    n_fp = int(footprint.sum())
    found = ~np.isnan(ins)
    # the outsole footprint: the columns whose lowest hit faces down (module docstring); cover and outline over it
    low = H[:, :, 0, 0]
    with np.errstate(invalid="ignore"):
        sole = footprint & (H[:, :, 0, 1] <= DOWN_MAX)
    n_sole = int(sole.sum())
    insole_cover = float((found & sole).sum() / n_sole) if n_sole else 0.0
    footprint_ground = float(n_sole / n_fp) if n_fp else 0.0

    prof = np.full(STATIONS, np.nan)
    cav = np.full(STATIONS, np.nan)
    mid_z = np.full(STATIONS, np.nan)
    # the sole's underside under the profile (the same middle columns): the flip reads the stack height above it
    bottom = np.full(STATIONS, np.nan)
    for i in range(STATIONS):
        js = np.nonzero(found[i])[0]
        if len(js) < 4:
            continue
        c = _middle(js)
        if not len(c):
            continue
        prof[i] = float(np.median(ins[i, c]))
        bottom[i] = float(np.median(low[i, c]))
        mid_z[i] = float(np.median(gz[c]))
        r = roof[i, c] - ins[i, c]
        if np.mean(~np.isnan(r)) > 0.5:
            cav[i] = float(np.nanmedian(r))

    k = NOMINAL_LENGTH_M / L if L > 0 else float("nan")
    p_heel = _interp(PITCH_HEEL_SHARE * L, gx, prof)
    p_toe = _interp((1.0 - PITCH_HEEL_SHARE) * L, gx, prof)
    b_heel = _interp(PITCH_HEEL_SHARE * L, gx, bottom)
    b_toe = _interp((1.0 - PITCH_HEEL_SHARE) * L, gx, bottom)
    # the insole overrides the silhouette's heel only on a clear rise of the STACK — the insole over the sole's
    # underside (FLIP_MIN_SHARE, INSOLE_VERSION 9): a toe spring lifts the underside with the insole, a heel does not
    flip = (not solid and p_heel is not None and p_toe is not None and b_heel is not None and b_toe is not None
            and (p_toe - b_toe) - (p_heel - b_heel) >= FLIP_MIN_SHARE * L)

    # vamp cover: forefoot footprint cells with a hit above the insole (a cell without its own
    # insole is judged against the station profile, interpolated where the station has none)
    ref = np.where(found, ins, np.nan)
    fill = np.isnan(ref)
    if fill.any() and (~np.isnan(prof)).any():
        ok = ~np.isnan(prof)
        ref = np.where(fill, np.interp(gx, gx[ok], prof[ok])[:, None], ref)
    fore = footprint & (gx >= BALL_SHARE * L)[:, None]
    with np.errstate(invalid="ignore"):
        covered = np.any(H[..., 0] > (ref + 0.25 * air)[..., None], axis=2)
    n_fore = int(fore.sum())
    vamp_cover = float((covered & fore).sum() / n_fore) if n_fore else 0.0

    # footprint outline: per station the lateral extent of the outsole cells
    left, right = [], []
    for i in range(STATIONS):
        js = np.nonzero(sole[i])[0]
        if len(js):
            left.append([gx[i], gz[js.min()]])
            right.append([gx[i], gz[js.max()]])
    outline = left + right[::-1]

    # cavity end: the first roofed station in front of the ball lower than the toes
    valid = np.nonzero(~np.isnan(prof))[0]
    cavity_end = float(gx[valid[-1]]) if len(valid) else None
    if len(valid) and k == k:
        for i in range(STATIONS):
            if gx[i] >= BALL_SHARE * L and not np.isnan(cav[i]) and cav[i] * k < CAVITY_MIN_M:
                cavity_end = float(gx[i])
                break

    # sole contacts
    contacts: Dict[str, Optional[List[float]]] = {"heel_tip": None, "ball": None, "toe_tip": None}
    if n_fp:
        ground = footprint & (low <= np.nanmin(low) + GROUND_SHARE * L)
        band = CONTACT_BAND_SHARE * L
        X = np.broadcast_to(gx[:, None], low.shape)
        Z = np.broadcast_to(gz[None, :], low.shape)
        rear = ground & (X < 0.5 * L)
        if rear.any():
            sel = rear & (X <= X[rear].min() + band)
            contacts["heel_tip"] = [float(X[sel].mean()), float(low[sel].mean()), float(Z[sel].mean())]
        ball = ground & (np.abs(X - BALL_SHARE * L) <= band)
        if ball.any():
            contacts["ball"] = [float(X[ball].mean()), float(low[ball].mean()), float(Z[ball].mean())]
        else:
            i = int(np.argmin(np.abs(gx - BALL_SHARE * L)))
            js = np.nonzero(footprint[i])[0]
            if len(js):
                j = int(js[np.argmin(np.abs(gz[js] - gz[js].mean()))])
                contacts["ball"] = [float(gx[i]), float(low[i, j]), float(gz[j])]
        i_toe = int(np.nonzero(footprint.any(axis=1))[0].max())
        js = np.nonzero(footprint[i_toe])[0]
        contacts["toe_tip"] = [float(gx[i_toe]), float(low[i_toe, js].min()), float(gz[js].mean())]

    # nominal numbers
    seat = _interp(HEEL_SEAT_M / k, gx, prof) if k == k else None
    ball_h = _interp(BALL_SHARE * L, gx, prof)
    pitch = shank = None
    if p_heel is not None and ball_h is not None:
        pitch = math.degrees(math.atan2(p_heel - ball_h, (BALL_SHARE - PITCH_HEEL_SHARE) * L))
    if seat is not None:
        span = (gx >= HEEL_SEAT_M / k) & (gx <= BALL_SHARE * L)
        idx = np.nonzero(span & ~np.isnan(prof))[0]
        if len(idx) >= 2:
            slopes = np.degrees(np.arctan2(np.diff(prof[idx]), np.diff(gx[idx])))
            shank = float(np.median(slopes))
    nominal = {
        "k": k,
        "heel_seat_h_m": None if seat is None else seat * k,
        "insole_ball_h_m": None if ball_h is None else ball_h * k,
        "heel_rise_m": None if seat is None or ball_h is None else (seat - ball_h) * k,
        "pitch_deg": pitch,
        "shank_slope_deg": shank,
    }

    # opening: stations whose side walls (the lower one) rise AIR above the insole
    with_prof = ~np.isnan(prof)
    with np.errstate(invalid="ignore"):
        walls = with_prof & (top - prof >= air)
    opening_share = float(walls.sum() / with_prof.sum()) if with_prof.any() else 0.0
    shaft = _shaft_block(pf, F, used, gx, top, prof, cav, roof, seat, k, L, top_hi)
    has_shaft = bool(shaft["has_shaft"])
    # open footwear (A189): the toe zone's roofed share, the heel zone's walled share, the stations with anything
    # above the insole — a shoe without a shaft whose toes or heel stand free is OPEN and judged by OPEN_GATES
    toe_zone = footprint & (gx >= TOE_FROM_SHARE * L)[:, None]
    toe_cover = float((covered & toe_zone).sum() / toe_zone.sum()) if toe_zone.any() else 0.0
    heel_zone = with_prof & (gx <= HEEL_WALL_SHARE * L)
    heel_wall = float((walls & heel_zone).sum() / heel_zone.sum()) if heel_zone.any() else 0.0
    strapped = with_prof & ((covered & footprint).any(axis=1) | walls)
    strap_share = float(strapped.sum() / with_prof.sum()) if with_prof.any() else 0.0
    toe_open, heel_open = toe_cover < OPEN_TOE_MAX, heel_wall < OPEN_HEEL_MAX
    low_vamp = vamp_cover < INSOLE_GATES["vamp_cover"][1]
    kind = KIND_OPEN if not has_shaft and (toe_open or heel_open) else KIND_CLOSED
    # a real insole is one continuous surface; a mesh closed over part of its opening reads its lid as "insole" and
    # jumps from the lid down into the rest of the opening
    pv = prof[with_prof]
    insole_step = float(np.abs(np.diff(pv)).max() / L) if len(pv) >= 2 and L > 0 else 0.0
    open_block = {"toe_cover": toe_cover, "heel_wall": heel_wall, "strap_share": strap_share,
                  "insole_step": insole_step,
                  "toe_open": bool(toe_open), "heel_open": bool(heel_open), "low_vamp": bool(low_vamp)}
    if kind == KIND_OPEN and not solid:
        # vamp_cover / opening_share describe a closed upper: kept at the top level of insole.json, not in the gates
        metrics = {"insole_cover": insole_cover, "strap_share": strap_share, "insole_step": insole_step,
                   "shaft_closed_share": None, "overknee": None}
        ok, reasons = check_gates(metrics, OPEN_GATES, optional=("shaft_closed_share", "overknee"))
        refusal = None
        if not ok:
            failed = {r.split(" ")[0].rstrip(":") for r in reasons}
            refusal = (INSOLE_REFUSED if "insole_cover" in failed else SOLID_REFUSED if "insole_step" in failed
                       else STRAPLESS_REFUSED)
    else:
        low_cut = not solid and not has_shaft and low_vamp
        if low_cut:
            metrics = {"insole_cover": insole_cover, "opening_share": opening_share, "insole_step": insole_step,
                       "shaft_closed_share": None, "overknee": None}
            closed_gates = {"insole_cover": INSOLE_GATES["insole_cover"],
                            "opening_share": INSOLE_GATES["opening_share"],
                            "insole_step": OPEN_GATES["insole_step"], **SHAFT_GATES}
        else:
            metrics = {"insole_cover": insole_cover, "vamp_cover": vamp_cover, "opening_share": opening_share,
                       "shaft_closed_share": shaft["closed_share"] if has_shaft else None,
                       "overknee": shaft["collar_h_nominal"] if has_shaft else None}
            closed_gates = {**INSOLE_GATES, **SHAFT_GATES}
        ok, reasons = check_gates(metrics, closed_gates, optional=tuple(SHAFT_GATES))
        refusal = None
        if solid and kind != KIND_CLOSED:
            ok = False
            if not reasons:
                reasons = ["kind: open shoe cannot use solid fallback"]
        if not ok:
            failed = {r.split(" ")[0].rstrip(":") for r in reasons}
            refusal = next((text for key, text in (("insole_cover", INSOLE_REFUSED), ("opening_share", SOLID_REFUSED),
                                                   ("insole_step", SOLID_REFUSED), ("vamp_cover", OPEN_REFUSED),
                                                   ("overknee", OVERKNEE_REFUSED),
                                                   ("shaft_closed_share", SHAFT_OPEN_REFUSED)) if key in failed),
                           OPEN_REFUSED)

    finite_top = top[~np.isnan(top)]
    # overlay polylines in the mesh's own coordinates
    pi = np.nonzero(~np.isnan(prof))[0]
    insole_line = frame.to_mesh(np.stack([gx[pi], prof[pi], mid_z[pi]], axis=1)) if len(pi) else np.zeros((0, 3))
    ti = np.nonzero(~np.isnan(top))[0]
    ring = np.concatenate([np.stack([gx[ti], top[ti], zp[ti]], axis=1),
                           np.stack([gx[ti], top[ti], zn[ti]], axis=1)[::-1]]) if len(ti) else np.zeros((0, 3))
    topline_line = frame.to_mesh(ring) if len(ring) else ring

    return {
        "flip": flip,
        "length_raw": L,
        "stations": gx,
        "lateral": gz,
        "profile": prof,
        "topline": top,
        "cavity": cav,
        "footprint_outline": outline,
        "footprint_ground": footprint_ground,
        "insole_cover": insole_cover,
        "vamp_cover": vamp_cover,
        "opening_share": opening_share,
        "kind": kind,
        "open": open_block,
        "cavity_end_x": cavity_end,
        # the boot split's shaft height (``footwear_fit``): the topline's highest point, or the closed ring's when it
        # gave the collar (INSOLE_VERSION 10)
        "shaft_h_raw": (max(float(finite_top.max()) if len(finite_top) else -np.inf, float(shaft["top_raw"]))
                        if shaft.get("collar_source") == "slab_ring"
                        else float(finite_top.max()) if len(finite_top) else None),
        "shaft": shaft,
        "contacts": contacts,
        "nominal": nominal,
        "gates": {"ok": ok, "reasons": reasons, **metrics, "refusal": refusal},
        "overlay": {"insole": insole_line, "topline": topline_line},
    }


def analyse_arrays(positions: np.ndarray, faces: np.ndarray) -> Dict[str, Any]:
    """The ``insole.json`` content of a shoe mesh (module docstring): measured in the provisional
    frame, measured again in the flipped frame when the silhouette is ambiguous and the stack says
    the heel is the other end."""
    P = np.asarray(positions, np.float64).reshape(-1, 3)
    F = np.asarray(faces, np.int64).reshape(-1, 3)
    frame = shoe_frame(P, F)
    res = _measure(P, F, frame)
    flipped = bool(res.pop("flip")) and frame.end_ratio < SILHOUETTE_CLEAR_RATIO
    if flipped:
        frame = frame.flipped()
        res = _measure(P, F, frame)
        res.pop("flip")
    out: Dict[str, Any] = {
        "version": INSOLE_VERSION,
        "frame": {"origin": frame.origin, "x_axis": frame.x_axis, "up": frame.up, "z_axis": frame.z_axis,
                  "length": frame.length, "flipped": flipped},
        **res,
    }
    return _r_tree(out)


def analyse_solid_arrays(positions: np.ndarray, faces: np.ndarray) -> Optional[Dict[str, Any]]:
    """Synthetic-insole fallback analysis of a flat solid shoe mesh (module docstring, "Solid meshes";
    INSOLE_VERSION 15): ``None`` when the underside is not flat (``SOLID_FLAT_MAX_M`` across 0.15–0.85 L in the
    silhouette frame — heeled and wedge shoes are excluded), else the ``analyse_arrays`` output measured with
    ``solid=True`` (``frame.flipped`` False, normal closed gates, refused unless ``kind == "closed"``) plus
    ``"solid": {"stack_m": SOLID_STACK_M, "underside_rise_m": rise_m}``."""
    P = np.asarray(positions, np.float64).reshape(-1, 3)
    F = np.asarray(faces, np.int64).reshape(-1, 3)
    if not len(F):
        return None
    frame = shoe_frame(P, F)
    L = frame.length
    if not L > 0:
        return None
    pf = frame.to_frame(P)
    used = pf[np.unique(F)]
    gx = np.linspace(0.0, L, STATIONS)
    zlo, zhi = float(used[:, 2].min()), float(used[:, 2].max())
    nzc = max(8, int(STATIONS * (zhi - zlo) / L))
    gz = np.linspace(zlo, zhi, nzc)
    H = vertical_hits(pf, F, gx, gz)
    b = _underside_stations(H)
    span = (gx >= 0.15 * L) & (gx <= 0.85 * L) & ~np.isnan(b)
    if not span.any():
        return None
    ground = float(np.nanmin(b))
    k = NOMINAL_LENGTH_M / L
    rise_m = float(np.max(b[span]) - ground) * k
    if _r(rise_m) > SOLID_FLAT_MAX_M:
        return None
    res = _measure(P, F, frame, solid=True)
    res.pop("flip")
    out: Dict[str, Any] = {
        "version": INSOLE_VERSION,
        "frame": {"origin": frame.origin, "x_axis": frame.x_axis, "up": frame.up, "z_axis": frame.z_axis,
                  "length": frame.length, "flipped": False},
        "solid": {"stack_m": SOLID_STACK_M, "underside_rise_m": rise_m},
        **res,
    }
    return _r_tree(out)


def _r_tree(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: _r_tree(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)) and v and all(isinstance(x, (dict, list, tuple, np.ndarray)) for x in v):
        return [_r_tree(x) for x in v]
    return _r(v)


def analyse(prepared_glb: bytes) -> Dict[str, Any]:
    """``analyse_arrays`` of a prepared shoe GLB (all primitives, node transforms ignored)."""
    from app.core import glb_mesh
    positions, faces = glb_mesh.static_arrays(prepared_glb)[:2]
    return analyse_arrays(positions, faces)


def frame_of(insole: Dict[str, Any]) -> ShoeFrame:
    """The ``ShoeFrame`` an ``insole.json`` was measured in."""
    f = insole["frame"]
    return ShoeFrame(origin=np.asarray(f["origin"], np.float64), x_axis=np.asarray(f["x_axis"], np.float64),
                     up=np.asarray(f["up"], np.float64), z_axis=np.asarray(f["z_axis"], np.float64),
                     length=float(f["length"]))


def _stored(values: Any) -> np.ndarray:
    """``values`` as ``insole.json`` stores them (``_r``: 7 decimals, NaN for None), back as a float array."""
    return np.array([np.nan if v is None else float(v) for v in _r(np.asarray(values, np.float64))], np.float64)


def insole_map(positions: np.ndarray, faces: np.ndarray, insole: Dict[str, Any]) -> np.ndarray:
    """The tracked insole height per cell, ``(stations, lateral)`` in the frame of ``insole`` (raw units, NaN
    where none) — the map ``analyse_arrays`` measured from, rebuilt from the same mesh, frame, grid and stored
    topline (the open seed, INSOLE_VERSION 8) — the fit reads the insole's lateral extent per station from it;
    ``insole.json`` keeps only the profile."""
    frame = frame_of(insole)
    gx = np.asarray(insole["stations"], np.float64)
    gz = np.asarray(insole["lateral"], np.float64)
    pf = frame.to_frame(np.asarray(positions, np.float64).reshape(-1, 3))
    F = np.asarray(faces, np.int64).reshape(-1, 3)
    hits = vertical_hits(pf, F, gx, gz)
    if insole.get("solid"):
        return _solid_insole(pf, F, gx, gz, hits, frame.length)[0]
    stored = insole.get("topline")
    top = _stored(stored) if stored is not None and len(stored) == len(gx) else _stored(topline_stations(pf, F, gx)[0])
    return _track(hits, frame.length, top)[0]
