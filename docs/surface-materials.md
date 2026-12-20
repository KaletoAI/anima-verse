# Surface Materials — PBR Map Pipeline

Anima's shared surface-texture library (`shared/surface_textures/`, `app/core/surface_textures.py`) can store a normalized PBR map set alongside each version's colour texture, estimated through an AI-Hub generation alias (such as **Comfy Tatami**).

---

## Pipeline Overview

1. **Colour texture (`surface_texture` occasion)**  
   Generating a new surface texture in `app/core/surface_textures.py` routes through `run_routed("surface_texture", ...)` (or `resolve_spec("surface_texture", glob)` with no fallback when a backend is picked explicitly) and runs on the backend's GPU channel via `ImageService.run_on_backend_channel(..., task_type="surface_texture")`. Uploaded textures (`JPEG`/`PNG`/`WebP`) create versions the same way (`<kind>_<ts>.<ext>` + `<kind>_<ts>.json` sidecar).
2. **Material estimation (`surface_material` occasion)**  
   - **Text-to-material (inline):** At the end of a successful `_generate`, if the routing chain of `surface_material` is non-empty, PBR estimation runs immediately for the new version in the same worker thread.
   - **On-demand (admin):** Each stored version in Game-Admin → Map → Surface textures offers **Generate PBR maps** (`POST /world/surface-textures/{kind}/maps`, body `{filename?, backend?}`), which runs `trigger_maps` in a background worker with its own per-version busy guard (`maps_pending()`).
   - Every estimation call goes through `ImageService.estimate_material`, which resolves `surface_material` (`category="img2material"`, `requires_chain=True`) and serializes execution on `run_on_backend_channel(..., task_type="surface_material")`.
3. **Server-side normalization (`app/core/pbr_maps.py`)**  
   `pbr_maps.normalize_set` validates square dimensions, resizes maps to `material_resolution × material_resolution`, converts DirectX normals to OpenGL (`Y+`) when the backend declares `directx`, packs `ao` + `roughness` + kind `metalness` into `orm.png`, and ensures `height.png` is stored as a 16-bit grayscale PNG (`I;16`).
4. **Atomic storage**  
   The four PNGs are written to a temporary sibling directory inside `shared/surface_textures/maps/` and atomically renamed to `shared/surface_textures/maps/<version stem>/{basecolor,normal,orm,height}.png`. Version sidecars record `"pbr": {"backend", "created_at", "source_normal_convention", "maps"}`.

---

## AI-Hub Contract (`openai_material`)

- **Backend configuration:** `api_type: "openai_material"`, `category: "img2material"`, `MEDIA_TYPE = "image"`.
  - `normal_convention`: `"opengl"` (default) or `"directx"`.
  - `material_resolution`: `1024` (default) or `2048`.
- **Availability & schema probe (`GET /v1/generations/{alias}/schema`):**
  - Requires a non-empty Bearer `api_key`.
  - The schema must declare **exactly one required image slot** (read dynamically from `images`, expected `"input_image"`). Aliases with zero, optional, or multiple image slots are marked unavailable.
  - Optional parameters (`input_resolution`, `input_seamless`, `input_seed`) are sent in `payload["params"]` **only** when the alias schema declares their names.
