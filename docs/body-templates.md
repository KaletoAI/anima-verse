# Body templates — package format, search paths, and licensing

A body template provides the static rest mesh, single-tile UV layout, Mixamo skinning weights, rest skeleton, sparse joint regressor, and symmetry map consumed by template-based character fitting and baking. Discovery, manifest validation, lazy array loading, and topology verification live in `app/core/body_templates.py`, backed by `app.core.paths.get_body_templates_dirs()`. Checked invariants live in `scripts/smoke_body_template.py`.

## 1. Search locations and precedence

`app.core.paths.get_body_templates_dirs()` returns `[repo_dir, instance_dir]` in priority order:

1. **Repository packages (`shared/models/body_templates/<template_id>/`, `source = "repo"`):**
   Tracked in git and shipped with every checkout. Only freely redistributable packages (`license.redistributable: true`, such as `hm08_anny_frozen` under `CC0-1.0`) may live here.
2. **Instance packages (`<instance>/body_templates/<template_id>/`, `source = "instance"`):**
   Installation-local packages inside the gitignored `<instance>/` directory. Used for private or non-redistributable templates owned by the operator.
   - `BODY_TEMPLATES_DIR` overrides **only** this second slot (test-only override, following the same rule as `ANIMATION_CLIPS_DIR`).
   - When neither `BODY_TEMPLATES_DIR` is set nor an instance directory has been initialised, only `[repo_dir]` is scanned so standalone scripts can load the shipped templates without an instance.

**Precedence:** When both locations contain a package with the same `template_id`, the repository package (`source = "repo"`) wins and a warning is logged once per shadowed directory.

## 2. Package format (pure data)

Each package is a directory `<root>/<template_id>/` containing **static data only**:

- `template.json` — package manifest (validated before registration; malformed or incomplete packages are skipped with a warning).
- `template.npz` — compressed NumPy archive (`np.savez_compressed`) containing the frozen rest mesh, UVs, skinning weights, skeleton, joint regressor, and symmetry map.
- `shape_basis.npz` *(optional, when `capabilities.shape_basis` is `true`)* — compressed NumPy archive containing the pre-exported shape-space basis deltas on the control cage, piecewise-linear phenotype anchor tables, and cage skeleton regressor (zero `torch` runtime dependency).
- `subdiv.npz` *(optional, when `capabilities.shape_basis` is `true`)* — compressed sparse CSR Catmull-Clark limit-surface matrix (`50,122 × 12,532` for `hm08_anny_frozen`) and eye/mouth cavity closure indices.
- `LICENSE.md` — human-readable license and upstream attribution notice (shipped with redistributable packages).

**No executable code:** `app/core/body_templates.py` never imports or executes `.py` files from a package directory, and always opens `*.npz` archives with `np.load(..., allow_pickle=False)`.

### `template.json` fields

```json
{
  "template_id": "hm08_anny_frozen",
  "template_version": "b1g.3",
  "topology_id": "21f637efc61a162811aab047301979a0dc459a05f52224effe990973814478cf",
  "vertex_count": 50122,
  "joint_count": 52,
  "rig": "mixamo",
  "capabilities": {
    "uv_atlas": true,
    "joint_regressor": true,
    "symmetry": true,
    "fingers": true,
    "shape_basis": true
  },
  "files": {
    "template.npz": "<64-char sha256>",
    "shape_basis.npz": "<64-char sha256>",
    "subdiv.npz": "<64-char sha256>"
  },
  "license": {
    "spdx": "CC0-1.0",
    "redistributable": true,
    "attribution": "...",
    "nsfw_allowed": true
  }
}
```

Required fields: `template_id`, `template_version`, `topology_id` (64-char hex SHA-256), `vertex_count` (`> 0`), `joint_count` (`> 0`), `rig`, `license` (`license.spdx` and boolean `license.redistributable`), plus an existing `template.npz`. Optional fields (`capabilities`, `files`, `license.attribution`, `license.nsfw_allowed`) are type-checked when present; every filename listed in `files` must exist inside the package directory and match its declared SHA-256 digest (`verify_files`, `load_companion_arrays`).

### `template.npz` array selection (`hm08_anny_frozen`)

