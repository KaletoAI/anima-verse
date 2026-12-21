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
- `template.npz` — compressed NumPy archive (`np.savez_compressed`).
- `LICENSE.md` — human-readable license and upstream attribution notice (shipped with redistributable packages).

**No executable code:** `app/core/body_templates.py` never imports or executes `.py` files from a package directory, and always opens `template.npz` with `np.load(..., allow_pickle=False)`.

### `template.json` fields

```json
{
  "template_id": "hm08_anny_frozen",
  "template_version": "b1g.1",
  "topology_id": "21f637efc61a162811aab047301979a0dc459a05f52224effe990973814478cf",
  "vertex_count": 50122,
  "joint_count": 52,
  "rig": "mixamo",
  "capabilities": {
    "uv_atlas": true,
    "joint_regressor": true,
    "symmetry": true,
    "fingers": true,
    "shape_basis": false
  },
  "license": {
    "spdx": "CC0-1.0",
    "redistributable": true,
    "attribution": "...",
    "nsfw_allowed": true
  }
}
```

Required fields: `template_id`, `template_version`, `topology_id` (64-char hex SHA-256), `vertex_count` (`> 0`), `joint_count` (`> 0`), `rig`, `license` (`license.spdx` and boolean `license.redistributable`), plus an existing `template.npz`. Optional fields (`capabilities`, `license.attribution`, `license.nsfw_allowed`) are type-checked when present.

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
- `scripts/smoke_body_template.py` enforces repository hygiene by failing if restricted third-party template names appear anywhere in `git ls-files` or the `shared/models/` working tree, or if any `*.npz` file exists under `shared/models/body_templates/` other than the `template.npz` files of registered repository packages.