- **Live alias (2026-12-20):** `Tatami-Material` on the hub (backend rtx-3090, ComfyUI 0.49.3, the official `image_tatami_i2mat` template). Schema params: `input_resolution` (free int on the hub; Anima sends only 1024 or 2048), `input_seamless`. No `input_seed` — the template is deterministic (1 step, no noise). Measured: 1024² ≈ 35 s per job, 20.9 GB VRAM peak; 2048² ≈ 73 s, 24.0 GB (at the 3090's limit). Height arrives as real 16-bit (`I;16`, full 0..65535 range).
- **Async job output (`/v1/jobs/{id}` → `/v1/jobs/{id}/result/{n}`):**
  - Must deliver **exactly 5 images** in fixed contract order `n = 0..4`:
    0. `basecolor` — delit base colour (8-bit RGB)
    1. `normal` — tangent-space normal map (8-bit RGB; Comfy Tatami delivers OpenGL `Y+`, see below)
    2. `height` — height / displacement map (16-bit grayscale PNG; an 8-bit source is scaled `×257`)
    3. `roughness` — surface roughness (8-bit grayscale)
    4. `ao` — ambient occlusion (8-bit grayscale)
  - Fewer (or more) than 5 results, missing indices, or checksum mismatches raise `GatewayOutputError`.

---

## Normal Map Convention (always stored OpenGL `Y+`)

Godot, glTF 2.0, and Three.js all use the **OpenGL (`Y+`)** tangent-space normal convention, Comfy Tatami was announced as DirectX (`Y-`), but the live alias `Tatami-Material` delivers **OpenGL (`Y+`)**: measured 2026-12-20 on a real job (brick texture, 1024²), the normal green channel correlates **+0.80** with the height gradient down the rows and red **−0.78** with the gradient along the columns — exactly the OpenGL signs (`n ∝ (−∂h/∂x, −∂h/∂y_up, 1)`). Hence the default `opengl`; re-run this check before switching an alias to `directx`.

Rather than branching in client shaders, `pbr_maps.normalize_set` converts DirectX normals **once on the server** when `normal_convention == "directx"` by inverting the green channel (`pbr_maps.flip_green`: `G' = 255 - G`). When a backend is configured with `normal_convention == "opengl"`, the green channel is kept untouched. Stored `normal.png` files are therefore always OpenGL (`Y+`).

---

## Metalness Gap & CPU Repacking

Comfy Tatami estimates `basecolor`, `normal`, `height`, `roughness`, and `ao`, but **no metalness map**.

- `pbr_maps.normalize_set` packs a glTF-compatible `orm.png` with:
  - `R` = Ambient Occlusion (`ao`)
  - `G` = Roughness (`roughness`)
  - `B` = `round(clamp(metalness, 0, 1) * 255)` uniformly across the map
- The scalar `metalness` comes from the surface kind's material declaration (`surface_textures.sanitize_material` → `"metalness"` on the `gloss` class; `0.0` when `matte` or on classes without a metalness dial).
- When an admin edits a kind's material in `set_kind_meta`, `pbr_maps.repack_orm_metalness` rewrites only the `B` channel of `orm.png` for every stored version of that kind that has maps — atomically on the CPU, with **no GPU / AI-Hub job**.

---

## Client Delivery & Fallback Behaviour

- **Per-kind PBR mode (`kinds.json` → `"pbr"`, server-resolved):**  
  Each surface kind has a stored PBR mode in `PBR_MODES = ("off", "relief", "full")`, defaulting to `"relief"` (omitted from `kinds.json` when equal to the default, edited via `POST /world/surface-textures/{kind}/meta` with `{"pbr": ...}`). The server resolves `effective_pbr_mode(kind, has_maps)` once:
  - `"off"` when the active version lacks a complete 4-map set, when the stored mode is `"off"`, or when the kind's material class is in `PBR_OFF_CLASSES = ("water", "ice", "glow")` (whose appearance relies on reflection or emission — `admin_list` exposes `pbr_mode` and `pbr_forced_off`).
  - `"relief"` (default): keeps the original colour file as `url` (preserving hue and contrast), delivers `maps` + `"pbr": "relief"` for normal and matte roughness without AO.
  - `"full"`: switches `url` to `/assets/surface-textures/maps/<stem>/basecolor` (the delit basecolor) and delivers `maps` + `"pbr": "full"` (normal, roughness, and AO).
- **Client payload (`GET /assets/surface-textures`):**  
  When the effective PBR mode of a kind's active version `<stem>.<ext>` is `"relief"` or `"full"`:
  - `url` points to `/assets/surface-textures/<filename>` in `"relief"` mode, and to `/assets/surface-textures/maps/<stem>/basecolor` in `"full"` mode.
  - `pbr` carries `"relief"` or `"full"`.
  - `maps` carries `{"normal": "/assets/surface-textures/maps/<stem>/normal", "orm": "/assets/surface-textures/maps/<stem>/orm", "height": "/assets/surface-textures/maps/<stem>/height"}`.
  - When the effective mode is `"off"`, `url` points to `/assets/surface-textures/<filename>` and both `maps` and `pbr` are omitted.
  - `GET /assets/surface-textures/maps/{stem}/{name}` serves the PNGs via `etag_file_response` and answers `404` for any path escape, unknown version stem, or non-whitelisted map name.
  - The original colour file remains served at `/assets/surface-textures/<filename>`. Clients that do not support `maps`/`pbr` ignore the optional fields.
- **Fallbacks & failure handling:**
  - **Alias missing / schema unreadable / unrouted:** `OpenAIMaterialBackend.check_availability()` marks the backend unavailable, and an unconfigured or exhausted `surface_material` chain raises `NoRouteError` (`configure /admin/settings → Media Generation → Routing → Surface material`).
  - **Hub job failure:** `_gateway_job.poll_job` raises `GatewayJobFailed`; the backend runner puts the backend into cooldown and `_generate_maps` records the `GatewayJobFailed` text in the version sidecar's `pbr_error` field (shown on the version card in the admin tab and cleared once a later run succeeds).
  - **Graceful degradation:** If map estimation fails (whether triggered manually or inline after `_generate`), the stored colour texture and the client's luminance-relief fallback stay intact.

---

## Rendering (both clients)

Both renderers — the Game-Admin 3D preview (`frontend/` via `@anima/scene-render` `surfaceMaterial`) and the native Godot client (`native/`, contract `docs/schnittstellen-3d.md` § A9) — follow one shared contract whenever a `GET /assets/surface-textures` entry carries `maps: {normal, orm, height}` (PNG URLs) and `pbr` (`"relief"` or `"full"`):

- `url` already points to the server-chosen sRGB albedo texture (original texture for `"relief"`, delit `basecolor` for `"full"`). `normal` (tangent-space, OpenGL `Y+`, green up) and `orm` (`R` = ambient occlusion, `G` = roughness, `B` = constant equal to the kind's class metalness) are sampled in linear colour space (`NoColorSpace`) with repeat wrapping and the same UVs, repeat, and offset as the albedo map. Both renderers follow `pbr` without re-deriving class rules, keep using the scalar `metalness`, and never read `orm.B`; `height` is not used by renderers yet.
- **R1 — Recipe surfaces (floors, walls, textured extras):** Normal map from `maps.normal` at strength `1` (`water`, `ice`, and `glow` never carry `maps`); `AO = orm.R` multiplies the diffuse/ambient term (main UV channel `0`) **only when `pbr == "full"`** (no AO in `"relief"`); `roughness = orm.G` in both `"relief"` and `"full"`, **only** when the kind has no `material` declaration (`matte`). Declared `gloss` surfaces keep their own scalar `roughness`/`metalness` and ignore `orm.G`. `metalness` always stays scalar.
- **R2 — Missing or failed map download:** A missing or failed map download renders the surface exactly as today (albedo only). An entry without `maps` renders exactly as today.
- **R3 — Native ground only:** On the native client's terrain ground, the ground's detail relief slice is built from the PBR maps in both `"relief"` and `"full"` instead of the luminance bake (`R = n.R`, `G = 255 − n.G`, `B` = roughness offset from `orm.G` around its mean); `AO` (`orm.R`) is baked into the ground's albedo slice **only when `pbr == "full"`** (`"relief"` keeps the original colour slice untouched).

---

## Option, Not Built: Garment Fabric Detail Normals

Tileable fabric detail normal maps per garment fabric preset were considered and deliberately **not built**: garments have no tiling detail UVs today, and their surface colour/detail comes from per-piece pictures rather than tileable library materials.