Inspection of the B1g build archive (`15` keys) retained the `14` numeric/string arrays needed by fitting and baking (omitting only the redundant 0-D string scalar `topology_id`, which lives in `template.json` and is recomputed by `verify_topology`):

| Key | Shape (`hm08_anny_frozen`) | Dtype | Role in Fit / Bake |
|---|---|---|---|
| `V0` | `(50122, 3)` | `float64` | Neutral rest-pose vertex positions in metres (Z-up, bilaterally symmetric) |
| `F` | `(100240, 3)` | `int32` | Triangle vertex indices (`0..V-1`) |
| `FL` | `(100240, 3)` | `int32` | Triangle face-corner loop indices (`0..L-1`) into `UV` |
| `UV` | `(300720, 2)` | `float32` | Per-loop UV coordinates in `[0, 1]^2` |
| `W52` | `(50122, 52)` | `float32` | Linear blend skinning weights across the `J = 52` rig joints (row sum `1.0`) |
| `bone_names` | `(52,)` | `<U26` | Canonical `mixamorig:*` joint names aligned with `W52` columns |
| `parent_idx` | `(52,)` | `int32` | Parent joint index per joint (`-1` for root `mixamorig:Hips`) |
| `J0_head` | `(52, 3)` | `float64` | Rest-pose joint head positions in metres |
| `J0_tail` | `(52, 3)` | `float64` | Rest-pose joint tail positions in metres |
| `R0_world` | `(52, 3, 3)` | `float64` | Rest-pose joint world rotation matrices |
| `rolls` | `(52,)` | `float64` | Rest-pose Blender `EditBone` roll angles in radians |
| `R_J_idx` | `(52, 256)` | `int32` | Sparse joint-head regressor support vertex indices per joint |
| `R_J_w` | `(52, 256)` | `float64` | Sparse joint-head regressor weights (`einsum("jk,jki->ji", R_J_w, V[R_J_idx])`) |
| `R_Jout_idx` | `(52, 256)` | `int32` | *(optional, b1g.2+)* Output-skeleton regressor support (same support as `R_J_idx`) |
| `R_Jout_w` | `(52, 256)` | `float64` | *(optional, b1g.2+)* Output-skeleton regressor weights; rows sum to 1 |
| `chest_region_w` | `(50122, 2)` | `float32` | *(optional, b1g.3+)* Chest-pair region, columns left / right: Anny's CC0 skin weights of its two chest bones, subdivided onto the template vertices. `template_fit/regions.py` looks it up by UV on a finished model and hands the extension-bone script the pair's outline and rear limit, instead of measuring them from the surface |
| `sym_mirror_idx` | `(50122,)` | `int32` | Bilateral X-mirror vertex permutation (`sym_mirror_idx[sym_mirror_idx] == arange(V)`); vertex structural grouping (no separate region-mask arrays were present in the B1g build) |

### Topology digest (`topology_id`)

`topology_id` pins the mesh connectivity, UV indexing, UV atlas, and skinning weights:

```text
SHA-256( int32_le(F) || int32_le(FL) || float32_le(UV) || float32_le(W52) )
```

`verify_topology(tpl)` loads `template.npz` (lazily cached by `(resolved_path, mtime_ns)` via `load_arrays(tpl)`) and compares the recomputed digest to `tpl.topology_id`.

## 3. License block

Every `template.json` carries a `license` object:

- `spdx` (`str`, required): SPDX identifier (e.g. `"CC0-1.0"`) or `"LicenseRef-..."` for custom terms.
- `redistributable` (`bool`, required): `true` only if the package and assets baked from it may be freely redistributed with the repository. `is_redistributable(tpl)` checks `license.get("redistributable") is True` (fail-closed).
- `attribution` (`str`, optional): upstream copyright and attribution summary.
- `nsfw_allowed` (`bool`, optional): whether the upstream asset license permits adult character content in external user configurations.

## 4. Private packages must never enter the repository

Non-redistributable, proprietary, or research-only body templates (`license.redistributable: false`) **must never be placed under `shared/models/body_templates/` or committed to git**:

- Install private packages exclusively under `<instance>/body_templates/<template_id>/` (`<instance>/` is gitignored).
- `scripts/smoke_body_template.py` enforces repository hygiene by failing if restricted third-party template names appear anywhere in `git ls-files` or the `shared/models/` working tree, or if any `*.npz` file exists under `shared/models/body_templates/` other than the `*.npz` archives explicitly registered with SHA-256 digests in `template.json` of repository packages.

## 5. Fit

`app/core/template_fit/` fits an unrigged A-pose character GLB (given its target profile height in metres) onto a frozen body template such as `hm08_anny_frozen`, unposes the fitted mesh into the canonical Mixamo T-pose, and bakes 4096×4096 PBR textures into a validated 52-joint Mixamo GLB. Checked invariants live in `scripts/smoke_template_fit.py`.

### Pipeline stages

1. **Target preparation (`app/core/template_fit/prepare.py`):**
   Reads the unrigged GLB in Z-up metres, scales uniformly to `height_m` with soles grounded at `z = 0` and XY centred at `(0, 0)`, filters out internal double-wall cavities via a 32-ray Fibonacci-hemisphere Numba BVH visibility test (rescuing inverted outer faces), welds the outer skin, and draws 250,000 area-weighted oriented surface samples `(SV, SN)`.
2. **Pure-NumPy shape-space & pose initialization (`app/core/template_fit/shape_init.py`):**
   Evaluates `shape_basis.npz` (12,532-vertex control-cage deltas, piecewise-linear phenotype anchor tables, symmetrized SFW local shape groups, and 163-bone cage regressor) and optimizes global scale/pose, 67 active rig rotations (locking metacarpals so the palm stays rigid for Mixamo unposing), 11 phenotypes, and 169 local groups via analytical vector-Jacobian products and 4-stage Adam — without PyTorch. Closes eye/mouth caps, projects directly onto the 50,122-vertex template topology through `S_cc` (`subdiv.npz`), relaxes any micro self-intersections (`X_init_fixed`), and extracts initial 52-joint Mixamo pose rotations `R_pose` via weighted Kabsch registration. A hand that slipped onto the wrong fingers (index finger beyond 23°, wrist beyond 45°; the surface distance hardly shows it) is reset to the mirror of the sound hand and refitted, and the result with the lower loss is kept (`rig_metrics.shape_init.hand_restart`).
   - `shape_basis.npz` is exported offline once via `scripts/export_anny_shape_basis.py` (which requires an external `torch` + `anny` environment, strictly uses `topology="makehuman"`, excludes genital/nipple/bulge targets, and verifies `< 1e-5 m` parity against `anny.Anny`).
3. **Cotangent-ARAP fit, Inverse LBS & joint regression (`app/core/template_fit/fit.py`):**
   - Runs 5-stage area-balanced, normal-guided Cotangent-ARAP non-rigid ICP starting directly from `X_init_fixed`, with cleft guards at the axilla and groin.
   - Unposes `X_posed` into the canonical T-pose `X_rest`: keeps `Hips..Head` upright (`R = I`), aligns clavicles (`Shoulder -> Arm`) without axial roll, aligns limb segments, constructs an orthonormal palm triad (`Hand -> HandMiddle1`, `HandIndex1 -> HandPinky1`) followed by proximal-to-distal phalanx straightening across all 30 finger joints, unposes `Foot`/`ToeBase` purely around world `Z` so soles stay flat on `z = 0`, and applies damped-SVD polar inverse LBS (`Sigma^-0.45` around weighted joint pivots) to prevent shoulder/chest volume inflation (keeping rest volume within `±1.5 %` of target volume).
   - Evaluates the template's output regressor (`R_Jout_idx`, `R_Jout_w`; falls back to `R_J_idx`, `R_J_w`) on `X_rest` to obtain `J_rest`, preserving canonical rest bone axes from `R0_world`. The fit itself (pose estimate, unposing pivots, region masks) keeps `R_J` and `J0_head`.
   - **b1g.2 output skeleton.** The `R_J` skeleton of b1g.1 put the hip joints at 0.125 x height apart and Hips about 5 cm low; clips, extension-bone anchors (`anchor_bone: Hips` + offset) and the garment builder are measured against the mesh-mia skeleton. `R_Jout` re-places Hips, Spine1, Spine2, Neck, Head, both Up-Legs and both Shoulders by the mean height-normalised offset between the `R_J` joints and the mesh-mia joints of three characters (similarity-aligned on the torso, left/right mirrored), applied as the minimum-norm change of each row on its `R_J` support. Leave-one-out error on those joints 2-17 mm (was 16-61 mm). Limb joints are unchanged: the mesh-mia limb joints disagree between characters by more than the offset.
4. **4096² texture bake & Mixamo GLB export (`app/core/template_fit/bake.py`, `app/blender/scripts/template_bake.py`):**
   Invokes Blender headlessly through `app.blender.runner.run("template_bake", ...)`: bakes `4096 × 4096` sRGB Albedo, non-color ORM (Roughness/Metallic), and OpenGL tangent-space Normal maps from the normalized source GLB onto the posed template surface with pyramid pull-push texel inpainting, switches the mesh to `X_rest` and the 52-joint `TArmature` to `J_rest` with exact `rolls`, and exports a self-contained Mixamo `.glb`.

### Public API & mandatory gates

```python
from pathlib import Path
from app.core.template_fit import bake_body, fit_body, save_fit_artifact

result = fit_body(Path("character_unrigged.glb"), height_m=1.70, template_id="hm08_anny_frozen")
fit_npz = save_fit_artifact(result, Path("character_fit.npz"))
bake_info = bake_body(Path("character_unrigged.glb"), fit_npz, Path("character_rigged.glb"))
```

- **Process and thread budget:** The backend runs the fit through `api.fit_body_pooled`, a refit-pool worker process (`refit_pool.run`), never on the server's own threads. Numba kernels and KD-tree queries follow the worker's live budget (`refit_pool.fit_threads_for`) and give the same bits for any thread count. The BLAS thread count does change the result (up to 2.8 mm on the same source); a worker runs BLAS on one thread, so the fit is reproducible there. The sidecar records the setup in `rig_metrics.compute`. Self-intersections are found by an exact box sweep (`shape_init.SelfIntersections`), after the first pass only around vertices that moved; one fit takes about 25 s on 4 threads. Toes or fingers that still cross in the rest pose are separated by `untangle_digits`.
- **Derailed-fit gates:** fit-to-target p95 at most 6 mm, at most 10 self-intersecting triangles in the hands and in the head, at most 60 on the whole body, left/right limb segments within 5 %, and a fit-to-target p95 limit per body part (`REGION_P95_MAX_MM`; armpit and groin folds are left out because the fit holds them off the target on purpose). A mesh in clothes (`rig_options.clothed`: every signature that is no plain base body) is refused before the fit, so the `rig_humanoid` chain needs a second rigger for body shapes and outfits. A refused fit raises `BackendNotApplicableError` and the routing chain moves on; the reason is stored as `rig_route_meta.passed_over` and shown as a warning on the Rig row of the model overview.
- **Older models:** the outline's source (`template_source`) is part of the extension fingerprint, so a template-fitted model built without it is due for an extension rebuild. A body on an older `template_version` shows a warning on the Rig row; only rigging again updates its skeleton.
- **Template vertices of a finished model:** `regions.template_vertices(glb, template_id)` returns `(V_tpl, tpl_to_glb)` with `positions[tpl_to_glb] == V_tpl`. It is read from the model by UV on every call (about 0.03 s), after all later steps, and never stored: there is no fit file to purge, export or keep current.
- **Hard export validation (`TemplateBakeError`):** `bake_body` validates every exported GLB with `app.core.model_validate.validate_glb` (`ok=True`, `rig="mixamo"`, `joint_count=52`, embedded textures) and `app.core.model_validate.rig_frames_preserved(tol_deg=0.05)` against the canonical template rest frames. Any failure raises `TemplateBakeError` instead of leaving an invalid or unverified GLB.

### Local rigger backend (`local_template_fit`)

`app/imagegen/backends/local_template_fit.py` exposes the Template-Fit pipeline as a local `mesh2rig` backend (`api_type = "local_template_fit"`, `MEDIA_TYPE = "mesh"`, `REQUIRES_URL = False`) modeled after `local_quadruped_rig`:

- **Occasion eligibility:** Eligible **only** for `rig_humanoid` (`ALLOWED_OCCASIONS = ("rig_humanoid",)`). Both `app.imagegen.occasions.backend_fits` and the admin routing page (`/admin/settings → Media Generation → Routing`) refuse `local_template_fit` on `rig_creature` and all non-humanoid occasions. Placing a `local_template_fit` backend entry at position 1 of `rig_humanoid` lets the Figure-Build rig humanoid base bodies locally without a GPU rigger.
- **Per-character choice:** Characters → Base body → Settings → **Rigger** stores `outfit_imagegen.rig_workflow`, position 0 of the `rig_humanoid` chain; the chain follows when the pick does not fit. A stored model from another rigger makes "Run all" plan a re-rig (`model3d.rigger_state`), unless the pick already refused this mesh.
- **Configuration:** Configured under `/admin/settings → Media Generation → Backends` with `API Type = local_template_fit` and `Body template ID` (`template_id`, bridged via `SKILL_IMAGEGEN_{N}_TEMPLATE_ID`, default `"hm08_anny_frozen"`), plus `timeout` (minimum `60` s, default `600` s) and `max_wait` (default `600` s). No `api_url` or `api_key` is required.
- **Character height requirement:** Target height comes from the character's profile field `height` in centimetres (`20–300 cm`, converted to metres via `app.core.height.parse_cm`). Missing or out-of-range `height` is rejected immediately with `BackendNotApplicableError` — never guessed.
- **Channel & failure semantics:** Executes synchronously inside the single worker slot acquired by `ImageService.generate_rig` (`run_on_backend_channel`, no nested channel submission). Non-humanoid target proportions, insufficient shape-init correspondence, surface p95 deviation / volume drift / triangle flips beyond bounds, or missing height raise `BackendNotApplicableError` (advancing `rig_humanoid` to the next entry without cooling the backend down). Missing Blender, invalid `template_id`, or `TemplateBakeError` export/validation failures cool the backend down and advance `rig_humanoid` to the next entry via `BackendFailedError`; Blender timeouts/interruptions raise `BackendBusyError` (no cooldown, no fallback).
- **Model sidecar metadata:** `last_result_meta` (persisted by `app/core/model3d.py` under `rig_metrics` as well as top-level `template_id`, `template_version`, and `topology_id` in `<signature>.json`) records `template_id`, `template_version`, `topology_id`, `height_m`, `tgt_to_fit_p95_mm`, `fit_to_tgt_p95_mm`, `face_p95_mm`, `volumes_liters`, `timing_s` (`fit_body_total_s`, `bake_s`, `total_s`), `self_intersections`, `flips_rest_tpose_pct`, and `finger_axis_dev_deg`. Because the baked GLB is already grounded at `z = 0` at exact `height_m` with canonical `R0_world` rest frames and frozen `W52` skinning weights, `model3d._auto_normalize` skips MIA-specific posture/weight/finger passes when `topology_id` is present.
- **Verification:** `scripts/smoke_template_fit_backend.py`.

### Feet on tiptoe

A mesh made from a picture on tiptoe or in heels keeps its feet stretched. The T-pose stands on flat soles, so step 5 of
`unpose_to_rest` measures how far the heel stands up over the ball (`tiptoe_pitch`) and sets foot and toes down from 4° on; the body
is then scaled back to its height. The angles are in the fit metrics as `tiptoe_deg`.

### Clothing on a fitted body

Clothing is fitted on the pair "body as the mesher delivered it" and "body in the T-pose", whose vertices are paired through a
shared UV atlas. The fitted body carries the template's atlas, so its source does not match it. `template_fit/partner.py` therefore
returns the fitted body's own mesh in the source's pose and frame, and every reader of the pair goes through `with_partner`.
The pose is kept in `<world>/.cache/template_pose` and fitted once more when it is missing. Check: `scripts/smoke_template_partner.py`.

## 6. Bodies from sliders

The Base body tab has two ways to a body, "Body from: Picture | Sliders" (`profile["body_shape"]`,
`app/core/body_shape.py`; admin only). The sliders need no picture, no mesher and no hub job.

- **Shape** — `app/core/template_fit/shape_body.py` evaluates the template's own shape space (`shape_basis.npz`) at the
  slider values: 10 main values (phenotypes, 0..1) and the detail sliders (-1..1, stored only when not 0). The height
  is the profile's `height`, never a slider. `unpose_to_rest` (`fit.py`, shared with the fit) then brings the body into
  the T-pose, `bake_body(None, …)` exports it with the drawn skin. About 5 s including the extension bones and capsules.
- **Weight and muscles are uncoupled.** In the raw space the weight has almost no effect at average muscles (BMI 21 to
  25 for a man of 1.78 m). `mixed()` blends towards the muscle-free and the full-muscle shape the further the weight is
  from its middle, so every muscle value reaches a thin and an obese body.
- **Adults only.** The age slider starts at a young adult, values out of range are refused, and the way needs a
  profile age of 18 or more as a number (`body_shape.refusal`: save, preview and build). When the age is lowered later,
  the character is back on the picture way at once.
- **Identity** — `body_shape.identity`: template, height and values. A changed value makes the base model due in Run all;
  switching back to the picture finds the picture's model again, and the slider values stay stored. The collector
  judges twice, once per way (`body_shape.forced`), and keeps what either way uses: garments fitted to one body survive
  a switch to the other.
- **Catalogue** — `shape_body.SLIDERS`: groups (tabs) and, inside a group, sections from top to bottom. Five shapes the
  space lacks are computed on the shaped body (`own_shapes`): tip direction and implant look of the chest; height, spacing
  and roundness of the buttocks. They reach where the space's own chest-spacing and buttocks-size shapes reach
  (`own_masks`), so no vertex list is stored, and act alike in the preview and in the built body.
- **Skin** — `app/core/template_fit/skin.py` draws the skin in its own atlas: tone, warmth, eye and eyebrow colour
  (`body_shape.skin`, part of the identity). No picture and no model is involved.
- **Plain chest** — `plain_chest` replaces the small detail at the two tips of the shape space by the smoothest surface
  through the skin around it, in the preview and in the built body.
- **Views and clothing** — the same Blender run renders the four views and writes the unrigged A-pose body, so every
  garment way works on a slider body without a change. Pieces "in the body" (one meshed
  dressed shape, hub jobs) start from the body's own front view instead of the profile image. The body is bald: a hairstyle of mode "in the body" does not
  show, the strand and mesh hairstyles do. Re-rig, face cleanup and retexture leave a slider body alone
  (`model3d.is_slider_body`).
- **Own templates** — `app/core/body_presets.py`: named slider and skin values of the installation
  (`<instance>/body_presets.json`), offered for every character in every world. Applying one fills the draft only.
- **From the picture** — the picture button beside the group tabs: `app/core/body_from_picture.py` hands over the sliders of
  the OPEN group for the stored picture body, all others stay. All sliders are solved together and remembered, whatever group
  is taken (a group solved alone would make up for the others: far too thin): the template fit
  of its unrigged mesh, then `template_fit/shape_solve.py` (Gauss-Newton on the preview surface; pose solved apart per
  limb, joint distances matched on their own, gender and age stay where the sliders have them), the skin tone from the front view (group
  "Skin"). A minute or two on the CPU for the first group, the next ones at once. The skin counts by its area (head and chest more), the
  torso may bend, and the height is compared from the ankles up, because a picture's body often stands on its toes. It is an
  approximation: on a real body half of the skin within 3 mm, 95 % within 10 mm, waist and hips 1 to 2 cm off.
  Hair that is part of the picture's mesh is no skull: the covered part of the head is left out. The face is solved once more on its own (`_face`: every other slider held, the features
  "African / Asian / European" found from the face alone): its vertices then lie 2 to 3 mm off instead of 3.4 to 4.8. It stays
  a resemblance, the head itself comes with "Head from". It fills the draft only.
  "Head" brings the sliders of the whole face (`body_from_picture.WHOLE_HEAD`: head, eyes, nose, mouth), and so does taking the
  picture's own head: switching back to the sliders' head then finds a face near it. The other groups bring only their own.
- **Head from the picture** — "Head from: Sliders | Picture" (`body_shape.head`, `app/core/template_fit/head.py`). The picture
  body's fit has the same vertices as the slider body, so its head is laid rigidly onto it and blended over the neck, in
  both poses; the joints stay the slider body's. The texture of the picture body's mesh (with the face from the photo when there is one)
  is baked into the skin atlas, a head taken at another height grows or shrinks with the body, and the drawn skin of the body takes the colour at the
  head's neck. The head is one file, `<character>/body_heads/<id>.npz`, and outlives the picture body. The head and face
  sliders and the skin colours do not count while it is worn. Hair in the picture's mesh comes along.
- **Face texture from the picture** — "Face texture: Painted | From the picture" (`head.texture_only`, conversion part
  `own_texture`): only the texture of that head file lies on the head the sliders shape, as every feature has the same place in
  the atlas. The eyes stay the painted ones (`skin.eye_share`), in the draft's eye colour; skin tone and eyebrows are the
  picture's. It is an identity of its own (`head_texture`).
- **Ready-made skins** — the tab "Face texture" (`skin.face`) and, in the tab "Skin", "Body skin" (`skin.body`), both
  by origin and then by age, with a little picture each (`GET …/base-body/shape/skins/{faces|bodies}/{id}`): 50 faces and
  37 bodies out of MakeHuman's CC0 packs "system assets", "Skins 01" and "Skins 02", for characters nobody has a picture of
  and for skin detail under a picture's head. `<template>/faces` hold the head and neck only, `<template>/bodies` the rest,
  already in the slider atlas (`scripts/export_skins.py`; run it again when the atlas or the template changes). A body skin
  is plain at the chest's tips and the groin, filled with the skin around them (`plain_body`). Both are tinted to the two
  skin sliders by their colour at the neck, so any face goes with any body; eyes and eyebrows stay painted. A new
  temporary NPC on sliders gets both by gender, age and origin (`skin.skin_for`, `body_from_text.describe`). `face` and
  `body` are only stored when worn.
- **Round flanks** — the shape space runs straight from the waist to the hip and turns there at a corner, which hip
  circumference and buttocks size sharpen. `shape_body.round_flanks` evens out every bend shorter than about `FLANK_M` on
  the sides between waist and thigh, on every slider body; the width stays.
- **Shape from the picture, face painted or ready-made** — `head.shape_only`: the head file gives only the shape and the
  eyes, everything else is painted as on a head from the sliders and the skin sliders count (`head.painted_albedo`). A picture's
  mesh has its eyes drawn on a nearly closed lid; an eye painted into that opening looks half asleep. An identity of its own (`head_shape`). So every face texture can be worn on both head shapes.
- **Painted eyes** are painted through the way the body stretches each eye's opening (`skin.eye_stretch`), so irises and
  pupils are round however wide the sliders open the eyes. A body built before 2026-12-23 keeps its eyes until it is built again.
- **Preview with a picture's texture** — the full template surface (`body_shape.textured_mesh_bytes` once,
  `textured_preview_bytes` per draft) with the atlas the build would paint (`texture_bytes`); the first texture takes about ten
  seconds after a server start, later ones two. A ready-made face is shown the same way. Without any of them the preview stays the light surface with eyeballs.
- **Temporary NPCs** — world setting `npc.body_source` = `sliders` (default `picture`): `npc_ops.apply_npc` gives a new NPC
  the slider values `app/core/body_from_text.py` reads out of its description (gender, age, body slots, the English
  appearance texts clause by clause). Only its plain body comes from them; the dressed figure is still one meshed shape
  made from the portrait, and its key then carries the portrait and the hair (`figure.shape_inputs`). Undressed the NPC
  is bald. Check: `scripts/smoke_npc_slider_body.py`.

Routes: `PUT /characters/{c}/base-body/shape`, `POST` / `DELETE …/shape/presets`, `POST …/shape/preview` (raw float32 positions), `GET …/shape/faces`
(raw uint16), `GET …/shape/textured-mesh`, `POST …/shape/texture`. `POST` / `GET …/shape/from-picture`. Checks: `scripts/smoke_body_sliders.py`,
`scripts/check_body_shape_panel.mjs`.
