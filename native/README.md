# Anima Verse — native client (spike)

A Godot 4.7.2 (.NET / C#) client for Phase 2 of `plan-native-client.md`: it
rendered THE SAME world as the browser 3D client (deleted in plan E3) so both could be
timed on the same camera drive (`shared/bench/camera_path_v1.json`). Spike
quality — no game logic. Task S1a covers login, terrain, buildings, recipe
shells and a free camera; Task S1b adds the figures with idle/walk clips and
live positions; Task S2 adds the bench drive (see "Bench" below); Task S3 adds
the scatter and the undergrowth behind `--scatter` (see "Scatter" below);
Task S4 lays the React HUD over the world through gdCEF (see "HUD" below);
Task S3b dresses the terrain in the browser's ground surfaces (see "Ground
surfaces" below); Task S3c brings the scene content to parity with the
browser — recipe primitives, props, world props, water — and an offline mode
on a payload dump of a real world (see "Scene content" and "Offline").

What it draws after login:

- **terrain** — the browser's CDLOD terrain (Task 23, see "CDLOD terrain"): one instanced 33 × 33 patch on a
  6-level quadtree over the whole world frame (`world_bounds` ± 60 m), heights out of two R32F pyramids — the
  `/play/heightfield` overview (far) and the 2 m tiles (`/play/heightfield/tiles`) loaded within 560 m of the
  anchor (`HEIGHT_TILE_RADIUS_M` = `FOG_FAR_M` 520 + 40, the browser's rule; near) — morphed per vertex; dressed in
  the browser's ground material — the painted layers cut per texel from the
  server's masks, the surface textures, colour patches, height AO and the
  per-fragment shading normal (see "Ground surfaces"); the plain one-colour
  material when that fails or with `--plain-ground`;
- **water** — the browser's Wasser v2 terrain water: the pieces over a wet tile run the second program, whose
  vertex stage lifts each tap onto the mirror inside the outline, shaded by the water variant of the ground shader
  (see "Scene content"); off with `--no-water`;
- **locations** — per placed location in reach, what the browser's overview shows
  of its scene recipe (`/play/locations/{id}/scene`): the `role: building` model
  (loaded from its variant URL, Meshopt-decoded client-side —
  `Core/Gltf/GlbMeshoptDecoder.cs` + vendored meshoptimizer — and placed by the
  contract's `place()`, § B2), the outdoor model specs (props, door/window models,
  dioramas), the outdoor rooms' primitives, the far-view shell of a place without
  a model, and the avatar's OPEN location with its interior (see "Scene content");
- **world props** — the single props of `/play/worldmap` `world_props` (§ A9a);
- **figures** — the characters of `/play/worldmap`, polled at the browser's cadence
  (see "Polling, push stream, boot stages" below) and placed once a second from the cached map like the browser
  (Task 29, see "Figures in their rooms"): a traveller from its travel order (plan E6, see "Journeys and party
  followers"), free point in the wilderness, and per
  location the room ladder — seat, sit/lie surface, corridor stand, the server's point at the room floor, room
  centre — or the huddle in front of / around the location on the TILE ground; hidden on another storey and in a
  closed interior; every frame a figure WALKS to its point like the browser's NPC (Task 30, see "NPC walking"):
  1.5 m/s, running at 3.5 m/s beyond 6 m, through doors, stair landings and lift stops, swimming where the ground says so —
  standing, it plays `standingClipFor(activity_animation)`: every figure plays its activity (read, cook, sit …). Model: `/characters/{name}/model3d` → the humanoid GLB
  (Meshopt-decoded), scaled to `height_cm`, metalness forced to 0; every load is a job of a width-3 queue (the
  avatar first, then the figure nearest the camera target), a transient failure retries after 30 s; an FBX
  (animals, rig `generic`) comes through Godot's `FBXDocument`, dressed in its separate `texture_url` (rows flipped
  once: Godot's import turns v into 1 − v, the browser samples with `flipY = false`) and plays its own takes with the
  `model.clips` loop flags (Task 34); a model without any action (no takes, rig `none`) walks procedurally — the
  browser's leg chains swing (`Core/Figures/ProceduralGait.cs`, vectors `animal_legs` / `animal_gait`), standing it
  breathes; "no model" is the browser's fallback pool model, else the portrait sprite; a changed `model_sig` or `model_rev` reloads it; distance tiers
  `full`/`low` (`low_url`) at 25/35 m with hysteresis, re-evaluated every second. Clips (Task 28): the WHOLE
  `/assets/animation-clips` library — a clip imported before comes from the disk cache by the content version in its
  address, without reading the file; when more than half is missing, all of it comes in one download
  (`/assets/animation-pack`, `Core/Figures/ClipPack.cs`), else file by file through a width-4 queue; imported one per
  frame (`FBXDocument`), clips a figure waits for first, committed in listing order (first file per kind and set). A
  figure is planned over the listing and waits only for the clips it plays (`Figures/ClipSlot.cs`); its plan is
  checked once the library is through (`TemplateClips.SettleAsync`; `--check=cache`, `Check/ClipPackCheck.cs`) — and per character the first
  file of each kind along its set chain (`animation_sets` + neutral), with that file's loop flag (a one-shot holds
  its last frame); one action per kind plus the browser's synonym aliases, played through `resolveClipKind` with
  the stand-in paces and a 0.25 s crossfade. Retarget by bone name with the browser's rest-pose correction against
  `/assets/animation-rig` (`Core/Figures/RestCorrections.cs` on plain pose data, vectors
  `shared/test-vectors/retarget.json`; the Godot side only reads rests and samples soles,
  `Figures/RestCorrection.cs`) and the browser's hips mapper (`Core/Figures/HipsTrack.cs`, bounce, scale healing,
  root path; vectors `hips_tracks.json`). Transition clips are parsed, played in Task 31;
- a sun + fill light and ambient comparable to the browser, sky colour, no fog (since Task 21: the game-hour stage,
  see "Game-hour light, sky and shadows");
- with `--scatter`: the authored scatter of the painted areas and the automatic
  undergrowth (see "Scatter").

### What stage E2 shows (Phase 3, Tasks 13–19)

The scene recipe and the interiors with storeys, as the browser's overview shows them, every number on the shared
vectors of `shared/test-vectors/scene_*.json` (and `light_pool`, `ambience`, `mirror_plane`, `slot_materials`,
`door_swing`):

- **Look inside** crossfades in ~0.75 s (`Hineinsehen` / "Close view"), taller neighbours in front fade out
  (see "Mounted once, opened by a crossfade");
- **storeys**: the in-world switch `-1. G 1. …`, slabs/walls/rooms/props of the shown storey only, the cellar through
  a hole in the ground, door marks in the thresholds, room names, boundary marks of refused places
  (see "Storeys at runtime");
- **model fidelity**: room dioramas clipped to their hull, half furniture cut at the wall, area/plan-hull cutouts
  opening with the fade, metalness neutralised, the building tier swapping at 45/60 m, re-datum on height revisions,
  a remount when a scene's signature moves (see "Model fidelity");
- **props**: pictures in frames, glass, mirrors, prop lights (night, flicker, halos), room ambience, door leaves
  (see "Slots, mirrors, lights, ambience and doors");
- **places data and problems**: the place markers with their lift, lift stops, stair flights, vertical targets and
  corridor stands on every mounted location (for E5/E7, nothing drawn — the browser draws place rings only
  embodied), and the composer's problems of the avatar's location as a HUD toast (see "Places data and problems");
- **frame budget** (review 2026-12-25): model mounts have 5 ms of a frame, nearest to the camera first (`Core/World/MountQueue.cs`;
  before the arrival they run at once); a figure nobody can see — hidden, or it and its sun shadow outside the camera's view —
  is posed 8 times a second with the summed time while its orders and its place go on every frame (`Core/Figures/FigureRest.cs`,
  never the player's own figure, a pair scene, a finale or the photo mode, and nobody rests while a mirror draws); lamp
  halos are drawn per 16 m cube (`World/HaloBatches.cs`);
- **§ B5a verify** after every mount: `-- --verify` prints `[verify] <loc>: N numbers checked, no deviation > 0.01 m`
  per location (otherwise only a location with a deviation is logged).

### What stage E3 shows (Phase 3, Tasks 20–26)

The browser's open world round the places, every number on the E3 vectors (`terrain_lod`, `height_tiles`,
`layer_ground`, `water`, `sky_light`, `backdrop`, `fog_veil`, `prop_water`):

- **terrain without holes**: the CDLOD quadtree over the whole world frame, streamed 2 m tiles while flying (no
  frame-sized stall: the field is built on a worker), the layer masks streamed with it (see "CDLOD terrain",
  "Terrain streaming");
- **the game hour**: the sun moves over the day, sky, light colours and intensities follow the clock, the shadow box
  sits on the camera target, MSAA 4× by default (see "Game-hour light, sky and shadows");
- **distance fog** 220–520 m in the sky's colour and the **mountain backdrop** rings (Task 22), also a backdrop per
  direction (see "Several backdrop sections");
- **the world atmosphere** (Paket 2, contract § A17b/§ A17c): visible hour, daylight cap, sky, ambient, fog, bloom and
  tone map per world, and the **skyline** backdrop drawn in the sky (see "World atmosphere and skyline");
- **water**: shore gradient and foam, flowing rivers, waterfalls, the underwater ghost, prop water sheets (see "Water");
- **the exploration veil** over ground the avatar has never walked, in the overview only (see "Exploration veil");
- **scatter without hitches**: the 64 m window rebuild of the scatter and the undergrowth runs on a worker (see
  "Scatter").

### What stage E5 shows (Phase 3, Tasks 27–35)

The figures of the browser, every number on the E5 vectors (`figure_clips`, `retarget`, `clip_commit`,
`clip_coverage`, `hips_tracks`, `npc_placement`, `figure_ground`, `room_spots`, `npc_walk`, `npc_ground`, `stairs`,
`foot_lock`, `foot_lock_measure`, `leg_pin`, `stand_settle`, `bridge_*`, `pair_clip_*`, `pair_height`, `place_poll`,
`figure_normalisation`, `secondary_*`, `animal_*`, `collision_core`, `hair_chains`, `rigid_shaft`):

- **every character plays its activity** from the server's WHOLE clip library along its set chain (`female`/`male`/
  `animal` + neutral), one-shots hold their last frame, distance tiers full/low at 25/35 m (Tasks 27/28);
- **sitting, lying, standing in the right room**: seats, beds, corridor stands, hidden on another storey or in a
  closed interior (Task 29); **walking** like the browser's NPC — through doors, up stairs and in lifts, swimming and
  wading with the underwater ghost (Task 30);
- **getting up** through the transition clips with planted feet, travel and turn (Task 31); **pair clips** in
  lockstep at one anchor, the bodies' feet on the ground (bind anchoring, Task 32);
- **hair and extension sway** (secondary motion with the exact skin normals, Task 33), **hair chains** that follow
  today's skin and keep their tips out of the head and body (see "Hair chains" below); **animals** with their own FBX
  takes, else the procedural gait (Task 34);
- **cloth motion** (graphics option "Cloth physics"): a piece whose node carries `extras.garment.cloth` moves as cloth
  against the real skinned body and the hidden body under it (`body_under`) — `Core/Figures/ClothMotion.cs`, run by
  `Figures/ClothMotionModifier.cs` on a worker thread one frame behind (the main thread pays ~1 ms per figure for the
  matrices and the upload; a solve that is not done skips that frame's step instead of waiting; how far each fabric may move
  is the world setting `cloth_motion.reach_cm_<fabric>`), at most 4 figures
  within 12 m of the camera, never on the low tier. Contract `docs/schnittstellen-3d.md` § A3a "Cloth motion"; check
  `--check cloth` (`fixtures/README.md` "Cloth motion"); vectors `shared/test-vectors/cloth_motion.json`. It replaced
  the NeDO cloth modifier, which matched garment node names that the assembly never writes and so never ran;
- **pose shapes** of a draped garment (`extras.garment.pose_shapes`: a skirt that makes room for the calf, a sleeve with
  the arm down): the garment's morph weights follow the limb directions each frame — the rule `Core/Figures/PoseShapes.cs`
  (port of `packages/scene-render/src/poseShapes.ts`), driven by `Figures/PoseShapeDriver.cs` after the last body pose of
  `Figure.UpdateFigure`, on the distance tier too (the server grafts a template garment's full fit onto the decimated
  body, morphs included). A weight is written when it moved by 1e-4. A piece the cloth motion simulates wears a copy
  without morphs. Contract `docs/schnittstellen-3d.md` § A3a "Posenformen"; check `--check poseshapes`
  (`fixtures/README.md` "Pose shapes"); vectors `shared/test-vectors/pose_shapes.json`;
- **measured** (Task 35, see "Clip memory and figure cost"): clip memory per template, fit time per model, the frame
  cost of the figures (`--bench-matrix=no-figures`) and the figure keys of every bench result;
- **clips fitted on first play** (Task 35b, see "Lazy clip fit"): the boot's `figures` stage ~9 s instead of ~44 s on
  the world copy; a clip a figure plays for the first time arrives a few frames later (the figure keeps what it plays).

## Requirements (build machine)

- Godot **4.7.2 stable .NET** editor binary (`Godot_v4.7.2-stable_mono_linux.x86_64`)
  and its Linux export templates (`~/.local/share/godot/export_templates/4.7.2.stable.mono/`)
- .NET **8** SDK (`dotnet` on PATH)
- `g++` (compiles `third_party/meshoptimizer` into `bin/libmeshoptimizer.so`)
- for the HUD: the **gdCEF 0.21.0** release artifacts (CEF 156, Linux; the
  `cef_artifacts/` folder of github.com/Lecrapouille/gdcef, ~560 MB — never
  committed). Without them everything builds and runs, just without the HUD.

## Build, check, export

```bash
cd native
./link_cef.sh [/path/to/gdcef/cef_artifacts]  # ONCE: links the gdCEF artifacts as res://cef_artifacts/
                                              # (default source $GDCEF_DIR, else /home/dev/tools/gdcef-0.21.0/gdcef/cef_artifacts)
dotnet build                                  # C# (+ Core/) + bin/libmeshoptimizer.so (csproj target)
dotnet test tests                             # xUnit tests of the Godot-free core (no engine needed)
$GODOT --headless --path . --import           # first import (creates .godot/)
$GODOT --headless --path . -- --check         # offline self-test → "CHECK ok …", exit 0
$GODOT --headless --path . -- --check-bench   # offline bench smoke → "CHECK-BENCH ok …", exit 0
$GODOT --headless --path . -- --check resume  # Task 89: stored-token scripts, upstairs arrival, final position/room drain

GODOT=/path/to/Godot_v4.7.2-stable_mono_linux.x86_64 ./build.sh [out_dir]
                                              # build + import + export "Linux" preset
                                              # default out_dir: native/export/
GODOT=… ./test.sh                             # all checks: dotnet test tests + build + --check, exit ≠ 0 on any failure
```

The code is split in two assemblies: `Core/` (`AnimaNative.Core`, a plain
net8.0 library without any Godot reference — payload parsing, the HUD protocol,
the ports of the browser's maths, the Meshopt decoder, the embedded bench path)
and the Godot project around it (`AnimaNative`, a `ProjectReference` on Core).
`tests/CoreIsGodotFreeTests.cs` keeps Core free of Godot. The Godot project's
default compile glob excludes `Core/**` and `tests/**`; both folders carry a
`.gdignore` so the editor does not import them. `build.sh` fails when the
export lacks `AnimaNative.Core.dll`.

`build.sh` produces `anima-native.x86_64` (PCK embedded), the .NET folder
`data_AnimaNative_linuxbsd_x86_64/` and `libmeshoptimizer.so`, and — when the
gdCEF artifacts are linked (build.sh runs `link_cef.sh` itself if
`native/cef_artifacts/` is missing and the artifacts exist) — the CEF runtime
next to them: `libgdcef.so`, `libcef.so` (1.4 GB), `gdCefRenderProcess`,
`*.pak`, `icudtl.dat`, `v8_context_snapshot.bin` (ANGLE is linked into `libcef.so` since CEF 152),
`libvk_swiftshader.so`, `libvulkan.so.1`, `vk_swiftshader_icd.json`, `locales/`
(hard links into the artifact folder where possible, copies otherwise).
The export's `libcef.so` is a private copy whose `mallinfo` import is renamed to `mallinf_`
(`tools/patch_cef_mallinfo.py`), answered by `libanima_mallinfo.so` (`cef_shim/`), which the copy lists as a
`DT_NEEDED` dependency (`patchelf --add-needed`, resolved through libcef's `RUNPATH $ORIGIN`): CEF's in-process memory
dump adds glibc's `mallinfo()` fields in 32 bits and traps (SIGILL) once the client's heap passes 2 GiB. The binary
starts directly; `run.sh` only adds the executable-bit repair and the log file. Building needs `patchelf` on PATH.
Keep everything in one folder: gdCEF looks for its subprocess and resources
next to `libgdcef.so`.

Known: with gdCEF linked, Godot 4.7.2's editor-mode `--import` sometimes
segfaults (exit 139) while the process exits, AFTER the import has finished
(godot-cpp's static data outliving the engine); `build.sh` tolerates exactly
that code in exactly that case. The export and the game itself are not
affected (`--check` exits 0 with the extension loaded).

## AppImage packaging and publication

`package.sh` exports the Linux preset through `build.sh`, assembles an AppDir,
and packs it using the official [AppImage/appimagetool](https://github.com/AppImage/appimagetool).
It requires bash, Python 3, the build tools above, and the complete gdCEF artifacts.
A missing appimagetool is downloaded from official release 1.9.1 into
`/home/dev/tools/appimagetool/appimagetool-x86_64.AppImage` (curl required).
`APPIMAGETOOL=/path/to/appimagetool` overrides this host tool; it never goes in
this repository. The tool may download its AppImage runtime on first use;
`APPIMAGETOOL_RUNTIME_FILE` can select a pre-downloaded runtime for offline CI.

```bash
# From the repository root, with dotnet on PATH and GODOT set as above:
bash native/package.sh                         # native/export/appimage/
bash native/package.sh /absolute/output/path
bash native/package.sh --publish --signing-key=/secure/path/release.pem   # clean worktree + release key required
python3 native/tests/package_test.py           # packaging contracts, no engine required

image="$PWD/native/export/appimage/AnimaNative-<version>-x86_64.AppImage"
"$image" --version                             # only the baked version; no engine/display needed
"$image" --headless -- --version                # read the version from the exported assembly
"$image" --headless -- --check                  # from inside the repository, see offline checks below
# Hosts without FUSE can use APPIMAGE_EXTRACT_AND_RUN=1 for these commands.
```

The version is `<UTC commit timestamp yyyyMMddHHmmss>-<short commit hash>`,
with `-dirty` for tracked changes or untracked source files anywhere in the
worktree. `build.sh` computes it before export; `ANIMA_BUILD_VERSION` becomes
`AnimaNative.Version` assembly metadata, exposed by `BuildInfo.Version` to the
launcher. `version.txt` beside the executable carries the identical value for
AppRun and `run.sh --version`. Plain editor/dotnet builds report `development`.
AppRun accepts client flags directly, or Godot flags followed by `--` and client
flags; `--headless` also works without a separator. Bare `--version` is handled
by AppRun because Godot reserves that engine flag for its own version.

AppRun writes the console transcript to
`${XDG_DATA_HOME:-$HOME/.local/share}/godot/app_userdata/Anima Native/logs/native-*.log`.
Its first line is `Anima Native <version>`, followed by the engine output.
Godot's separate `--log-file` also points into this directory (`*.engine.log`);
its own engine banner is retained. Launching never writes into the mounted
AppImage. The unpacked export's `run.sh` continues to repair executable bits
and log next to the build.

`--publish` refuses dirty sources, copies the image into `static/native/`, then
atomically renames a temporary `version.json` containing `version`, `file`,
`size` (bytes), `sha256` (lowercase hex), and `built_utc` (ISO 8601 UTC).
The image itself is also staged and renamed before the manifest becomes
visible; older `AnimaNative-*-x86_64.AppImage` files are deleted afterwards.
Concurrent publishers are serialized by `.publish.lock`. `static/native/` is
ignored by git and served by the existing static route.

**Signed releases.** Every release is signed; there is no unsigned publish.
`--publish` (and `tools/publish_appimage.py`) refuses to run without
`--signing-key=KEY`, an ECDSA P-256 private key in PEM that never lives in the
repository. Create it once, outside the repository:

```bash
python3 native/tools/make_update_signing_key.py ~/keys/anima-native-release.pem
```

It writes the key with mode 0600, never overwrites an existing file, and prints
the public key as base64 SubjectPublicKeyInfo. Paste that value into
`PublicKeySpki` in `Core/Update/UpdateSignature.cs` and build the client from
there. The publisher signs the canonical manifest bytes with `openssl dgst -sha256
-sign` (DER signature), verifies the signature against the key's public half, and
stages `version.json.sig` next to `version.json`. The signature file is renamed into
place before the manifest. The canonical bytes are UTF-8 with LF line ends and a final LF:

```
anima-native-update-v1
version=<version>
file=<file>
size=<decimal bytes>
sha256=<lowercase hex>
```

`built_utc` is not signed. `scripts/smoke_update_signing.py` contains a worked
example and checks signing, a one-byte change and refusal without a key.

The client trusts neither the server nor the transport. It offers an update only
when `version.json.sig` verifies with the baked key over those fields. Before
installing, it verifies again; the downloaded size and SHA-256 must then match
the signed values. With an empty `PublicKeySpki`, or with a missing or invalid
signature, it offers and installs nothing and logs one `update:` line with the
reason. A client built without a key therefore never updates itself. Install a
client built with the key once by hand. Clients from before signing ignore
`version.json.sig`. They update to the next published release as before; that
release must already contain the key.

The AppDir root holds `AppRun`, `anima-native.desktop`, `anima-native.svg`, and
`.DirIcon`. `usr/bin/` holds the Godot executable (embedded PCK), .NET data
folder, `version.txt`, `libmeshoptimizer.so`, every gdCEF artifact including
executable `gdCefRenderProcess`, and `fixtures/` for the offline check. No build
tool or repository model library is shipped. The full `--check` still needs a
repository working directory for its `repo:` references; normal play does not.

## Start

```bash
./anima-native.x86_64                 # or: sh run.sh — no flag is required
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --user=demo --goto=LOCATION
```

Normal play requests adaptive V-sync (FIFO_RELAXED where supported); one
`vsync: requested=Adaptive active=…` line records what the display server
reports. Bench retains its own V-sync handling. Hitch lines measure main-thread
wall time between the first and last process/physics node callbacks using two
priority probes (physics steps are summed per frame). They also report posted
C# continuations with their three costliest names, viewport render CPU/GPU,
`rest = frame − process − physics − render CPU`, slow named steps, GC, render
scale and focus. Godot drains its C# continuation queue after rendering, outside
the node probes: this time also remains in `rest`. Signal awaiters run inline
at their signal site, in the enclosing phase or `rest`. These attributions can
overlap; `rest` is logged without interpretation. Named steps inside each other are
all listed (`Main._Process` holds `WorldBuilder.TickView` with `LocationFade`, `Storeys.Apply`,
`WorldBuilder.TickModels` and `model mounts`, then `Main.TickLights` with `WorldBuilder.TickProps` and
`WeatherLayer.Scan`; `WorldBuilder.DeriveStands` belongs to a mount or a tier swap). Frame length is the wall
interval between successive first probes, including waits and the scheduler.
The 60 s summary covers hitch frames only: medians of frame/process/continuations/
render CPU/GPU and the most frequent top step names (each name once per hitch).
Detail lines retain their 300-line cap; summaries continue beyond it. Login and
boot remain unarmed. `--check graphics` includes fixture-clock arithmetic,
continuation names/order/exception checks and a live probe/scheduler check.
The bench takes its `cpuMs` from here (`HitchLog.LastProcessMs`). At boot end, `boot machine:` logs logical
CPUs, Linux one-minute load and available/total memory, plus this boot's
process CPU time, wall time and CPU/wall ratio. Missing `/proc` fields are
silently omitted; no new graphics setting is introduced.

**The launcher.** The client starts on its login screen: server address, user,
password. The server field takes the address the way one types it —
`192.168.8.244:8000` becomes `http://192.168.8.244:8000` (scheme added when
missing, blanks and trailing `/` removed; anything but http(s) is refused with a
message). After a successful login the server and the user name are remembered
and pre-filled at the next start; the **password is never stored** (nor
accepted as a flag). F11 toggles full screen (`Fullscreen`, not exclusive) at
any time — on the login screen, in the world, while the HUD types — and the
mode is remembered too (a `--bench` run and an explicit `--size` ignore the
remembered mode). Pre-fill order per field: the flag (`--server`, `--user`) >
the remembered value > empty. One log line says what was used:
`[native] launcher: server '…' (cli|file|none) user '…' (cli|file|none) fullscreen on|off — settings <path>`.

The settings file is `user://launcher.json` — Linux:
`~/.local/share/godot/app_userdata/Anima Native/launcher.json` — with exactly
the keys `server`, `user`, `fullscreen` (pure rules: `Core/Ui/LauncherSettings.cs`,
file side: `Ui/LauncherStore.cs`). A missing, empty or broken file only costs
the pre-fill; delete it to forget server and user.

**Back to the title.** The HUD's "Back to title" (game menu) and "Log out" (top
bar) end the session and return to the login screen, server and user filled in:
the native first freezes movement and drains the final position and pending room change, within one second.
Window close / Alt+F4 use the same drain. Updates are installed on the title screen, before a world exists.
the HUD page ends ITS session first (`GET /auth/status`, then `POST /auth/logout`
only for a live session — only the server can drop CEF's HttpOnly cookie, and an
anonymous logout is not a no-op on the server), CEF goes to `about:blank`, Godot
logs out its own copy if it is still alive and empties its cookie container,
and the scene is reloaded — like the browser's `location.reload()`, that frees
the world, figures, scatter and timers; the worldmap poll, the push stream and
every sync timer stop first (`StopSync`). Logging in again builds the world anew. A leave that cannot
reach the server still returns to the title; the next login's handoff ends a
session CEF may still hold before it writes the new cookie.

**Taking over another character** (game menu, Task 12). The HUD switches the
avatar on the server, sends `markResume` and reloads its page (the browser
reloads everything). Natively `markResume` is acknowledged, and the reloaded
`hud.html` that follows makes the scene rebuild the world for the new avatar
with the SAME session: the scene reloads like back to the title, but without a
logout and without the login screen — the loading screen comes up at once.
The trigger is the reload (`Core/Ui/SessionFlow.cs`): every `hud.html` load
after the session's first one (the handoff's own navigation) rebuilds, whether
`markResume` arrived before or after it — inside CEF a reload only ever means
"resume with the current session". Log: `markResume: acknowledged …`,
`character switch: the HUD page reloaded …`, `session carried over (role '…')
…`, then the usual boot stages.

**HUD settings across starts** (Task 12). CEF's profile lives in memory, so the
HUD's `localStorage` (show all, scatter distances, volumes, dock and chat sizes,
…) would be gone at every start. In gdCEF mode the page mirrors every
`localStorage` write to Godot (`window.godotMethods.hud_storage`, a binding
method of its own, not the bridge protocol); Godot keeps the entries per server
origin in `user://hud_storage.json` (Linux:
`~/.local/share/godot/app_userdata/Anima Native/hud_storage.json`, written
0.3 s after the last change, at most 256 KB — a larger write is dropped and
logged) and writes them back into `localStorage` in the login handoff on
`/health`, before `hud.html` loads. The scene reads the same entries at the
start like main.ts does: an admin's "show all locations" picks the first view,
the scatter distances the scatter LOD (`stored HUD settings: …` in the log).
No cookie and no session token is ever stored there. Delete the file to reset
the HUD settings.

Polling, push stream, boot stages (Task 10) — the browser's, ported to `Core/Sync/`:

- **World-map poll** (`c3d-worldmap`, `PollSpec.Worldmap3d`): a 1-s tick; every 3 s, every 6 s while the
  push stream is connected, at least 3 s apart; a failure doubles the interval up to the 60-s cap (3, 6, 12,
  24, 48, 60, 60 s), a success resets it; one request at a time. `GET /play/worldmap?all=1` while an admin
  has "show all locations" on (applied live: dropped places go, added ones are built, a failure rolls back with
  the toast "The view could not be switched.").
- **Push stream** `GET /events/sync` (online): `presence`/`world` frames poll at once (respecting the 3 s); a
  resync after the first drops what was in flight; 35 s deadline (+10 s sleep tolerance), retries 5 s doubling
  to 60 s, `bye` stops it. One line `sync stream connected|connecting|waiting …` per change in the log.
- **Locations** `GET /world/locations?view=3d` with `If-None-Match` (304 keeps the cache): re-synced every 120 s,
  when a poll's `locations_rev` differs, and forced when a poll brings a place the world does not have yet
  (which is then built).
- **Connection**: a failed poll (not a 401) → HUD `connection: lost`, the next good one → `ok`; the clock is
  sent only when it changes. **Any 401** → back to the login screen like "Back to title" but without a logout
  call; server and user stay filled in, the screen says the session ended.
- **Boot stages**: the login screen stays up as the loading screen (bar, stage in words, the retry/failed
  line) and fades at `visible`; the HUD gets the same `boot` messages. Native points: world (boot data in,
  retried 1, 2, 4, 8, 15 s), scenes (the recipe of the own place is there: the avatar's, or the one the start
  looks at), tiles (that place stands), visible (next frame), figures (first map's figures + their models), arrival
  (immediately after; no embodied take-over yet). `boot stages: world … ms, …` in the log. The other places of
  the start ring and the world props follow after the picture (`WorldBuilder.Filled`; `world … (whole after … ms)`
  in the log), the scatter too, on a worker. `--bench`, `--offline`, `--shot` and `--fly` still wait for the whole
  ring, the world props and the scatter before `visible`; there `scenes` and `tiles` mean all of the ring.
- **What starts when**: with `world` the clip listing, the clips and the models of the first map's characters
  (`FigureManager.PreloadModels`, the avatar first; whoever stands more than 35 m from it with the low model, and its
  figure begins on that tier; the avatar's `/model3d` by itself, those of all others through
  `GET /play/figure-models`, 16 at a time, the nearest first, singly when the server has no such route), the scene recipes (8 at a time) and the surface library, all
  beside the ground. Places are mounted two at a time, the own ones first. A place asks for all its models at once, the nearest first (`WorldBuilder.RequestModels`).
  Downloads side by side: 8 models of places and scenery (`ModelCache.DownloadWidth`), 12 files in all
  (`AnimaApi.DownloadWidth`). `--check start` holds the answers back one by one and checks this.

Labels and the performance readout (Task 11) — the browser's CSS2D layer as a screen-space overlay
(`Ui/LabelOverlay.cs`, canvas layer 1, under the HUD; never takes the mouse):

- **Name tags** (`Figures/NameTags.cs`): a column [speech bubble, name, activity] centred over each figure's head
  (height + 0.45 m), shown while the camera is closer than 55 m; the name of a traveller reads `🚶 HH:MM Name`,
  the avatar's in gold. The HUD's `sayBubble` puts a bubble over the speaker (at most 140 characters, 22ch wide,
  3.5–12 s). Rules: `Core/Overview/OverviewLabels.cs`, vector-checked (`shared/test-vectors/overview_labels.json`).
  Worldmap `badges` (Task 107) draw in a separate 11 px run, 3 px after the name, using the event pins' emoji font
  fallback. Polls update or remove the badges in place, preserving the name's text, metrics and anchor height.
  Titles are retained as supplied; this pointer-transparent overlay has no hover tooltips.
- **Location names** (`World/LocationLabels.cs`): every non-area place, serif small capitals in gold, 2.2 m above
  the place's height on its ground; no distance limit.
- **Event pins** float 3.5 m above the top of their place measured from its ground (`pinY`, vectors in
  `event_pins.json`); a pin whose event turns into a danger is rebuilt; every poll places them again.
- **Performance readout**: while the HUD's overlay is on (game menu), the `perf` message every 300 ms — fps over
  1 s, worst frame, triangles and draw calls (Godot's frame monitors), visible vertices (1 s walk); the other
  fields are 0 (no native source). The status line shows `N labels (x ms)`.

Arguments after `--` (no .env; all optional):

| Argument | Meaning |
|---|---|
| `--server=URL` | pre-fills the server field for this start, over the remembered one (http(s); `host:port` gets `http://`) |
| `--user=NAME` | pre-fills the user field, over the remembered one (the password is typed in, never passed or stored) |
| `--goto=ID\|NAME` | anchor: location id, or a case-insensitive name substring (the browser bench's `&goto=`) — the start camera looks at it, the 2 m tiles load around it; without it the avatar's location, else the world origin |
| `--bench` | run the camera drive once the world has loaded (see "Bench") |
| `--bench=kessel-motion` | the bench drive with everything that moves (Paket 6): trains, drones with searchlights, flying cars, a blimp, 24 moving props; see "Moving scenery bench" |
| `--bench=kessel-blocks` | the bench drive through 50 backdrop buildings (Paket 5) — copies of the ones the world has; see "High-rise quarter" |
| `--bench-lights` | the bench drive with the Paket 3 lamp load (32 lit + 60 halos/pools, budget 32; see "Lights on the gate") |
| `--bench-rain` | the bench drive in forced heavy rain (rain 1, wetness 1; the world's wind, else none) at the player's rain level, also in a world without weather; see "Rain and wet streets" |
| `--size=WxH` | window size; a bench run defaults to `1920x1080` (the result reports the size actually rendered) |
| `--vsync=on` | keep V-sync during the bench (default: off for the run, restored after) |
| `--quit-after-bench` | exit after the result file is written |
| `--no-scatter` | hide the scatter AND the undergrowth (default on, like the browser; = `&scatter=0`); the bench flags say `scatter: false` |
| `--plain-ground` | keep the S1a one-colour terrain (no `/play/terrain-layers`, no surface textures); the bench result's `ground` key says `ground[plain: --plain-ground]` |
| `--no-hud` | no HUD even when gdCEF is linked (the S2/S3 bench numbers were taken without it) |
| `--no-water` | no water lift / water variant (= the browser's `&water=0`); the bench flags say `water: false` |
| `--garment-push` | the GPU garment push ON (default off): garment and card-hair vertices pushed out of the body capsules in the vertex shader; see "Garment push" for what to look for |
| `--msaa=0\|2\|4\|8` | 3D multisample anti-aliasing of the main view; overrides the menu's Graphics tab for the whole run. Not given: the stored Graphics tab level (`av3d.view.graphics.v1`, default 2×), a bench run always 2×, the players' default (4× until 2026-12-25; every result carries `msaa`, compare only equal ones); `0` for a weak GPU or a comparison with an old `--msaa=0` result (the bench start line logs it) |
| `--offline=DIR` | build from a payload dump (`tools/dump_payloads.py`) instead of a server: no login, no HUD; prints the world/scatter/figure/shader summary lines and quits (with `--bench`: runs the drive, then quits) |
| `--verify` | § B5a: log the full verify table of every mounted location (default: only a location with a deviation is logged, like the browser without `?verify=1`), plus each mount's `places[…]` line (Task 19) |
| `--check` | offline self-test from `fixtures/` (see `fixtures/README.md`), then exit 0/1 |
| `--check verify` | only the § B5a section of the self-test (both fixture worlds, `Check/VerifyCheck.cs`), then exit 0/1 |
| `--check storeys` | only the storey section (`fixtures/storeys/`, `Check/StoreysCheck.cs`: the switch at runtime, hole, marks, labels, pointer), then exit 0/1 |
| `--check fidelity` | only the model-fidelity section (`fixtures/fidelity/`, `Check/FidelityCheck.cs`: neutralisation, clip, cutouts, depth cut, tier swap, re-datum, sweep), then exit 0/1 |
| `--check props` | only the props section (`fixtures/props/`, `Check/PropsCheck.cs`: slots, mirrors, prop lights, doors, ambience), then exit 0/1 |
| `--check terrain` | only the CDLOD terrain section (`Check/TerrainCheck.cs`), then exit 0/1 |
| `--check water` | only the water section (`Check/WaterCheck.cs`, `fixtures/water/`: shaders, shore gradient and foam band, waterfalls, underwater ghost, prop water sheets; with a display also W5: the ghost through the water, not through a house in front of it), then exit 0/1 |
| `--check scatter` | only the scatter section (`Check/ScatterCheck.cs` on the fixture world: the S3 reference vectors, the runtime layers, and the Task 26 worker build — a moved window returns before it is rebuilt, a stale build is thrown away, the way back equals the reference), then exit 0/1 |
| `--check veil` | only the exploration veil (`Check/VeilCheck.cs`, `fixtures/explored.json`: shaders, cells texture, soft edge, crossfade, strength, colour), then exit 0/1 |
| `--check stream` | only the terrain streaming section (`Check/StreamCheck.cs`: a fake server answering height, statistics and mask batches for a ten-tile strip — batches, LRU, windows, `height_sig`/`terrain_sig` reloads, re-datum, re-index), then exit 0/1 |
| `--fly=M[,DEG]` | after the boot, fly the camera target M metres in a straight line (heading DEG: 0 = +x, 90 = +z) at 50 m/s, let the stream settle and log `fly done …` (tiles taken/evicted, the longest frame, the longest frame while streaming); with `--offline` it then quits |
| `--shot=DIR` | terrain look stage 1, with `--offline`: once the world and its scatter settled, write PNG frames of the look switches to DIR — `<name>-all-on`, `-no-vegetation-shadows`, `-no-ssao`, `-no-sky`, `-all-off` (the bench-matrix switches, `App/MainShot.cs`) — then quit. Needs a real renderer (a display, not `--headless`) |
| `--shot-cam=DIST,YAW,PITCH[,X,Z[,Y]]` | the camera for `--shot`: distance (m), yaw and pitch above the horizon (degrees, −60…85; below 0 the camera looks up, and never sinks into the ground), optional target x/z and its height Y in metres above the ground there (default 1.5) — a roof sign on a 30 m house: `40,20,12,0,0,31` |
| `--shot-hour=H` / `--shot-name=PREFIX` | the game hour of the `--shot` pictures (default: the dump's clock) / their file name prefix (default `shot`) |
| `--shot-time=S` | the motion second the `--shot` pictures are taken at (S ≥ 0): the moving scenery, the lamps' and signs' flicker stand there and the shaders' clock at 0, so two runs of a still world agree. Figures and raindrops keep running. Default: the running clock |
| `--shot-sets=A,B` | only these pictures of `--shot` (default: all). Terrain look stage 3 adds `-no-ground-detail` (all four ground parts off = the Graphics tab's "Ground detail" off), `-no-slope-rock`, `-no-ground-normals`, `-no-ground-macro`; stage 5 adds `-no-far-undergrowth`; Paket 2 adds `-no-bloom` (the world atmosphere's glow off) and `-no-atmosphere` (the whole atmosphere off = today's look); Paket 3 adds `-no-prop-lights` (every lamp, halo and light pool off) and `-budget-6` (the light budget forced to 6: effect selection + light pools); Paket 4 adds `-no-rain` (no drops, streaks or sound; the streets stay wet) and `-dry` (no weather at all — bit-equal to the same world without a `weather` block). Paket 5 adds `-no-signs` (every neon sign and its light off) and `-no-facade-props` (fire escapes, air conditioners, pipes, awnings and walkways off). `-no-zones` switches the atmosphere zones off (§ A17d); with zones a picture shows the look of the place the camera looks at, at once (no 2 s blend). A software renderer (llvmpipe) has no 2× MSAA and draws neither fog nor SSR with it, the default: add `--msaa=0` there. Wetness and rain jump to their target for a shot (no 10 s ease), and `--shot-hour` also sets the night factor (lamps, lit windows) of the shot. The atmosphere and the skyline come from the dump's `worldmap.json` (`atmosphere` / `backdrop` blocks, contract § A17b/§ A17c), as on a live server; `--shot-hour` is the GAME hour — a world with a fixed or ranged visible hour draws its own hour for it |
| `--check grounddetail` | only the ground detail section (`Check/GroundDetailCheck.cs`, terrain look stage 3): the detail-off programs byte-identical to e4ff99e4b's (SHA-256), the detail programs' 49 / 59 uniforms and their normal in both the sun and the hemisphere term, the slope-rock weight, the vegetation rule, the relief bake on known gradients and its distance fade, the macro bounds, the far blend, the switches on live materials, the shipped rock textures and (D6, stage 5) the far undergrowth pattern: its fade against the instances' coverage, strength, octave choice, look by hand and its place in the program, then exit 0/1 |
| `--check shadow` | only the shadow section (`Check/ShadowCheck.cs` on `fixtures/s3c`: the browser's caster classes, the 140 m caster box gate, the cluster budget, the scatter hemisphere term, the compute-fog default), then exit 0/1 |
| `--check weather` | only the weather section (`Check/WeatherCheck.cs`: W1 the 10 s ease, W2 a closed room's dry mask, W3 a shelter prop's mask, W4 the puddle mask, W5 the wet hull material, W6 SSR only on "full", W7 a lamp streak, W8 the sound level and muffle, N1 `--shot-hour` night factor, W9–W13 the weather by place of the atmosphere zones: the ground's map, the switches, streaks and air, wet buildings and props; the drop/process/streak shaders compile), then exit 0/1 |
| `--check zones` | only the atmosphere zones (`Check/ZoneCheck.cs`, contract § A17d: outside, deep inside, a `today` zone, `no-zones` and the key gone are bit-equal to stages without zones; half way at 60 of 120 m, no step at the outer edge, the 2 s blend after a jump, a house counts by its centre, lamp budget and light pools, standing still mixes nothing), then exit 0/1 |
| `--check motion` | only the moving scenery (`Check/MotionCheck.cs` on `fixtures/motion`, written by `scripts/make_motion_fixtures.py`): a fan, a string of lanterns, a traffic light and a plume (`Check/SmallMotionCheck.cs`: the turning part, the lean in the wind, the lamp in turn, the rain); the pictures change on time and take the light with them, the ticker's run, the hologram's turn, `no-motion`, a cut copy. With a display (or `xvfb-run`) it also reads the drawn pixels; `ANIMA_MOTION_SHOTS=DIR` keeps the pictures. Railways (`Check/ViaductCheck.cs`): pillars and deck, a train on the beat, its one light, trembling lamps, its sound, the hole in the deck for the overview. Air (`Check/FlightCheck.cs`): drones keep their path and turn at its ends, a searchlight is one source of the light budget and lands where it points, the blimp fades in, the hum, moving scenery off = nobody there; with a display the lit ground and the far traffic of a skyline |
| `--check signs` | only the neon signs (`Check/SignCheck.cs` on `fixtures/signs`, a "HOTEL" written by the server's sign builder: size, both tiers, the dark letter, the tubes following the light's flicker, the stutter of a broken letter, a cut copy, `no-signs`), then exit 0/1 |
| `--check blocks` | only the backdrop buildings (`Check/BlockCheck.cs` on `fixtures/blocks`, written by `tools/blocks_fixture.py`: they block, the tiers full / low / far, the far picture's box and window cells, shared meshes and materials, lit windows, shadows, `no-facade-props`, the bench quarter), then exit 0/1 |
| `--check light` | only the light section (`Check/LightCheck.cs`: the game-hour stage at 6/7/9/12/18/22 h, hemisphere, shadow fit, material policy, MSAA option; with a display also L10/L11 of `Check/GlowCheck.cs`: the burnt-out patch of a lamp at a bright wall under bloom, a screen beside its own light), then exit 0/1 |
| `--check placement` | only the room placement section (`Check/PlacementCheck.cs` on `fixtures/placement`: seats, sit/lie surfaces, server points at the room floor, corridor stand, huddle on the tile ground, storey switch, closed interior, the fallback pool), then exit 0/1 |
| `--check walk` | only the NPC walk section (`Check/WalkCheck.cs` on `fixtures/walk`: neighbour facing, treading water with the root eased to the mirror and the ghost, a door route, a 10 m run, a stair ride, swimming), then exit 0/1 |
| `--check bridges` | only the bridge-clip section (`Check/BridgeCheck.cs` on `fixtures/bridges`: get-up-chair / get-up-bed re-locked, pinned, lifted and turned per rig, planted feet measured on the rendered bones, the hand-over and the kept spot, a ramping start-walk, the deadline), then exit 0/1 |
| `--check pairs` | only the pair-clip section (`Check/PairCheck.cs` on `fixtures/pairs`: the halves' root paths, the anchor transform on the ground / a seat / a room, lockstep on the pair order's one clip clock (Q3/Q3b, no resync), a frozen world (Q4), the solo fallback, a handshake ending a bridge, the one-shot's end, the bind anchoring of every body), then exit 0/1 |
| `--check orders` | only the motion-order section (`Check/OrderCheck*.cs` on `fixtures/orders`, numbers in `fixtures/README.md` "Orders world"): furniture approaches R1–R17, and the pair orders of plan E5 — the joint start R18/R18b/R19/R19b, tempo/finale/alt revisions R20–R22, a free pair's approach R23, the held avatar R24/R24b, a solo scene's clock R25, a furniture pair's end R26 (with R14), the walking avatar R27–R27d — then exit 0/1 |
| `--check travel` | only the journey section (`Check/TravelCheck.cs` on `fixtures/travel` + `fixtures/orders/travel_route.json`, numbers in `fixtures/README.md` "Travel additions"): a journey plays its travel order — the drawn point on the route whatever the row says T1/T1b/T2, lateral avoidance in the open T4/T4d, the window merge and the row without order T6b/T6c, the arrival T6, the freeze T8, the own travel line T7, the window refresh T9 (one `windows=1` request when the drawn window runs short, plan E7 Task 5) — the party followers F1–F6 (formation behind the leader, the corner, the snap, the hand-over to the rows) and the formation behind a freely walking avatar leader "free F4–F7" (hold after the halt until a map fetched after the server settled, the 8 s cap, a seated follower stays out, a teleport starts a new trail; plan E7 Task 8) — then exit 0/1 |
| `--check channels` | only the channel-guidance section (`Check/ChannelCheck.cs`: the cases of `shared/test-vectors/channel_frame.json` through two real figures and the pair frame, guided against unguided, the engine-stepped frame, the cost of a pair frame; the surface: channel opening, mouth, readout reports, cost), then exit 0/1 |
| `--check channels-real` | dev tree only, never part of the plain `--check`: the pair contact measured on REAL models and pair clips (`Check/ChannelRealCheck.cs`). `ANIMA_PAIR_REAL_DIR` names a directory built by `scripts/make_pair_real_fixture.py` (model files with their stored collision records, the clip listing, a package-default motion payload — user data, outside the repository); unset or empty = a SKIPPED line, exit 0. Per clip three cases — 1.70 m, the models' real heights without the pair height, and with it — one loop at 32 phases each: engagement, the straight part's miss, the bent tip, needed bend against the limit, the mouth with the jaw bone and morph found, opening recomputes, the tip against the partner's capsules, and the pair height (sample cost per tick, gap, each figure's offset, stance and range, held-ankle drift, smallest knee bend). Asserted: offsets exactly 0 at 1.70 m, the offset in the hips the partner snapshot read (the frame order), compensated never worse than none on mean needed bend and mean vertical miss (when the solve applied an offset; with none applied the two differ only by the sample's settle noise), no over-extended knee. `ANIMA_PAIR_REAL_SHOTS` = a directory for the table (`channels-real.json`) and one pose file per case, rendered by `blender -b --python scripts/render_pair_obj.py -- IN OUT` (the headless client draws nothing) |
| `--check poseshapes` | only the pose shapes section (`Check/PoseShapeCheck.cs` on `fixtures/poseshapes`: import, weights against hand numbers, deformed vertices, nothing written on an unchanged pose, zero allocations, cloth motion on and off, model swap, underwater ghost); `ANIMA_POSE_FIGURE=<GLB>` adds a real figure's weights. Then exit 0/1 |
| `--check clips` | only the lazy clip-fit section (`Check/ClipFitCheck.cs` on `fixtures/bridges` + `fixtures/pairs`: what the build fits, bridges and a pair half asked for the first time later — the figures hold, then play — and every lazily fitted clip against an eager fit: keys, extras and poses bit for bit; C9 the gait clips' own speed on the real rigs, plan E7 Task 3), then exit 0/1 |
| `--check meshdata` | only the mesh data of the figures (`Check/MeshDataCheck.cs`: the arrays the parse worker reads equal the engine's bit for bit for every skinned fixture file; building templates and bodies, a tier swap, a new secondary motion and a pick fetch no mesh back from the engine), then exit 0/1 |
| `--check rest` | only the resting figures (`Check/FigureRestCheck.cs` on `fixtures/bridges`, numbers in its header: the same figures posed every frame and out of view — same places, facings and clips in every frame, 8 poses a second, the first seen frame shows the same pose), then exit 0/1 |
| `--check figures` | only the figure section (`Check/CheckRunner.cs` `CheckFigures` on the fixture world: whole library, set chain, actions and aliases, activity clips, one-shot hold, model revision, model queue, tiers 25/35, the importer cross-check `rest_reference.json`), then exit 0/1 |
| `--check-bench` | offline bench smoke: fixture world + a 0.5 s warm-up / 2 s drive on the headless dummy renderer, then exit 0/1 (with `--scatter`: the fixture's scatter layers ride along) |

Camera (the browser's overview camera, `Ui/OverviewCamera.cs` + `Core/Overview/OverviewControl.cs`):
the world starts framed whole (`world_bounds`); left drag pans by grabbing the ground, right/middle drag
or Shift/Ctrl/Alt + left drag orbits and tilts, the wheel zooms towards the cursor (the point where the cursor's
ray meets the terrain, `OverviewControl.HitTerrain` — heights reach ±300 m since terrain look stage 2), W/A/S/D and the
arrows move, Q/E turn by 45°, + / − zoom. A release under 4 px (orbit) / 0.15 m (pan) is a click.
With the HUD up, F and Enter open the chat, M opens/closes the menu, a click on a figure shows its
plaque, and the plaque's "Zoom to" flies to it (4.5 m, no follow); an open chat shifts the picture
out of its way (the browser's view shift, as a Godot frustum offset).
The status line top left reports what was loaded; per-location
failures are logged to the console (`[native] …`).

Photo mode (Task 95): **F2** enters after boot, unless the HUD is typing. **F2/Esc**
returns to the exact previous overview, follow or first-person camera. WASD flies
in the view plane, Q/E moves down/up, mouse drag looks around, and the wheel
changes speed exponentially (0.5–20 m/s, initially 4; Shift ×3). Flight uses real
frame time capped at 0.1 s. The avatar holds its place without steering while
keeping its animation; other figures and the world keep running. The open location
and shown storey stay selected. HUD, labels, pins, markers, portraits and travel
lines are hidden; a small English hint remains. **F3** toggles a free camera with
the same flight controls, hint layer and avatar hold (**F3/Esc** leaves), while
keeping the HUD and markers visible and taking no photos on **Space**. The free
camera flies at room scale: initially 1 m/s, the wheel between 0.1 and 20 m/s, and
mouse look at half photo mode's rate (0.0025 rad/px against 0.005). Each mode keeps
its own wheel speed for the session (`PhotoControl.PhotoModeFlight` / `FreeFlight`).

Every input event reaches `Main.HandlePhotoInput` twice — through the HUD overlay's
`ScenePhotoInput` hook and through `Main._Input`, in either order (after a scene
reload, a character switch say, `Main` comes first). The first call decides for the
event and the second returns that decision (keyed by the event's instance id): two
separate decisions once kept a release over a HUD panel from the page, which left
the overlay's pointer capture on the HUD, so after leaving the free camera every
mouse drag went to the page and the view could no longer be turned.

**Space** captures a frame without the hint, encodes JPEG at quality 0.9 on a
worker (longest side ≤2048), restores the camera/HUD, then uploads through the
authenticated player upload and opens the shared screenshot photo dialog via
bridge v4 `openScreenshotPhoto`. Repeated Space is ignored while busy. F2/Esc
cancels a pending shot/upload silently; failures use the native HUD toast path.
`--check photo` (also included in full `--check`) exercises production camera
state, avatar/report guards, multipart JPEG, bridge handoff, failures and
cancellation. Headless checks substitute only readback pixels at the actual
render-frame boundary; they do not prove GPU screenshot pixels.

## Bench

The same drive as the former browser client's `?bench=auto&goto=<loc>`: THE file
`shared/bench/camera_path_v1.json` (embedded into the assembly from the
repository at build time — no copy in `native/`), relative to THE same anchor
(`pickBenchAnchor`: `--goto` exact id beats name substring, position from the
`/play/worldmap` row, y = the `/play/heightfield` overview bilinear and
border-clamped, frozen at run start; no goto → the avatar's location → origin),
the same phase rule (warm-up `warmup` s at keyframe 0, then `duration` s; the
transition frame establishes t = 0, only later intervals count) and the same
summary (`summarize`/`percentile` of the browser scene's `benchStats.ts`).

Measuring (on the PC with the GPU; login screen first, the run starts after
terrain, tiles, buildings and the first poll's figures have loaded):

```bash
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=<loc> --bench
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=<loc> --bench --quit-after-bench --size=1920x1080
```

Compare with the browser at the same window size and the same switches: the
native client draws water and scatter by default like the browser
(`flags.water` / `flags.scatter` say what was drawn); `--no-water` ↔ `&water=0`,
`--no-scatter` ↔ `&scatter=0`, e.g.
`http://192.168.8.244:8000/play?bench=auto&goto=<loc>&scatter=0&water=0` against
`… --bench --no-scatter --no-water`.

With scatter on (both layers, see "Scatter"):

```bash
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=<loc> --bench --scatter
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=<loc> --bench --scatter --quit-after-bench --size=1920x1080
```

against `http://192.168.8.244:8000/play?bench=auto&goto=<loc>&water=0` (scatter
on is the browser's default). The run waits until the prop meshes of the start
window have landed (≤ 60 s, logged as `scatter settled …`); the result carries
an extra key `scatterLayers` (what both layers drew at the end of the drive), and
every 5 s a `[native] scatter …` line logs instances and triangles per layer.

The result is printed as ONE line `[bench] result {json}`, written to
`user://bench-<yyyyMMdd-HHmmss>.json` (Linux: `~/.local/share/godot/app_userdata/Anima Native/`,
the path is printed) and shown in a panel (selectable, "Copy JSON"). Keys: the
browser's (`backend: "godot-forward+"`, `path`, `pathVersion`, `duration`,
`warmup`, `flags` {goto, scatter, water, vsync}, `anchor` {pos, locationId,
heightSource}, `size`, `frames`, `seconds`, `fpsMean`, `frameMsMedian`,
`frameMsP95`, `cpuMsMedian`, `cpuMsP95`, `gpuMsMedian`, `callsMedian`,
`trisMedian`, `fps`, `gpuMs`, `draws`, `triangles`) plus `renderCpuMsMedian`,
`godot`, `gpu`, `cpu`, `msaa` (the 3D samples of the run, Task 26), and after the stream keys `figures`,
`figuresAnimated` (the figures moving every frame) and `clipMemMiB` (their clip memory, Task 35). Per frame: `dt` = wall delta (unclamped), `cpuMs` = the time
all node callbacks (`_Process`) of the frame took, `HitchLog.LastProcessMs` (until 2026-12-25 `Performance.TimeProcess`, which
repeats the longest step of a second: do not compare across that date), `renderCpuMs`/`gpuMs` = the viewport's measured render
CPU/GPU time, draws/triangles = `RenderTotalDrawCallsInFrame` /
`RenderTotalPrimitivesInFrame` (read in `_Process`, so they describe the
previous rendered frame). V-sync is off during the run unless `--vsync=on`.
The free camera is switched off for the run and handed back afterwards.

Every result ends with the extra keys `ground` (Task S3b): `ground[layers=…]`
when the browser's ground material was drawn, `ground[plain…]` (with the
reason) when the plain one was — compare only runs where it says `layers` —
and `water` (Task S3c): `water[areas=… tiles=… kinds=… wet_texels=…]` when the
water variant was drawn, `water[off: --no-water]` / `water[none…]` otherwise.

### The E3 gate (Task 26)

Against the spike's numbers (`development_instructions/bericht-native-spike.md`, Mondscheinsee at **3816×1030**:
61.0 fps / 16.0 / 19.9 ms median / P95 with scatter and water, 77.7 / 12.5 / 16.0 ms without; 226 / 193 draws,
5.70 M / 4.04 M triangles) at the SAME size — `--size=3816x1030` (or fullscreen on that monitor):

```bash
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Mondscheinsee --bench --quit-after-bench --size=3816x1030 --msaa=0
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Mondscheinsee --bench --quit-after-bench --size=3816x1030 --msaa=0 --no-scatter --no-water
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Mondscheinsee --bench --quit-after-bench --size=3816x1030
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Mondscheinsee --bench --quit-after-bench --size=3816x1030 --no-scatter --no-water
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Mondscheinsee --fly=2000
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Mondscheinsee --fly=2000 --no-scatter
```

The spike ran WITHOUT MSAA (it came with Task 21) and with the HUD, so the `--msaa=0` runs are the comparison; the
default runs (MSAA 2×, what players see) say what the anti-aliasing costs. Pass: median and P95 of the `--msaa=0` runs not worse than the
spike's run with the same scatter/water switches (the result's `size` must read 3816x1030); draws, triangles and `msaa` reported;
the fly drive's `max while streaming` below 33 ms with scatter on (the bench drive stays inside the boot ring, so
its `streamMaxFrameMs` is normally null — the fly drive is the streaming probe). Every result also goes to the
server's `logs/bench.jsonl`.

### Lights on the gate (Paket 3)

`--bench-lights` (implies `--bench`) adds the lamp load of `Core/Bench/BenchLightLoad.cs` round the anchor before
the drive: 32 strong lights within 8–36 m (half of them downward spots) and 60 weaker ones within 40–110 m (neon on
every third) that only show their halo and light pool; the budget is forced to 32 for the run. The result's extra key
`lights` says what the pool showed at the end (`lights[budget=32 sources=92 lit=… pools=… load=32+60]`; every run
carries the key, without `load`).

```bash
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Mondscheinsee --bench --quit-after-bench --size=1920x1080
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Mondscheinsee --bench-lights --quit-after-bench --size=1920x1080
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Mondscheinsee --bench-matrix=budget-6,no-prop-lights --quit-after-bench --size=1920x1080
```

**Target:** on the reference machine of the E3 gate (the laptop iGPU above), the `--bench-lights` run's median frame
time at most **1.5 ms** above the plain `--bench` run of the same size and switches, and its P95 at most **3 ms**
above. The budget tops out at 32 lamps and 32 light pools; Godot clusters 64 lights per type (`max_clustered_elements` = 64),
because a point lamp with a `glow_m` brings a second, negative one (`PropLights.NearRangeM`). `--check light` under
`xvfb-run` draws 32 such lamps in one view (L12): at 32 half of them were dark.

**Measurement:** not taken yet — it needs the GPU PC (this container's Godot runs headless on the dummy renderer).
Enter the three results here with the date and the `gpu` key. **If the target is missed, the Graphics tab's default
becomes "Lights: medium"** (`DEFAULT_GRAPHICS_PREFS.lightLevel` in `hud/src/game/prefs.ts` and `GraphicsPrefs.Defaults`
here, with the vectors), so a world with a budget above 16 is capped at 16 unless the player raises it.

### Rain and wet streets (Paket 4)

The atmosphere block's `weather` (contract § A17b, `Core/Sky/Weather.cs`, `World/WeatherLayer.cs`). **Without it
nothing below exists**: `MainLights` creates no `WeatherLayer`, the global shader uniforms `wx_*` stay 0 and every
ground shader skips its wet stage behind `if (wx_h.x > 0.0)` — a world without weather looks and sounds as before
(`--check grounddetail` D0/D5 still match the pinned pre-Paket-4 hashes once the four weather pieces are stripped).

- **One truth, soft:** the client draws `weather.now` (the server's rule for fixed/season) and eases rain and wetness
  linearly over 10 s toward a changed value (`WeatherRamp`).
- **Drops:** one `GPUParticles3D` of up to 9000 streaks in a 36 × 16 m box that follows the camera, as many of them
  as the rain says (rain × 9000, "simple" half of that: the particle shader reads `AMOUNT_RATIO`); the particle
  shader kills a drop above a roof (dry mask) and the draw shader is LIT, so a drop under a lamp is brighter than one
  in the dark — the real lights do it, no fake. The camera inside a room = no drops.
- **Dry mask:** a 128 × 128 texture of 0.5 m texels round the focus (rebuilt when the focus moves 8 m or every
  1.5 s): every hull footprint and every `shelter` prop's turned mesh box from above, with its roof height. The
  particles, the ground's wetness, its puddles and the sound read the same mask. A footprint is measured once per node
  and kept while its transform stays; an unchanged mask is not uploaded again.
- **Wetness:** the ground shader darkens (×0.62 at full) and smooths (roughness to 0.22) flat ground; slopes between
  normal y 0.85 and 0.5 fade out; puddles per kind (`meta.puddles`) from a two-octave world noise on ground flatter
  than 0.97, roughness 0.04 with ripples while it rains, and cheap splash brightening near the camera ("full" only).
  Hulls and props are wet **per material, not per pixel** (deviation from plan D5): their outdoor materials get the
  darker albedo and lower roughness as a whole (hull k 0.6, prop k 0.5); a roof is no wetter than a wall. Three rules
  keep that honest (review 2026-12-20): a **cut twin** (`CutMaterials.Convert`, the ShaderMaterial every hull with
  doors or windows and every occlusion shell wears) is wet through its `albedo` / `roughness` uniforms; a surface
  wearing the model cache's **shared** material gets an outdoor copy first (one per material and share), so the indoor
  placements of the same model stay dry; a wet material carries its dry values as meta `wx_orig` (`Duplicate` copies
  it, `CutMaterials.Convert` carries it over), so a copy made while it rains is registered dry and is wet only once.
  The placements are walked a slice per frame (24), never all in one frame; a shot walks them all at once. A per-pixel normal weighting would need a shader of its own per prop material — not worth it at this
  distance; the ground carries the look.
- **Reflections — streaks plus SSR, why both:** a wet night street reads as wet through the long smeared lamp
  reflections on the ground, not through a mirror. Godot's SSR alone gives short, noisy reflections that stop at
  the screen edge and vanish for a lamp outside the view, and it costs a full-screen pass. So the base is cheap
  **streaks**: one additive, unshaded soft ellipse per lit lamp (at most 32, the light pool's cap), centred on the
  lamp's MIRROR POINT on the ground (P = C + (L − C) · h_cam / (h_cam + h_lamp), where a flat water surface shows the
  lamp) and stretched toward the camera: width w = clamp(0.3 + 0.06 · lamp height, 0.3, 1) m, length
  clamp(w / sin²θ, w, 8) m with θ the view elevation at P — a flat view is a long streak, a top view a round soft
  spot. Brightness 0.3 · min(energy, 4) / 4 · wetness, faded to 0.35 of that between 35° and 75° elevation, so a
  strong lamp never paints a white bar; a mirror point inside the dry mask gets no streak
  (`WeatherMath.Streak`, tests in `tests/WeatherTests.cs`). The wet ground also lowers its SPECULAR to 0.35
  (F0 ≈ 0.02, water instead of 0.04), so the spots' own highlight on the wet asphalt stays a sheen. They run on
  "simple" and "full". On **"full"** the Environment's SSR is switched on in addition (48 steps, depth tolerance 0.3)
  while wetness > 0.05, for the wet sheen of signs and windows in the puddles; it is restored when the weather goes.
  Decals were not used: they share the 32 clustered slots with the light pools. **Limit:** a streak needs a real
  lamp of the budget — lit windows, halos beyond the budget and signs without a light are mirrored only by SSR, so
  only on "full".
- **Sound:** a procedural 4 s rain loop (filtered noise with sparse drips, seed 4711) on its own bus "Rain"; volume
  0.55 · rain^0.7, a lowpass 16 kHz outdoors → 800 Hz indoors or under a shelter (eased, τ 0.6 s). Follows the
  Audio tab's ambient switch. Silent without weather.
- **Graphics option "Rain"** (`GraphicsPrefs.RainLevel`, HUD Graphics tab, shared vectors
  `shared/test-vectors/graphics_prefs.json`): off = no drops, splashes, streaks or SSR (wetness, puddles and sound
  stay), simple = half the drops + streaks, full = all drops + splashes + streaks + SSR. Default **full**.
- With atmosphere zones the weather belongs to a place: see "Atmosphere zones".
- Checks: `tests/WeatherTests.cs` (spec parse, ramp, dry mask, puddle field, mesh numbers, levels, sound),
  `--check weather` (above), the bench matrix variants `no-rain` / `dry`.

```bash
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Mondscheinsee --bench --quit-after-bench --size=1920x1080
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Mondscheinsee --bench-rain --quit-after-bench --size=1920x1080
```

The result's extra key `rain` says what ran (`rain[level=full rain=1 wet=1 drops=9000 streaks=… ssr=on materials=… forced]`).

**Target:** on the reference machine of the E3 gate, the `--bench-rain` run's median frame time at most **2 ms**
above the plain `--bench` run of the same size and switches, and its P95 at most **4 ms** above.

**Measurement:** not taken yet — it needs the GPU PC (this container's Godot runs headless on the dummy renderer).
Enter both results here with the date and the `gpu` key. **If the target is missed, the Graphics tab's default
becomes "Rain: simple"** (`DEFAULT_GRAPHICS_PREFS.rainLevel` in `hud/src/game/prefs.ts` and `GraphicsPrefs` here, with
the vectors).

### High-rise quarter (Paket 5)

A backdrop building (contract § A9a "Kulissengebäude") is a world prop with rules of its own in `World/WorldPropsLayer.cs`:

- **Three tiers, never hidden:** full below 60 m, low below 150 m, beyond that the server's far picture (tier `far`: the
  same walls and the same lit windows in two untextured materials, about 60 KB). The lines move with the detail distance
  (half to twice); a tier is left only 10 % beyond its line (`WorldPropMath.BuildingTier`). A row without `far` stays low.
- **Shared by content:** the buildings carry byte-equal textures, so `Core/Gltf/GlbShare.cs` names every material by its
  content and takes the textures off a known one BEFORE the import: each texture is decoded and held once, however many
  houses stand. Equal buildings are one model; their glass shares one material per light pattern (the server hands out
  eight), so Godot's Forward+ renderer draws equal surfaces as instances.
- **Shadows:** walls, roof and module shells cast (full and low), fittings and far pictures do not.

`--bench=kessel-blocks` (implies `--bench`) puts copies of the world's backdrop buildings on a 9 × 6 street grid round the
anchor (48 × 52 m plots, the four in the middle free: 50 buildings, x ±192, z ±130 m) before the drive. The world needs at
least one; the more different ones it has, the more honest the number. The result's extra key `blocks` says what stood
(`blocks[buildings=… full=… low=… far=… models=… materials=…] load=50`).

```bash
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Kessel --bench --quit-after-bench --size=1920x1080
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Kessel --bench=kessel-blocks --quit-after-bench --size=1920x1080
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Kessel --bench-matrix=no-facade-props,no-shadow,no-signs --quit-after-bench --size=1920x1080
```

**Target:** on the GPU PC, the `--bench=kessel-blocks` run's median frame time at most **3 ms** above the plain `--bench`
run of the same size and switches, its P95 at most **5 ms** above and its median below **16.7 ms** in total.

**Measurement 2026-12-22** (AppImage 891408bcb, `gpu` "Intel(R) Graphics (ARL)" — a laptop's integrated graphics, not the
GPU PC; 1920×940, `--msaa=0`, `--offline` on a test corner in night rain with 9 backdrop buildings and 7 lamps):

| run | buildings | frame median / P95 | GPU median | draw calls |
|---|---|---|---|---|
| `--bench` | 9 (8 full, 1 low) | 13.3 / 16.0 ms | 12.4 ms | 160 |
| `--bench=kessel-blocks` | 59 (11 full, 23 low, 25 far) | 13.5 / 16.5 ms | 12.8 ms | 211 |

+0.2 ms median, +0.5 ms P95: the target is met on the weaker GPU already. Not covered: a built-up world with scatter,
figures and many places around the quarter. **If a later run misses the target**, the first dials are
`WorldPropMath.BuildingFullM` (60 → 40) and the shadow of the low tier (`FacadeParts.CastBody` for the full tier only).

### Moving scenery bench (`--bench=kessel-motion`)

The drive with everything of Paket 6 on. The world's own viaducts, trains and flight paths run as they are; a world without
viaducts gets one 25 m north of the anchor with a train every 12 s, one without flight paths gets two police drones with
searchlights, a patrol, eight flying cars and a blimp. Its moving props are put up again round the anchor until 24 stand there
(none in the world = none added). Nothing is written to the world. The result's extra key `motion` says what moved
(`motion[props=… viaducts=… trains=… flights=… vehicles=… searchlights=… still=no] load=kessel-motion`); `still=yes` = the
graphics option "Moving scenery" is off and the number means nothing.

```bash
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Kessel --bench --quit-after-bench --size=1920x1080
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Kessel --bench=kessel-motion --quit-after-bench --size=1920x1080
```

**Measurement 2026-12-22** (AppImage c7fc05671, the Kessel world, `--goto=Viadukt`, `--msaa=0`, one run each; the world had no
viaduct, flight path or moving prop of its own, so the stand-ins ran — 2 trains, 12 vehicles, 2 searchlights, `props=0`):

| machine | run | fps | frame median / P95 | GPU median |
|---|---|---|---|---|
| RTX 4070 Ti SUPER, 1920×1080 | `--bench` | 59.5 | 16.73 / 21.8 ms | 7.50 ms |
| | `--bench=kessel-motion` | 59.2 | 16.67 / 23.6 ms | 7.56 ms |
| the same, display at 144 Hz | `--bench=kessel-motion` | 143.8 | 6.93 / 7.9 ms | 2.43 ms |
| Intel ARL laptop, 1920×940 | `--bench` | 56.0 | 17.12 / 29.0 ms | 17.01 ms |
| | `--bench=kessel-motion` | 55.5 | 17.25 / 25.0 ms | 16.96 ms |

On the GPU PC the frame rate follows the display's refresh rate although the bench asks for no vsync, so compare GPU times there, and
only between runs at the same refresh rate (at 60 Hz the card probably clocks down). Not covered: screens, holograms, steam and other moving props.

### Figures on the gate (Task 35)

Since E5 every figure animates during the drive (clips, walking, secondary motion), and figures that cross the 25/35 m
tier band during the drive fit their other tier then (sliced at 12 ms per job and frame, like the browser). The E3 pass
numbers are the reference — with scatter + water 60.5 fps, 15.5 / 18.3 ms; without 81.7 fps, 12.0 / 14.2 ms — the
same two `--msaa=0` commands as above; target: median ≤ 16.0 ms with scatter + water. What the figures alone cost:

```bash
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Mondscheinsee --bench-matrix=no-figures --quit-after-bench --size=3816x1030
```

Offline on the world copy (headless, dummy renderer, so CPU only; `cpuMs` was still `Performance.TimeProcess`, the longest step of each second, so these
are upper values and not a time per frame): 14 animated
figures cost **2.4–2.7 ms** of that monitor in the median (baselines 4.8–5.9 / 5.0–5.4 ms, no-figures
2.6 / 2.7 ms, with / without scatter + water). The first pass's P95 (29 / 35 ms against 6–7 ms) is the low-tier fits of
five figures the drive passes: a single `--bench` run carries them too.

### Bench matrix (Task 26b, interleaved since Task 26c)

`--bench-matrix` runs the drive of `--bench` once per variant, in ONE process, on the SAME world and anchor, with the
same warm-up and duration — each pass with exactly ONE feature switched off (or one technique swapped) at runtime
(`Bench/BenchSwitches.cs`: a node hidden, a uniform zeroed, a light flag, a renderer setting; nothing is rebuilt) and put
back after it. It implies `--bench` (window size, start, `--quit-after-bench`); `--bench-matrix=A,B,…` runs only those
variants (the baseline is always added).

**Drift.** A laptop iGPU warms up and clocks down over the minutes a matrix takes (the second run of 2026-10-26 had
its middle passes 2–3 ms slower than the baseline although each switched something off). So a **baseline pass runs
between every two variants** (B V₁ B V₂ … Vₙ B, `BenchMatrix.Schedule`) and every variant is reported against the MEAN
of the two baselines right around it (`BenchMatrix.NeighbourDeltas`) — a drift that is linear over those three passes
cancels; each baseline shows its own drift against the first. The full matrix is 14 variants + 15 baselines = 29 passes
× 23 s ≈ 11 min; a subset (`--bench-matrix=no-shadow,fog-pass`) is 2n + 1 passes:

```bash
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --goto=Mondscheinsee --bench-matrix --quit-after-bench --size=3816x1030
```

| variant | what is switched (and restored) |
|---|---|
| `baseline` | nothing (between every two variants) |
| `no-shadow` | the sun's `ShadowEnabled` off: no shadow pass, no shadow sampling |
| `shadow-full-view` | the browser's 140 m caster box off (`ShadowCasterGate.Off`): every caster in Godot's own frustum fit draws into the shadow pass (the pre-26c caster area) |
| `no-hemi-extra-lights` | ambient only: the two hemisphere pair lights hidden AND the hemisphere shader term (`av_hemi`: terrain, scatter, undergrowth) zeroed |
| `no-fog-pass` | the distance fog off (`DistanceFog.Off`): no compute pass, no screen pass, no copies |
| `no-veil` | `fv_alpha` 0 on every ground material (`VeilUniforms.Off`) — its uniform branch reads no texture |
| `no-backdrop` | the whole backdrop hidden: the mountain rings and the skylines |
| `no-water-extras` | the terrain water's ripple (`tw_ripple_on` 0), every underwater ghost (`SubmergedGhost.Off`), the waterfalls and the prop water sheets |
| `no-mirrors` | no mirror reflection pass is granted (`MirrorPanes.Suspended`; the panes keep their picture) |
| `no-prop-lights` | the prop light pool hidden: every lamp slot, halo and light pool |
| `budget-6` | Paket 3: the light budget forced to 6 — the effect selection with six slots and light pools for the rest (a world without a budget switches from the nearest six to it) |
| `no-cut-shader` | every cut surface wears its plain source material instead of the cut shader port (`CutMaterials.Plain`; holes and clips are gone meanwhile) |
| `terrain-lod-coarse` | the CDLOD selection with the pixel scale × 0.5 (`TerrainLodNode.PixelScaleFactor`) = allowed screen error 2 → 4 px |
| `shadow-atlas-2048` | `RenderingServer.DirectionalShadowAtlasSetSize(2048)` instead of 4096 |
| `fog-pass` | the fallback (not a feature off): the distance fog as the screen-texture pass instead of the compute pass (see `--fog`) |
| `no-figures` | every figure hidden AND its frame tick stopped (no walk, no clip advance, no skinning, nothing drawn; Task 35) — the figures' whole frame cost |
| `no-vegetation-shadows` | terrain look stage 1: the scatter's shadows-only proxies hidden (trees, bushes and rocks cast nothing) and every scatter/undergrowth program back on its `shadows_disabled` variant (`Scatter/VegetationShadows.cs`) — also the Graphics tab's "Vegetation shadows" off, and "Shadows" off |
| `no-ssao` | terrain look stage 1: the Environment's SSAO off (`StageAmbience.Ssao`) — also "Ambient shading" off |
| `no-sky` | terrain look stage 1: the procedural sky off, the one-colour background back (`StageAmbience.SkyOn`, `World/StageSky.cs`) — also "Fog & horizon" off |
| `no-slope-rock` | terrain look stage 3: `gd_rock_on` 0 on every ground material (`Ground/GroundDetail.cs`): no rock on steep slopes — with the next two also "Ground detail" off |
| `no-ground-normals` | terrain look stage 3: `gd_relief_on` 0: no relief normal or roughness from the albedo's luminance |
| `no-ground-macro` | terrain look stage 3: `gd_macro_on` 0: no large-scale brightness/saturation variation and no distance blend of the second texture scale |
| `no-bloom` | Paket 2: the world atmosphere's glow off (`StageAmbience.BloomOff`); nothing to switch in a world without bloom |
| `no-atmosphere` | Paket 2: today's look although the world sends an atmosphere block (`StageAmbience.AtmosphereOff`): lights, sky, fog band and colour, glow and tone map back to the defaults |
| `no-zones` | § A17d: the atmosphere zones off (`StageZones.Off`): look, lamps, rain and wet ground of the world everywhere. Nothing to switch in a world without zones |
| `no-rain` | Paket 4: no drops, streaks or rain sound; wetness and puddles stay (`WeatherLayer.NoRain`). Nothing to switch in a world without weather |
| `dry` | Paket 4: the whole weather off (`WeatherLayer.Dry`): global wetness 0, materials restored, no SSR — the frame of a world without weather |
| `no-signs` | Paket 5: every neon sign hidden and its light muted (`World/SignTubes.cs`). Nothing to switch in a world without signs |
| `no-motion` | Paket 6: every screen on its first picture, every hologram, fan and lantern at rest, lamps lit, no steam, no trains, nothing in the air (`World/MotionProps.cs`, `World/SmallMotion.cs`, `World/ViaductLayer.cs`, `World/FlightLayer.cs`) — also the HUD's "Moving scenery" off. Nothing to switch in a world without moving scenery |
| `no-facade-props` | Paket 5: every part whose material is named `fit_*` hidden, on places and backdrop buildings (`World/FacadeParts.cs`). Nothing to switch in a world without them |
| `no-far-undergrowth` | terrain look stage 5: `gd_far_ug_on` 0: no far undergrowth pattern in the ground shader (`Core/Ground/FarUndergrowth.cs`). With all four off the materials wear the program before stage 3 again |

Every pass prints its `[bench] result {json}` line with the extra keys `variant`, `switch` (what it did, with counts),
`applied` (false = there was nothing to switch, e.g. no mirror in reach, or no GPU for the compute fog so `fog-pass`
changes nothing — the pass still runs), `matrixId`, `matrixPass`, `matrixPasses`, and `shadowCasters` (below); appends it
to ONE file `user://bench-matrix-<yyyyMMdd-HHmmss>.jsonl` (path printed) and posts it to `/play/bench-result` (→ the
server's `logs/bench.jsonl`). After the last pass the summary table (per pass: fps, frame median/P95, GPU median, the
reference = the neighbouring baselines' mean, ΔGPU against it, draws, triangles), the variants sorted by ΔGPU and the
baselines' drift are printed as `[bench-matrix] …` lines and shown in a panel; one closing `matrixSummary` line with
every pass's `gpuRefMs` / `gpuDeltaMs` goes into the local file. `--check matrix` switches every variant on the props
fixture and proves each restore puts back exactly what was there.

**`shadowCasters`** (every bench result, Task 26c, `Bench/ShadowCensus.cs`): what the directional shadow pass draws at
the drive's last pose, counted on the CPU against Godot's own caster volume (light-space box of the camera frustum slice,
at the requested `--size` aspect) and the sun's caster mask: `shadow-casters[draws=… tris=… instances=… <class>=instances/draws/tris …]`
plus the gate's `registered`/`inside`/`passes`/`last_ms`. Godot's light culler can only drop more, so it is an upper bound;
the headless renderer reports no draws at all, which is why it exists.

**`--fog=compute|pass`** — the distance fog as ONE compute pass on the colour buffer (**the default since Task 26c**;
`World/FogComputeEffect.cs`, a `CompositorEffect` at post-transparent on the overview camera; kernel and its CPU twin in
`Core/Sky/FogCompute.cs`) or as the screen-texture pass (`--fog=pass`, the fallback). The numbers are the screen pass's
(opaque pixels: identical display bytes, unit-tested to 1e-12 against the pass's own blend), the road is cheaper: no copy
of the colour buffer with its full mip chain and no depth copy every frame (with MSAA also no extra pre-transparent
resolves). Needs a GPU; without one, or when the kernel does not compile (logged), the screen pass fogs by itself. The
kernel writes Godot's RESOLVED colour in place, with MSAA too (`GetColorTexture(msaa: false)`: without the argument C# binds a
compatibility overload that returns the multisampled buffer, which is why the pass switched itself off for everybody with
anti-aliasing until 2026-12-25; the log line `fog compute: colour … samples Samples1` without a `switched off` after it says that
it runs; `--check fog` under `xvfb-run` draws both fogs with and without MSAA). The
pass quad stays visible on render layer 18 for the mirrors' cameras (their reflections are fogged as before); only the
overview camera leaves that layer out while the compute pass runs. Difference: a transparent surface beyond 220 m
(glass, a fading location) is mixed in display space with the opaque depth behind it, where the screen pass attenuated
it by (1 − f) in linear space — neither is the browser's per-material fog for transparents.

## CDLOD terrain (Task 23)

Port of the browser scene's `terrainLod.ts` (`createTerrainLod`), contract § A16.6:

- `Core/Terrain/TerrainLod.cs` — the selection maths (rings from the tile stats' error bounds and the pixel scale,
  `lodLambda`, `selectLodNodes` with parent quadrants, `selectLodFitted` under 4096 pieces, pyramids, the water mip
  cap, the CPU vertex twins), vector-checked against `shared/test-vectors/terrain_lod.json`;
- `Core/Terrain/TerrainField.cs` — `setField` / `update`: the far pyramid from the overview, the near pyramid over the
  loaded tiles' window (`nearWindow`, filled through the tile-first height), the water level pyramid + outline
  distance on the near lattice, the cap grid, the range, the level errors (overview `tile_stats` + every tile's own
  `stats`), the frame, and per frame the pieces split into the dry and the wet program (`nodeHasWater`);
- `Core/Terrain/TerrainLodGlsl.cs` — the vertex stage (and the shared sampler + shading normal) as Godot shading
  language, printed from the C# constants; `Core/Terrain/TerrainShaderTwin.cs` — its statement-for-statement CPU twin;
- `World/TerrainLodNode.cs` — ONE patch mesh in two `MultiMesh`es (dry, wet) with `INSTANCE_CUSTOM` = (x, z, size,
  level), the pyramids as R32F textures, the uniforms on the ground material + its water variant (or the plain
  terrain shader). It selects in `_Process` at priority 2000 (after the camera and the bench driver), from the
  camera's position and the real viewport height (pixel scale = height / (2·tan 22.5°), logged when it changes);
  the instance buffers are rewritten only when the piece list changes. No frustum culling (the browser's decision):
  world-sized AABBs. The terrain casts no shadow.

The world log line and the bench result carry `terrain[pieces= wet= draws= triangles= … cover=]` (`cover` = the share
of the frame the pieces cover, 1 = no hole).

## Terrain streaming (Task 24)

Port of the loaders of the browser scene's `ground.ts` (`setHeightAnchor`, `refreshTiles`, `takeTiles`, `evictTiles`,
`fillMissingStats`, `refreshLayerTiles`, `reindexLayers`, `applyHeight`, `sync`/`reload`) with the want set of
`heightTiles.ts`:

- `Core/Terrain/TerrainStream.cs` — the Godot-free state machine: the anchor (the camera target; the avatar from E7),
  `wantedTiles` at 560 m, height batches of 64 by ONE loader, the LRU of 96 that never drops a wanted tile, a batch
  under another `height_sig` dropped whole, a tile whose origin is not its key dropped; the background statistics
  fill (64 per request, stepping aside while the ground is busy); mask batches of 16 with the want-set filter before
  every repack and the re-index when a batch answers under another cut; the poll's `height_sig` / `terrain_sig`
  reload chains. Plus `Coalescer` (one rebuild at a time, the rest folded into one) and `StreamProbe`. Unit-tested on
  simulated camera paths in `tests/TerrainStreamTests.cs`.
- `World/TerrainStreamer.cs` — the wiring: the anchor follows the camera target on main.ts' 1 Hz tick; a taken
  height batch rebuilds the field ON A WORKER (near pyramid, water fields on the near lattice, all images, from a
  `WorldHeight.Snapshot`) and only uploads on the main thread (`ImageTexture.Update` when the size held); a mask batch
  is packed on a worker and uploaded the same way; a new relief sets the AO, rebuilds the far pyramid and makes every
  location re-datum (the Task 17 hook, through the height revision); a new `terrain_sig` builds a new ground for the
  anchor and refetches the scatter's terrain; the scatter and the undergrowth re-sample the cells a changed tile
  touches. Every frame's wall time feeds the probe.
- `GET /play/heightfield/stats` is new to this client (`IWorldSource.GetHeightTileStatsAsync`); JSON bodies are now
  parsed off the main thread (`AnimaApi.ReadJson`).

The log says `stream: field rebuilt (… tiles, revision …) — … worker … ms, upload … ms` per build and every 10 s that
saw streaming a `stream stream[held= stats= tiles taken= evicted= … session probe[… streaming_max= …]]` line. The
bench result gets `streamMaxFrameMs` (the longest frame of the drive while the terrain streamed; null = nothing
streamed), `streamFrames` and `stream`.

## Water (Task 25)

Wasser v2 K-A has no water mesh for terrain water: the wet program lifts the terrain onto the mirror and shades the same
pixels as water (`GroundShader` water variant). Since Task 25 the look reads ONE field set on the near lattice with the
lift — the outline's signed distance through the vertex stage's own `tl_sd_at` / `tl_inside`, the look row
(`buildKindRows`) and the flow (`buildFlow`) over `tl_water_geom` (`TerrainField.KindRows` / `Flow`) — so held wet tiles
anywhere in the near window shade as water, and the old 560 m fragment window is gone. The ripple reads the wave map as
three's flipped canvas (`(u, −v)`, see `fixtures/README.md` "Water (Task 25)" W0); `tw_sky` and every prop water sheet
follow the game-hour sky (`StageAmbience`).

- **Waterfalls** (`World/WaterfallLayer.cs`): `waterfallsFrom` over every painted area's flow axis with a stroke width
  (`TerrainPayload` area `Falls`), one curtain quad (`waterfallQuad`, wave map scroll at the fall's mean speed, whiter
  downwards, edge fade, double-sided) + one foam disc per fall; rebuilt with every new ground. The log says
  `waterfalls: N [(x, z) top → bottom m, w m wide]`.
- **Underwater ghost** (`World/SubmergedGhost.cs`): a second draw of anything standing in water, `depth_test_inverted`
  (Godot 4.7.2: `COMPARE_OP_LESS` on the reverse-Z buffer = three's `GreaterDepth`), unshaded, water tint × own
  texture at 0.4, no depth write, cut at the waterline. Figures every frame (`FigureManager.WaterLevelAt` =
  `groundWaterLevel(typeAt(x, z).water_level, groundScope)`), scene placements at mount / re-lift / tier swap and world
  props at placement (`waterGhostAt`: level AND outline). The ghost reads the opaque depth and is painted only where what hides
  it lies at the waterline (+ 0.15 m) or below: a house in front of the canal hides it. The software renderer has no 2x MSAA and
  hands back an empty depth with it, so no ghost is drawn there; `--msaa=4` or `--msaa=0` shows it. `--no-water` turns every ghost off.
- **Prop water** (scene v18 `water.regions[]`, `World/PropWaterSheets.cs`, `Core/Water/PropWater.cs`): one flat
  transparent sheet per region at `y + lift` in the placement's parent (world props: world frame, the ground under the
  anchor), the still surface water look, cached per tint|opacity, moved with every re-lift. `waterRegionAt` and the
  walk gates (`Core/Water/WaterGates.cs`) are vector-checked against `prop_water.json` (figures swimming in them: E5).
  The log says `location … : N prop water sheet(s) [spec storey L, …], M underwater ghost(s)` per mount.

The build summary carries `water_extras[falls= prop_sheets= ghosts=]`; `--offline` adds `N in water [name bed … cut …]`
to the figures line.

## Exploration veil (Task 26)

Port of the browser scene's `fogVeil.ts` + main.ts `syncExplored` (contract § A12): haze over the 64 m cells the avatar
has never walked, on the open world's ground only (the CDLOD terrain, dry, wet and plain) — props, scatter, places and
figures stay as they are (the server already withholds figures on unexplored ground).

- `Core/Sky/FogVeil.cs` (vector-checked, `fog_veil.json`) — cells, grid with one zero ring, texel centres on cell
  centres, the height ramp; `Core/Sky/FogVeilState.cs` — the cells texture of `setFogVeilCells`, the A/B crossfade
  (0.6 s), the strength `0.72 · smoothstep((h − 20)/25)` of the camera height above its target, `fogged`, and
  `ExploredSync` (`/play/explored` refetched only when `explored_sig` moves, the server's signature kept, a failure
  keeps the veil);
- `World/VeilUniforms.cs` — the shared uniforms (`fv_*`) on every bound ground material; a texture is made only when
  the memory changed, per frame only the alpha (and for 0.6 s the mix) is written;
- `Ground/GroundShader.cs` — two linear, clamped R8 samples mixed by `fv_mix`; the haze takes `alpha · (1 − explored)`
  of the finished colour (ALBEDO · (1 − a) + EMISSION colour · a; under the water's sky and foam on wet ground). Its
  colour is the clock's sky.

The admin's "show all" view (`fogged: false`) has no veil; a session without an avatar (`explored_sig` empty) is a
memory of nothing — the whole ground hazed in the overview, clear from about 20 m camera height down. The log says
`veil: N explored cells (sig S), grid (cx0, cz0, cols, rows)`; `--offline` prints `offline veil[…]` (a dump needs
`explored.json`, written by `tools/dump_payloads.py` since Task 26).

## Ground surfaces (Task S3b)

The terrain wears ONE Godot spatial shader (`Ground/GroundShader.cs`)
that is the browser's open-world ground material (the browser scene's `ground.ts`
`rebuildBase`), fed from the same requests (`Ground/GroundSurfaces.cs`):

- `GET /play/terrain` — the type catalog: colour (`kindColor`, else `#888888`)
  and library surface per kind (`surfaceOf`);
- `GET /assets/surface-textures` — the library, one request for the ground and the recipe primitives together
  (`World/SurfaceFiles.cs`; an image both wear is downloaded and decoded once, and nothing stays held after the start) (`url`, `size_m || 3`; a failure
  is an empty library; `blend` entries have no image and load nothing, the ground
  has not read blends since E4);
- `GET /play/terrain-layers` — the index (format, layer table, coarse id mask,
  tile keys), then `?keys=…` for `wantedTiles(tile_keys, tile_m, anchor, 560 m)`,
  nearest first, 16 per request (§ A16.7);
- the image of every surface a layer names, once per library id, drawn onto a
  512² slice of ONE texture array (mipmaps, anisotropic); a layer without a
  loaded image gets a slice of its flat catalog colour — with the browser's
  three.js quirk: the hex goes through `THREE.Color` (→ linear) and is written
  into an sRGB-tagged texture, so it comes out darker than the catalog says.

Per fragment, like the browser: the layer cut of `layerCut.ts` (`lcCompose`:
pair from the id mask — near window, else coarse overview, else bare ground —,
distance rebuilt from the four sd texels of the own id texel, edge-noise push,
`smoothstep` of layer A's `edge_blend_m` or the pixel-wide hard cut, two
`textureGrad` samples per layer = narrow + broad anti-tile), then the natural
ground's colour patches and height AO (`naturalGround.ts`, overview field in an
R16F texture), then the shading normal from the height field (`tlodNormalAt`:
4 × 4 `texelFetch` of the near pyramid's level 0 at `tile_step_m`, else the overview's),
lit as three's `MeshStandardMaterial` (roughness 0.85, metalness 0.02, Lambert).
`Core/Ground/LayerCut.cs` and `Core/Ground/TerrainNormal.cs` are the CPU twins `--check`
compares with the frozen output of the TS functions (`fixtures/ground_reference.json`).

Not ported (favours Godot, a little fragment work): the fog-of-war veil
(`applyFogVeil`) and the basement hole discard (`patchHole`). The water branch
is the separate water variant (Task S3c, "Scene content"). The masks are loaded ONCE around the anchor (the browser re-fetches
as its anchor moves). If anything of the index/masks/texture array fails, the
plain material stays and the log says why (`ground surfaces failed, …`); a single
image that fails only turns its slice into the colour slice, like the browser.

## Scene content (Task S3c)

What the browser's overview shows of every location, decided like the browser 3D scene
(`Core/World/LocationView.cs`, `World/RecipeMeshes.cs`, `World/SceneModels.cs`) —
nothing here is a native choice:

- **Reach** (`streamRings.ringFor` over `placeDistance` to the stream points: the
  avatar's position and the camera focus = the bench anchor): `near` ≤ 150 m or
  pinned (the avatar's location), `far` ≤ 560 m, beyond that the browser does not
  mount the location at all (`gone`, counted, not built).
- **The open location**: the avatar's location is open from the first mount on
  (`arrivalLocId`, fade 1), at storey 0 (buildTile). Its interior group shows:
  storey plates only on the shown storey, room groups only on it
  (outdoor/always-visible rooms always), outline walls only on it and only where
  the camera is not on their outer side (`applyWallCulling`, per frame in the
  recipe shader), door leaves / window panes that a model fills stay hidden,
  extras (stairs, lift) always; its indoor model specs of every storey are placed
  in their room groups. A shell building model fades out (not drawn);
  a plan-hull or ground model stays and loses what lies inside its `cutouts` —
  per fragment, like the browser (see "Model fidelity" below).
- **Closed locations**: the building model(s), the outdoor model specs (no room
  or an outdoor / always-visible room) and the outdoor rooms' primitives; a place
  without a building model shows its far-view shell (`shellPlan`: copies of the
  level plates at or above ground and of every non-glass wall, leaves included).
  The interior group stays invisible until the location opens (its primitives are
  mounted and counted `interior`; its indoor specs are mounted in the near ring and
  counted `interior` in the far ring, where they are not).
- **Tiers** (static, from the anchor and the bench path's start camera
  anchor + (0, 24, 40)): building — far → `low`, near → `full` under 45 m camera
  distance minus the footprint's half diagonal; outdoor/indoor specs — far → `low`,
  near → `full` (`low` for a closed area-detail scene); world props —
  `instanceTier` at 3 × the scatter distances (105 / 135 / 360 m) from the camera,
  hidden beyond 360 m. The variant is `pickModelVariant` (model variant first,
  then the tier, a missing tier → the best existing one).
- **Placement**: every spec through `place()` (§ B2, `World/ModelPlacement.cs`,
  incl. `measure: "fit"` door/window models), one import per GLB URL
  (`World/ModelCache.cs`, placements are `Duplicate()`s sharing meshes and
  materials), the § A16.9 terrain lift for level-0 specs, a grey placeholder box
  for a spec without a loadable mesh but with `placeholder_dims`.
- **Primitive materials** (`World/RecipeMaterials.cs`): the kind's surface texture
  tiled in world metres (plates: outline metres / `size_m`, walls and extras: each
  face's own metres) or the payload style colour; glass / door-leaf / stair / lift
  colours and opacities from `style`; matte 0.85 / 0.02 unless the kind's
  `material` says otherwise. One mesh per material per location (the browser draws
  one per primitive — fewer draw calls, favours Godot).
- **Water** (`Core/Water/WaterShade.cs`, the water branch of `Ground/GroundShader.cs`):
  Wasser v2 K-A has no water mesh. A CDLOD piece over a wet height tile (`water` block of
  `/play/heightfield/tiles`) runs the wet program, whose vertex stage lifts each tap of the morph pair onto
  `liftedHeight(h, level, sd)` (`tlodLift`, the water level pyramid on the near lattice) and hands the depth to the
  fragment (`v_wet`, the browser's `vTlodWet`); the
  water variant samples the signed distance, the kind row and the flow per pixel
  (one window over the loaded wet tiles) and runs `tlodWaterSurface` /
  `tlodWaterNormal` / `tlodWaterOut` (absorption, surface share, foam, the
  three-sheet ripple of the procedural wave map, the fresnel sky share). The look
  table is `refreshWaterLook`'s (one row per water layer kind, the kind surface's
  `material`, the last painted area's bed depth). The final sky/foam mixes go in
  as ALBEDO scale + EMISSION (Godot has no post-light hook; the specular share is
  not scaled — a hair brighter highlight on deep water).
- **Shader safety** (`World/ShaderSafety.cs`): every spatial shader (ground, the
  water variant, the recipe variants, every scatter/undergrowth variant) goes
  through Godot's shader-language front end once and logs
  `shader <name>: compiled (N uniforms)`; a failure logs `FAILED … plain material
  fallback` and that material falls back (ground → the plain vertex colour, water
  → the dry tile, recipe → a StandardMaterial3D, scatter → the same shader
  without the wind).

Not ported yet (view-only, counted nowhere): door swinging (needs an avatar, E7), streaming in/out of rings while the
camera moves (E6; the tier swap does run, see "Model fidelity"). The underwater ghosts, waterfalls and prop water
landed in Task 25 ("Water", below). Slots, clip, depth cut and prop lights landed in Tasks 17/18 (sections below).

Summary line of a build (online log, `--offline`, `--check`): `primitives=N
skipped=M (degenerate=… interior=… storey=… panes=…) shell_copies=…
culled_walls=… interior_mounted=… models[building=… room=… prop=… door=… window=… world=…
placeholders=… missing=… interior=… storey=… faded=… culled=… full=… low=…]
… water[…] … verify[locations=… checked=… rows=…]`. `primitives`/`skipped` describe what the browser SHOWS at
each location's fade target; `interior_mounted` what stands in the interior groups.

### Mounted once, opened by a crossfade (Task 15)

Every location is mounted ONCE (`World/WorldBuilder.cs` `BuildFromScene`, the browser's `mountShell` +
`mountDetail`): building models, outdoor specs and outdoor primitives off the location group; the interior
(primitives of the mounted storey and, in the near ring, the indoor specs) in a child `Interior` held at fade 0;
for a place without a building model the far-shell copies. "Look inside" / "Close view" only flip the fade target
(`WorldBuilder.SetOpen`); `WorldBuilder.TickView` runs per frame (every run with a world) and drives
`World/LocationFade.cs` with the Core numbers (`SceneView.FadeStep` 4/s — 95 % in ~0.75 s — `FadeOpacities`, the
neighbour occlusion `NeighbourOccludes` + `OcclusionStep` 8/s). Opacities go into
`GeometryInstance3D.Transparency` (one per mesh instance, multiplied by Godot into the material's own alpha; the
recipe shader writes `ALPHA *= opacity`), set to 0 wherever Godot would draw opaque anyway (fade alpha ≥ 0.999), so a
mesh is in the transparent pass only while a fade runs. The cutouts of a building model switch on at fade
0.03 (a uniform, see "Model fidelity"). Only shown meshes are pickable.

### Model fidelity (Task 17)

- **Cuts per fragment** (`World/CutMaterials.cs`, `Core/Scene/CutShader.cs`): the room clip (`clip_outline`, keep
  inside, ≤ 64 points), the area cutouts (`cutouts`, discard inside any of ≤ 16 polygons or within the GLB's
  `interior_cutout_padding_m` × world scale of an edge, switched by `cut_on`) and the depth cut (`cut_plane`, keep
  n·p + c ≥ 0) are one test appended to each cut mesh's shader and evaluated on the fragment's world position, the
  last statement of `fragment()`; double-sided like the browser. A StandardMaterial3D cannot be patched (no
  onBeforeCompile, its generated code is not readable at runtime), so its shader is regenerated by
  `Core/Scene/StandardShaderCode.cs` — a port of Godot 4.7.2's `BaseMaterial3D::_update_shader` for everything a
  glTF import sets, with the engine's uniform names fed the material's own values; a material with a feature the
  port lacks keeps its own look uncut (logged once). A ShaderMaterial source (the placeholder box) keeps its code.
  The clones belong to the placement (per-instance surface overrides); the template is never touched.
- **Metalness** (`ModelCache.NeutralizeMaterials`): every imported GLB once — untextured metal above 0.5 → 0.
- **Display rules**: `ground` / `plan_hull` stay, `shell` / `shell_area` / roof-only fade as roof parts, a ground
  model hides below ground, a shell area's cutouts stay shut, a roof-only lid keeps the far shell.
- **Tier swap at runtime** (`WorldBuilder.TickModels`, once a second from `TickView`): building tier with the 45/60 m
  hysteresis on the camera distance minus the footprint's half diagonal, interior tier (closed area scene → low);
  the old mesh stands until the new one has loaded, then the record's node is replaced in place with its cuts.
- **Height revisions** (`WorldHeight.Revision`): a new batch of height tiles re-datums every location under its pin
  and re-lifts its storey-0 placements (`tileDatumStep`, `storeyGroundRelift`).
- **Scene sweep** (`WorldBuilder.SweepAsync`, every 60 s online): a location whose scene `signature` moved is
  mounted again (open target and storey carried over).
- Checked by `--check fidelity` (fixtures/fidelity, README there) and `tests/CutShaderTests.cs`.

### Slots, mirrors, lights, ambience and doors (Task 18)

- **Texture slots** (`World/SlotMaterials.cs`, decision `Core/Scene/SlotFill.cs`): a material whose name (without one
  `slot_` prefix) matches a key of `models[].slots` takes a picture (loaded per placement, white tint, sRGB) or the
  glass preset (alpha 0.3, roughness 0.06, metallic 0, two-sided) — as a per-placement surface override, BEFORE the
  cuts, so the cut clones carry it; a picture that arrives after the cut is written into the cut clone's parameters.
- **Mirror panes** (`World/MirrorPanes.cs`, `Core/Scene/MirrorMath.cs`): the plane is measured from the pane surface's
  faces (`planeOfFaces`, coherence ≥ 0.9). Godot 4.7's Camera3D has no custom/oblique projection, so each pane has a
  512 px SubViewport whose camera stands at the viewer's mirror image and looks straight through the pane with an
  off-axis frustum whose near plane IS the pane (everything behind the mirror is clipped, as Reflector.js' oblique
  plane does); the pane samples it projectively and overlays the 0x777777 tint. At most 2 passes per frame across all
  panes in turns (`MirrorBudget`), no refresh beyond 12 m once a pane has a reflection, nothing for a hidden pane.
- **Prop lights** (`World/PropLightPool.cs`, `Core/Scene/PropLights.cs`): six OmniLight3D slots (no shadows,
  attenuation 2 = three's decay 2 with the range window), re-picked at 5 Hz from every source (`pickLights`: night
  gate, shown room, range + 30 m, nearest, sticky slots), 0.4 s fades, candle/fire flicker, additive billboard halos
  of 2·glow_m — ONE lamp per prop at the mean of its light points, one halo per point (scene v23), each flame on its
  own flicker phase; energy = intensity / π (the stage's mapping, Task 21). An omni lamp with a `glow_m` has a **near-field
  twin** (`PropLights.NearRangeM`): a negative omni at the same place with 93 % of its energy and the reach √(I/3) m (≤ 1.5 m,
  ≤ half the range). 1/d² burnt a disc of 0.4 m radius into a bright wall 12 cm behind a table lamp; now it is 0.09 m, and from
  the reach on nothing changes. Lights with `glow_m` 0 (neon signs, screens) and spots have no twin. The night factor comes from the world map's
  `game_time.hour_fraction` (every 60 s), like the browser's.
- **Room ambience** (`World/StageAmbience.cs`, `Core/Scene/Ambience.cs`): the room under the camera target in the open
  location (smallest room rectangle, else the storey corridor) eases daylight/tint with τ 0.5 onto sun, fill, ambient
  and the water's sky — multiplied onto the game-hour base since Task 21.
- **Door props** (`World/DoorProps.cs`): the `leaf` node hangs in a pivot from `leafPivot`; shut in the overview, the
  swing (`Core/Scene/DoorSwing.cs`) waits for an avatar (E7).
- Checked by `--check props` (fixtures/props, README there), the vector tests (light_pool, ambience, mirror_plane,
  slot_materials, door_swing) and `tests/PropsCoreTests.cs`.

### World atmosphere and skyline (Paket 2)

The worldmap poll's `atmosphere` block (contract § A17b, `Core/Sky/Atmosphere.cs`) and a backdrop with
`style: "skyline"` (§ A17c). **Without them nothing below runs**: no variant shader is compiled and the stage, the sky,
the fog pass and the Environment keep their code and values byte for byte.

- **Light:** `StageLight.Compose(hour, ambience, atmosphere)` computes everything for the VISIBLE hour
  (`AtmosphereSpec.VisualHourAt`: follow / fixed / range), caps the daylight at `daylight_max`, takes the world's day
  and night horizon and lerps the hemisphere (colours and intensity) from the block's night to its day by the capped
  daylight. The night factor (lamps, music, backdrop tint) follows the same capped daylight.
- **Sky:** `StageSky.AtmosphereCode` replaces `StageSky.Code` while a block or a skyline is in force (with two or more
  skylines `StageSky.SectionsCode`, see "Several backdrop sections"): own zenith colours,
  stars/moon switches, the horizon glow (rising from 0 at the horizon), and the skyline — two cylinders (380/440 m)
  around the camera target, towers per cell hashed from the seed, lit windows and palette sign panels at night,
  their own haze; the fog pass never reaches the background, so a short fog does not hide them.
- **Fog:** `FogPost.VariantCode` / `FogCompute.VariantCode` take band, density and the look-point offset (the distance
  camera → target is taken off the view depth); ground fog only in the screen pass, so it forces that pass. Inside a
  room of the open location that is not its ground the band and colour are today's again.
- **Bloom / tone map:** Godot's glow (intensity, HDR threshold, softness → level weights, Screen blend) and its
  Filmic / ACES / AgX tone mapper with the block's exposure. A pixel counts for the glow with at most max(2, threshold + 1)
  (`StageAmbience.BloomCap`): neon (emission 1.8) in full, a surface burnt out by a lamp no more than that.
- Checks: `tests/AtmosphereTests.cs` (visible hour, cap, fixed hour = same frame at 12 and 23 h, a default-valued
  block = today's frame, fog band, arcs, payload parsing) and `--check fog` F5 (the variants compile on the dummy
  renderer, swap in and back out).

### Several backdrop sections

A world whose horizon differs by direction sends `backdrops`, a list, instead of the one `backdrop` (contract § A17). The
arcs arrive finished: where two sections touch, both run 6° over the border.

- **Payload:** `BackdropSpec.ListOf` reads either key (at most 8). `WorldBackdrop.Sync` compares the key of the whole
  (`BackdropSpec.KeyOf`): the same payload builds nothing, any change rebuilds the rings with that poll.
- **Mountains:** two rings per mountain section with its own seed, height and arcs; all share the two ring materials, so one
  tint. They are meshes and stand in front of every skyline.
- **Skylines:** `StageAmbience.SetSkylines`. **One skyline is drawn by `StageSky.AtmosphereCode`, unchanged byte for byte**;
  two or more by `StageSky.SectionsCode`, the same text with every value as an array over the sections, compiled when a world
  first sends them. `sl_find` (`Skyline.SectionAt`) picks the section per ring and for the traffic: the larger arc factor
  wins. For a tower the middle of its cell decides, so no tower is cut in two at the seam. At the seam of two skylines the far
  traffic changes its lanes too: a car's light ends there, at half brightness.
- **Cost:** one pass over at most 8 arcs (as many as before, with two factors instead of one), then one tower, never a loop
  over the skylines. Rays above the tallest tower or outside every traffic lane skip even that.
- Checks: `--check backdrop` (B4–B6; B6 needs a display), `tests/FogBackdropTests.cs`.

### Atmosphere zones

The worldmap poll's `atmosphere_zones` (contract § A17d, `Core/Sky/AtmosphereZones.cs`). **Without the key nothing below
runs**: the stage has no mix, the ground no map, and every path above keeps its code.

- **Shares:** `AtmosphereZones.SharesAt` weighs the zones and the world at a point (sum 1; the vectors
  `shared/test-vectors/atmosphere_zones.json` are the server's too). `ZoneBlend` shows them: walking follows the place, a
  jump of more than 30 m in one frame, a house entered or left and an edited zone blend over 2 s.
- **The point** is the camera's look point, inside a room of the open location that location's centre
  (`WorldBuilder.ZonePointAt`).
- **The look:** `AtmosphereMixer` makes ONE atmosphere of the shares, `World/StageZones.cs` steps it once a frame before the
  lamps, the night, the fog and the backdrop read it, `StageAmbience.SetMix` draws it. A source with share 1 is used as it
  is. Numbers and linear colours mix by share.
- **Light:** every source's light is finished at its OWN visible hour (`StageLight.BaseOf`) and mixed as a result
  (`AtmosphereMix.Base`); only the sun's direction follows a mixed hour. Evaluating the sky at the mixed hour would run
  through the whole dusk within a few metres. In that hour a source weighs share × the strength of its own sun, so between
  noon and 23:00 the shadows stay where the noon sun puts them and fade (13:06 half way), and the direction turns where the
  light is dim (17:30 at nine tenths of the night, with a fifth of the noon's strength).
- **Tone map:** Godot cannot blend two mappers. The one with the larger share draws, exposed so that mid grey is the mix of
  all sources; the switch at one half keeps mid grey and is a visible step in dark areas and strong colours.
- **Lamps:** the largest budget of all sources in reach; the light pools grow with the share of the sources that set one.
- **Rain and wet ground by place:** one 10 s ramp per source (`Core/Sky/ZoneWeather.cs`), never started by walking. The
  ground, the viaducts, the trains and the flying vehicles read a map of wetness and rain (`Core/Sky/WetMap.cs`, 1 m texels,
  at most 512 a side) over the zones whose weather is not the world's: wet streets are seen from the dry side. Buildings and props take the wetness at
  their centre in eighths (`World/WetMeshes.cs`, one material copy per level), a lamp's streak the one at its mirror
  point. Drops, sound, wind and SSR follow the point of the look.
- **Shaders** of the sky and fog variants are compiled with the first payload that has zones, not at the border.
- Checks: `tests/AtmosphereZone*.cs`, `AtmosphereMixerTests.cs`, `ZoneBlendTests.cs`, `ZoneWeatherTests.cs`,
  `ToneCurveTests.cs`, `--check zones`, `--check weather` W9–W13, the switch `no-zones` (shots and bench matrix).

### Game-hour light, sky and shadows (Task 21)

`World/StageAmbience.cs` builds the browser engine's stage once and `Core/Sky/StageLight.cs` (Godot-free, unit-tested)
computes every value of it:

- **The clock** (`engine.setGameHour`, `gameHourLights` on `sky_light.json`): read from the worldmap poll's
  `game_time.hour_fraction` at boot and every 60 s; it moves the sun (`(60 cos a, 80 max(0.08, sin a), 25)` from the
  texel-snapped camera target, `snapShadowCentre`), sets the sun colour, the three intensities, the sky background and the
  water's `tw_sky`, and the night factor for the lamps. Before the first reading the browser constructor's stage stands.
  The room ambience multiplies this base (`applyAmbience`); the sky background stays.
- **Units: Godot energy = three intensity / π** for sun, fill, hemisphere and prop lamps (three divides every light by π
  in its BRDF, Godot multiplies directional/omni energy by π and divides by π in Lambert, and its ambient has no π). The
  old stage factor 1/2.032 was 1.55× too bright. Light/ambient/background colours are three's LINEAR colours encoded
  with the exact inverse of Godot's `srgb_to_linear` (`GodotSrgb.Encode`).
- **Hemisphere**: an ambient colour (S + G)/2 plus two shadowless, specular-free directional lights of colour (S − G)/2,
  one straight down and one straight up with `light_negative` — exactly three's `mix(G, S, ½ + ½·n.y)` on a Lambert
  surface. On the TERRAIN the pair is a shader term instead (Task 26b, `World/HemiUniforms.cs`): the terrain instances
  sit on render layer 20, which the two pair lights skip (`light_cull_mask`), and every ground shader adds
  `ALBEDO · (1 − METALLIC) · av_hemi · n.y` to its emission — the exact sum Godot forms for the pair — so the screen's
  largest surface no longer runs two extra `light_compute` per pixel. Since Task 26c the scatter and the undergrowth do
  the same (`Scatter/ScatterShaders.cs`, their nodes on layer 20, n = the shading normal after Godot's back-face flip).
  Models, recipe pieces and figures (StandardMaterial3D) keep the lights. No sky reflection (`ReflectedLightSource.Disabled`), sun/fill `light_specular` 1 (Godot's 0.5 halves the
  directional GGX; omni lights already double theirs), linear tone map (three's NoToneMapping).
- **Vertex colours**: a primitive with `COLOR_0` multiplies it into its albedo, alpha included, like three's
  `vertexColors` (`GlbLoader.VertexColours` — Godot 4.7.2 sets the flag only from a mesh's second primitive on); this is
  what colours the card hair of § A3a (a near-white atlas × `COLOR_0`) and the teeth.
- **Materials**: Lambert diffuse like three's MeshStandardMaterial on every imported GLB (`GlbLoader.BrowserLook`), the
  scatter, the recipe fallback and the placeholders; GLB meshes and the scatter receive no shadow (three's
  `receiveShadow = false` there — only ground, plates and placeholders receive); the terrain casts none.
- **Shadow**: one orthogonal directional shadow (Godot fits it to the camera frustum up to
  `ceil((camera distance + 70)/10)·10` m and snaps it to texels itself) on the 4096 atlas — 3.8–10.6 cm per texel over
  the zoom range, 7.2 cm at the boot zoom against the browser's 6.8 cm.
- **Shadow casters like the browser** (Task 26c). *Where*: three draws into its shadow map only what its orthographic
  shadow camera sees — ±70 m around the snapped centre in the light plane, 0.5–300 m from the sun. Godot culls casters
  against the light-space box of the whole camera slice instead (at aspect 3.7 several times that). `World/ShadowCasterGate.cs`
  registers every GeometryInstance3D through the tree's `node_added`/`node_removed`, puts render layer 19 on the
  casters whose bounds meet the browser's prism + 8 m (`Core/Sky/ShadowBoxGate.cs`; a pass when the centre moved 4 m,
  the light turned, casters came or went, and every 0.5 s for walkers) and the sun's `shadow_caster_mask` is that layer:
  inside the box the shadow is the browser's, outside there is none — as in the browser. *What*: three's per-class
  `castShadow` — building models and the far-shell copies cast; inside an interior only the plates of a storey above
  ground with a thickness (`plate.level > 0 && plate.thickness > 0`); walls, extras, recipe placements, world props,
  stand-ins, sprites, scatter, undergrowth, terrain never; outside an interior everything follows the shell flag of the
  crossfade (on below fade 0.4), and a location without an interior keeps its construction flags (`applyTileFade`
  returns early). Bench variant `shadow-full-view` switches the box off.
- **Clustered lights** (Task 26c, `project.godot`): `rendering/limits/cluster_builder/max_clustered_elements` = 64
  (default 512). Godot clears, rasterises into and packs its cluster render buffer every frame in which ANY omni light is
  visible; at 3816×1030 that buffer is 41.8 MB at 512 and 5.2 MB at 64. The world has at most 32 lamp slots, each with a
  near-field twin (64 omnis), or a spot instead, and 32 light-pool decals; no probes. The lamps themselves follow the browser exactly (`pickLights`: a `when: night` lamp only
  above night 0.3, an `always` lamp — most of them, by day too — only in a shown room and within range + 30 m); an
  empty or dark slot is hidden (Task 26b).
- **MSAA** 2× by default (`--msaa=0|2|4|8`).
- **Prop lamps** (Task 26b): a pool slot without a source or at energy 0 is hidden — Godot clusters every visible omni
  light by its range (4096 m for a range-0 lamp) whatever its energy.
- Checked by `--check light` and `tests/StageLightTests.cs`.

### Storeys at runtime (Task 16)

Every storey is mounted (one room group per declared room — outdoor ones off the location group, the rest in
`Interior`; recipe meshes per unit: slab / room plate / outline wall per storey). `LocationSlot.LevelFilter` is
view state (0 at the mount); `World/LocationStoreys.cs` applies it per frame from `TickView` with the Core's rules
(`SceneView.RoomVisible` / `StoreyPieceOpacity`, `StoreyView`): room groups by storey, slabs and outline walls of the
shown storey only (fade > 0.03), room plates on their solid twin (`MaterialOverride`) on the displayed storey,
a ground model hidden and the basement hole (`GroundShader` `hole_rect`/`hole_on`, the rectangle grown towards the
camera) while a storey below ground is shown. Overlays: door marks per declared storey (near-ring buildings, gold /
locked red from the HUD's lock fields), boundary marks (world frame, shown while the avatar is refused the place),
room labels (label overlay, fade > 0.5, not on area locations) and the in-world level switch
(`Ui/LevelSwitchOverlay.cs`, scene-owned like the browser's — no bridge message): a button row on the first lift
box (else (2.2, 0)) ⅔ of a storey above the shown floor; a press on it is taken by Godot's GUI pass before the
camera's `_UnhandledInput`, so it never picks, orbits or drags.

### Places data and problems (Task 19)

`Core/Scene/ScenePlaces.cs` composes what the browser's `mountShell` files on the tile for the figures and the embodied
mode — `LocationSlot.Places` (`PlaceInventory`), every point through the vector-checked `tileToWorld` /
`storeyGround*` / `markerLiftPoint`:

| Field | Shape | Browser twin |
|---|---|---|
| `Markers[room id or name][marker id]` | `PlaceEntry`: `Slots` (world `Vec3[]`, figure-root height = surface − `Drop` + `Lift`, re-lifted IN PLACE), `RoomId`, `Group`, `Rotation`/`Tilt`/`Roll` (deg, tile frame), `Drop`, `OffsetY`, `Fixed` (prop marker), `Diorama`, `Level`, `Lift`, `LiftAt` (world xz), `Anchor` (tile xz, prop markers) | `tile.roomMarkers` (`PlaceEntry`, placeSlot.ts) |
| `ElevatorStops[level]` | world `Vec3`: the pad's top face | `tile.elevatorStops` |
| `Stairs[]` | `StairLink`: `Id`, `Foot`/`Head` (`Level`, world `Pos`), `At` (run foot, world xz), `Dir` (unit, world xz), `RunM`, `WidthM`, `Steps`, `Footprint` (world xz) | `tile.stairs` (`StairWorldLink`) |
| `VerticalTargets[]` | `(Kind "elevator"/"stairs", Flight)` — flight −1 = the lift | `tile.verticalTargets` (without the mesh groups: native draws extras merged) |
| `Corridors[]` | `CorridorStand`: `RoomId`, `Level`, `Anchor`/`Outline` (tile frame), `PlateTop`, `Stand` (world; storey 0 on the tile ground ladder since Task 29) | `tile.corridors` + `roomCenters` |

`PlaceInventory.SlotFor` (`slotFor`) and `GlyphRows` (`buildGlyphs` over `/play/places` offers) read it; the rings
are not drawn (the browser draws them only embodied — E7). The re-datum (`WorldBuilder.Redatum`) carries it like
`reliftScene`: world-composed points and PROP markers ride the datum step and re-lift; ROOM markers are re-derived
from their room's floor afterwards (Task 29, `deriveRoomSpots` → `roomBaseFloorY − drop + offsetY`), and the storey-0
corridor stands stand on the tile's ground ladder.

The scene's `problems[]` (`LocationSlot.Problems`) of the AVATAR's location are toasted through the HUD's `toast` action
on every world-map poll, once per (location, kind, room), never one with `scope: "editor"` (`SceneProblems.Announce`,
main.ts `announceSceneProblems`), and logged as `[scene] <loc>: <kind> — <message>`. With `--verify` / `--check` every
mount logs a `places[markers=… prop=… slots=… stops=… flights=… targets=… corridors=… stands=… problems=… toastable=…]`
line. Checked by `tests/ScenePlacesTests.cs` and the S3c section of `--check` (fixtures/README "Places").

### Figures in their rooms (Task 29)

The browser's `computeNpcPlacements` once a second over the cached map (`FigureManager.TickPlacement`, and on every
poll), with each mounted location's view state NOW — interior fade (> 0.5 = revealed), shown storey, near ring:

- **Core rules, vector-checked**: `Core/Figures/NpcPlacement.cs` (`huddleOffset`, `placeAtLocation` — the room ladder,
  `npc_placement.json`), `Core/Figures/FigureGround.cs` (`placementOf`, `figureTransition`, `pollIsStale`,
  `gateStandY`, `standY`, `tileWalkLadder`, `roomFloorLadder`, `roomStandLadder` — `figure_ground.json`,
  `room_spots.json`, `place_poll.json`), `Core/Figures/RoomSpots.cs` (`polygonCentroid`, `roomSpotGrid`,
  `furnitureUse`, `roomSpotsOf` — `room_spots.json`). The sort is JavaScript's `localeCompare` (`LocaleCompare`: .NET
  InvariantCulture on ICU, proven against V8's order in `tests/FigurePlacementVectorTests.cs`). The floor rungs
  `recipeFloorAt` / `declaredFloorAt` / `plateCeiling` have no shared vector yet: `tests/FigureGroundRungTests.cs`
  holds the hand cases of `smoke_walk_math.mjs`.
- **The tile's ground and stands** (`Core/Figures/FigureStands.cs`, filled by `World/WorldBuilder.Stands.cs` after the
  mount, every re-lift and an interior tier swap): the ground ladder (`tileGroundY` = baked storey-0 lattices >
  declared room floors > declared storey plates under the ceiling > the datum, against the world ground — the higher
  wins; this fixes drift D6, figures used to stand on the world height alone), room floors (hull + declaration:
  plate top, overlay y, diorama `walk_y_world + lift`), centres, sit/lie surfaces measured on the placed props'
  world boxes, ROOM marker heights, corridor stands.
- **Per figure**: seat by `place.id` (marker facing turned into the world, `tilt`/`roll` as the lean, Euler YXZ), the
  sit/lie pool of its activity's family, the corridor stand, the server's `pos` at the room's standing height, the
  centre; else the huddle on the tile ground. A standing figure faces its movement target's place. Hidden on another
  storey (the switch of Task 16) and in a closed interior (the fade of Task 15). A view change SNAPS (no walk); a
  real room change WALKS its door route (Task 30, below).
- **No model** (ruling P3-R10): the fallback pool from `/static/fallback-models/manifest.json` (Soldier,
  Xbot, Robot; assignments first, else `seededRandom('model:' + name)` over the rigs the clip library fits — their
  own takes win their kinds), scaled to the manifest height; while the pool loads or when it fails, the portrait
  sprite (`Figures/Portrait.cs`: seeded ring colour, the cut-out `avatar_url?transparent=1`, initials until it
  arrives, sized `clamp(camDist·0.055, 1.7, 3.4)`, bobbing while it moves; its tag hangs below it).
- `--check placement` (`Check/PlacementCheck.cs`, `fixtures/placement/`, README there) and `--offline` print a
  `offline placement <loc> open[…] closed[…]` census per location.

Task 98: the standing `pos` rung accepts a server point only inside its authoritative room's footprint, with
0.3 m tolerance at walls and door thresholds. A stale point uses the existing room centre; one `[figures] … outside
room … — placed in the room` line is logged per figure/room/point per scene session. The own avatar's direct arrival
uses the same rule after its room/storey is revealed. The shared rotated two-room cases in
`fixtures/placement/stale_positions.json` run in Core/xUnit and `--check placement` (the browser's own runner went with
the browser scene in plan E3).

### NPC walking (Task 30)

The browser's `NpcManager` walk (the browser scene's `npcs.ts` `update`/`tick`, pure rules `game/npcWalk.ts`), ported
to `Core/Figures/NpcWalk.cs` (vectors `npc_walk.json`, `npc_ground.json`), `Core/Scene/Doors.cs`, `Core/Scene/Stairs.cs`
(the stair module by hand, `tests/StairsTests.cs`); the frame is `FigureManager.Tick`:
- **Once a second** (the placement pass) a NEW goal is adopted; a snap (first sight, a view change) puts the figure on
  it. A real room change is an ORDER since plan E3 Task 9 (the old door/stair routing `NpcRoute` is gone): the
  server's `walk` order when the row carries one, else a client-local `walk` (`local:<n>`,
  `FigureManager.StartRoomWalk`) over the location's navmesh from where the figure is drawn to the row's new point —
  links (stairs, lift) ridden on the way, at the goal a 0.3 s blend back into the rows. Out in the open a `walk`
  follows the server's `hint_route` (`HintRoutePath`) at the order's pace, with the route tick's ground rules per frame
  (`WalkGround.OrderFrame`: wade/swim/crawl clip, sink, floated root height, underwater ghost); the slope rule is the
  server route's (its nav grid refuses too-steep cells), and the terrain pace stays out because the flip is `L / speed`.
- **Every frame**: stations retire at 1.5 m (0.4 m during a ride); the step is 1.5 m/s (`NpcWalk.WalkSpeed`), 3.5 m/s (`NpcWalk.RunSpeed`) beyond 6 m (+10 m while a
  station is left) on a ground that lets one run; a traveller plays its travel order instead (see "Journeys and party
  followers"); the yaw eases ×10/s; standing, the marker's facing beats the neighbours' centroid within 4.5 m.
- **The ground word** under the figure (`WorldBuilder.FigureGroundMove`: ground.ts `typeAt` + the scope + prop water;
  `FigureGroundY`: the tile ladder inside a footprint, the world outside): swim / crawl / walk / walk_run, the sinks,
  the mirror. The clip is `moveClip(movement, run)` moving, `standingClipFor(activity, idleClip(movement))` standing;
  a clip the ground names drops the body by the ground's sink (move / idle depth); over water the root rides
  `floatRootY` = max(bed + sink, mirror), eased ×4/s; the underwater ghost is cut at the UNGATED mirror over the bed.
- **Stairs** (ruling P3-R9: `rideStep` ported here, E7 reuses it for the avatar): once the start landing is reached the
  ride owns the height — the ramp along the run — and it ends at the far landing.
- **Gait rate** (plan E7 Task 3, decisions 1–3; `Core/Figures/GaitSpeed.cs`, `Figures/FigureManager.Gait.cs`,
  derivations `tests/Derivations/gait_speed.md`): a looping movement clip (the kinds `FigureClips.MoveClip` gives for
  the movement words, walking and running) is measured once at fit time on the template's own skeleton — the foot
  lock's path over the planted steps, divided by their time (`GaitSpeed.MinContactShare` 0.2 of the clip in contact — 0.3 until 2026-12-17 refused the licensed jog on four of eleven rigs —,
  at least `MinCycleTravelM` 0.2 m of foot way, else unmeasured) — and cached with the fit data
  (`ClipExtras.GaitSpeedMS`). Every gait then plays at `OrderWalk.ClipRate(v, g)` = clamp(v / g, 0.25, 4.0): the order
  walk, the click walk, travellers, party followers, the key walk (`StepFigure`) and foreign avatars (`StepRemote`); an
  unmeasured clip (no foot bones, the procedural gait) is rated by its gait KIND: v / 3.5 m/s (`NpcWalk.RunSpeed`) when
  the clip that plays is the running pose's, else v / 1.5 m/s (`NpcWalk.WalkSpeed`) — so an unmeasured jog plays at
  rate 1 at full run, never run / walk ≈ 2.3×. A 1.70 m figure with reference proportions walks the reference clip
  (1.25 m/s on the 2.011 m rig ⇒ 1.0567 m/s) at 1.5 m/s with rate 1.4195 (runs at 3.5 m/s with rate 3.3122 on the same
  clip when the walk take stands in for a missing run clip). Checks: `--check
  clips` C9, the embody checks' "key walk clip rate" / "click walk clip rate", `GaitSpeedTests` (with the `ClipRate` cases).
- Not yet: the player-driven figure and first person (E7).
- `--check walk` (`Check/WalkCheck.cs`, `fixtures/walk/`, README there); `--offline` logs `offline walk …` lines: a
  figure moved 12 m over open ground, into the first painted water, and a room figure sent to another storey.

### Journeys and party followers (plan E6)

An overland journey is a `travel` motion order (§ A11b "Travel order"); the row's `travel` block is display state only
(target, arrival, departure countdown, gait). Dead reckoning, the route catch-up (`JourneyRoute`) and the avatar's
driver state machine are gone.
- **Along** (`Core/Orders/TravelTrack.cs`, vectors `travel_track.json`): the drawn point is the server's
  `journey_state` of the order's route, a participant's whole route or a non-participant's merged windows, on its own
  clock `TravelClock` anchored at `motion_now` (≤ 20 % rate correction, a jump with a 0.4 s blend beyond
  `SnapS` 2.0 s, standing while frozen). A poll's `pos` never moves a traveller.
- **Across** (`Core/Orders/TravelRefine.cs`, `Figures/FigureManager.Travel.cs`): only within `TravelNearRingM` = 64 m
  of the avatar (else of the camera focus) the open-air avoidance map (`MapOf("")`, travellers, followers, the avatar
  and standing figures as agents) may push a traveller sideways, `|l| ≤ 3.0` m along the shown normal (turning at most
  π/2 per metre), back at 0.5 m/s; never along. Inside a baked footprint the step is clamped on the navmesh, and a point
  held more than 3 m off the route for `HealGraceS` 5 s blends back onto it (0.4 s).
- **The own journey**: played like any order, no `/play/pos` reports while it lives; a walk key gives it up
  (`GiveUpTravel`: the figure stays where it is drawn, `POST /play/travel/cancel`, the server's answering `cancel` is
  skipped) and free walking takes over. The travel line (`TravelLine.cs`) is drawn from the own order's route.
- **Party followers** (`Core/Orders/FollowTrail.cs`, vectors `follow_formation.json`): while the leader plays a live
  `travel` and a follower's row carries `follow`, the follower walks on the leader's drawn trail (20 m, points
  ≥ 0.25 m apart) to its slot — rows of two, 1.2 m per row behind, 0.6 m to either side — at most 1.0 m/s faster than
  the leader, standing within 0.15 m, blending in 0.4 s beyond `SnapM` 10 m; when the leader's order ends it blends
  (0.3 s) into its row's placement.
- **Late start and long journeys** (plan E7 Task 4): a traveller read late (more than `LagFreshS` behind) whose drawn
  point lies more than 0.01 m off its track point blends onto the track in `PairBlend.BlendS` 0.4 s instead of jumping;
  a window track drops what lies more than 5 s behind its clock (`TravelTrack.Trim`, keeping the last point before), so
  a long journey never grows its point list.
- **Fresh windows** (plan E7 Task 5, `Core/Orders/TravelWindowRefresh.cs`, contract § A11b "Fresh windows"): a
  foreign traveller is drawn from route windows that reach 30 s past their read. The world-map poll renews them; when
  it pauses and a drawn window covers only `LeadS` 10 s or less ahead, the client asks
  `GET /play/orders?since=<seq>&windows=1` (at most every `SpacingS` 5 s, never in a frozen world) and merges the
  answer. A window that already reaches the route end (`eta_motion_s − motion_now` < 29 s) never counts, so an
  arrival asks nothing; with the poll running (6 s) the lowest coverage is 30 − 6 = 24 s and no request goes out.
- **Followers of a freely walking avatar leader** (plan E7 Task 8, spec 5h): the same formation also holds while the
  leader is an avatar (the own figure, or a row with `pos_report`) that moved faster than `FollowTrail.MovingMS`
  0.1 m/s within the last `FreeHoldS` 2.0 s, on a trail `free:<leader>` of its drawn points (a jump over `SnapM` 10 m
  starts a new trail). The server writes the followers from the leader's accepted reports (`app/core/party_trail.py`)
  and settles them on free points at its `stop`. After the halt a follower holds its formation slot until a world map
  is applied whose fetch began after the client knew the server settled (`FollowTrail.SettleDone`: the `ok` on the own
  `stop` report, or a foreign leader's applied `stop` row on its drawn point — the client then wakes the poll once), at
  most `SettleWaitMaxS` 8.0 s after the halt; then it blends (0.3 s) onto its row. A follower whose row carries a
  `place`, an interaction or a sit/lie activity never joins the formation.
- **Open-air avoidance cost** (plan E7 Task 9, `Core/Figures/OpenAirAvoidMeter.cs`): once per 60 s of client time,
  and only if an open-air agent lived in that interval, the client logs `[native] open_avoid agents_max=<n> ms=<sum>`
  (most open-air agents in a frame, summed wall time of the avoidance sync); `scripts/measure_client_execution.py`
  reads it into the measurement table.
- `--check travel` (`Check/TravelCheck.cs`, `fixtures/travel/`, `fixtures/README.md` "Travel additions") and the xUnit
  tests `TravelTrackTests` (with the `TravelClock` cases), `TravelRefineTests`, `FollowTrailTests`.

### Pair clips and bind anchoring (Task 32)

**Real figure sizes** (owner decision 2026-11-20, scene-render `pairScale.ts`; core `Core/Figures/PairScale.cs`, vector `pair_scale.json`): a half's root path, measured on 1.70 m figures, is scaled by the figure's own `a = BodyHeight / 1.70` about the clip's contact pivot `C` (`pair_pivot_cm` of the clip row, absent/invalid = the clip frame's origin): `p' = C + a·(p − C)`, then the anchor transform. `a == 1` returns the root untouched (bit-identical to before). A pair/group half's renderer-only `shift_cm` scales with `a` (`Figure.HorizontalScale`); a solo shift and a furniture entry/exit stay absolute. Pair roots are keyed by kind AND set (`ClipIndex.PairRoots[kind][set]`, first file per (kind, set) wins, vector `clip_commit.json`) and resolved along the figure's set chain `[...Sets, '']`, the order `ClipsFor` picks the clip file by — before, the last set listed supplied the root of every set. `--check pairs` QS covers the set chain and the pivot-free 1.70 m case; non-1.70 m placement is covered by the vector only.

**Role turns** (owner decision 2026-11-23, scene-render `pairFit.ts` `roleTurnFix`/`fixPivot`/`fixRoot`; core `Core/Figures/RoleTurn.cs`, vector `role_turn.json`, hand derivations `scripts/smoke_role_turn_vectors.mjs`): every role of a pair/group clip may carry a renderer-only turn, `orientation.role_turn_deg` = `{role: [tilt, roll, yaw]}` (the former partner-B `partner_turn_deg`/`partner_yaw_deg`). `ClipLibraryRules.ParseEntries` keeps only the entry's OWN role's turn (`ClipSourceEntry.RoleTurn`, a file is one role; absent/malformed = none), carried to `PairRoot.Turn` and read with `ClipLibrary.RoleTurnFor` from the same file `PairRootAt` resolves. `FigureManager.ApplyRoleTurn` (in `TickPair`, after the anchor placement, and `PairTargetAt` in the pair-height loop sample) turns the figure like npcs.ts `applyPairFix`: frame `eulerYXZ(0, yaw, 0)`, pivot = `fixPivot(root, frame, Figure.PairHipsAt(clip, t) ?? (0, Figure.PairHipsBindY, 0))` — the half's hips point at clip time `t` from its position track in the root frame (the preview lowers the root by the clip's hips drop whereas here the root stays on the ground and the drop is in the hips position track), falling back to the standing bind hips height `PairHipsBindY` (else body height × 0.53) when no hips position track is bound — the root moves to `fixRoot`'s position and its rotation becomes the fix quaternion × the yaw/lean Euler; `StepFigure` takes the fix off again before every frame (`clearPairFix`), `SnapTo` drops it. The seat calibration of `ApplyBody` reads the yaw/lean Euler without the fix. Not ported: the pair-bend pivot bookkeeping (`pairBends`), which has no native counterpart.

A furniture pair, a solo furniture scene and a finale play from the ORDER (plan E5; core `Core/Orders/SceneClock.cs`,
`Core/Figures/PairClip.cs` `PairPlay`, vectors `pair_clip_phase.json`, `pair_clip_geometry.json`, `pair_height.json`,
`pair_blend.json`). The row's `interaction` (§ A8a) is the play state only (id, kind, role, members, anchor, loop,
duration) — it carries no clock any more, and the row has no `finale`:
- **The clock** is the order's `scene` block: the start value `clip_s + max(0, motion_now − clip_at_motion_s) · tempo`,
  then real dt · `tempo` (0.2..1) while the world runs. One `SceneClock` per order id is shared by every actor it names,
  so both halves read the same clip second in the same frame. A revision with a new `clip_key` or `scene_id` restarts
  it at 0, a new `tempo` opens a new section, the same revision changes nothing. There is no snap and no poll-driven
  re-adoption: `--check pairs` Q3/Q4 and `--check orders` R10–R15 and R20–R22/R25 assert it.
- **The joint start** (`Core/Orders/PairStart.cs`): the clip starts when every actor this client plays stands at its
  access, at the latest `eta + PairStart.GraceS` (5 s); an order with `awaits` waits for the revision without it, one
  with a `held` actor starts at the accept of its `active` revision (`--check orders` R18–R19b, R23, R24b, R27).
- **The pair** is the order's `pair` block (id, kind, anchor, loop, duration); each actor's `clip_role`/`alt` picks
  its half. The half `<kind>__<role>` plays at the phase (cycle wrapped, one-shot clamped a millisecond short of its
  end), re-seeking only beyond 0.2 s of drift; the root stands at `anchor + R_y(yaw) · pairRootAt(phase)` — at the
  place's first slot when the anchor names one, else the room's stand (`roomStandY`), else the ground. A half the
  library lacks (or a rig without a player) falls back to the ordinary placement and the solo clip.
- **The end** is the pair order's revision `ended` (server `prop_action_engine._publish_pair_end`): every actor named
  lets go in the same frame (the own avatar's half is held for its run's end, at most `OwnPairEndHoldS`). An older
  order never replaces the newer one a figure plays (`AcceptOrder` compares seq, then revision).
- **Pair entry** (Task 84): each new interaction id blends from the rendered position and yaw for 0.4 real seconds,
  with smoothstep weight toward the moving clip root and shortest yaw. Polls, clip reseeks and same-id half changes
  preserve that view clock; world freeze stops the clip but keeps the blend running. Furniture keeps its slot height.
  First-sighted figures are placed before the adoption pose is captured.
- **Invite/accept feedback**: the shared HUD sends `pairFacing` before HTTP, turning only the own avatar toward the
  rendered partner without reporting position. `asked` retains the turn (including an arrived B1 seat); HTTP failure
  or a `declined` response restores the previous facing. Steering or pair adoption releases the preview so a late
  answer cannot overwrite the newer facing.
- **The root path** of a half is its hips XZ (`extractRootPath`) — METRES as Godot imports the clip (the browser's
  FBXLoader keeps Mixamo centimetres and divides by 100); a still-standing half whose constant hips curve Godot dropped
  gets the one key of its node default.
- **Bind anchoring** (ruling P3-R14, the Figure constructor / `anchorFigureBind`, vector `figure_normalisation.json`):
  every model body is centred on its SKINNED bind box in XZ with its lowest point on the root (`FigureBind.Offset`);
  the bridges' travel base and the body's `groundY` carry it. Test3_mia's mesh had its origin in the middle: it stood
  0.85 m deep in the ground before.
- `--check pairs` (`Check/PairCheck.cs`, `fixtures/pairs/`, README there).

A finale (§ A8c, Task 96) comes per actor name from the order's `scene.finales` and plays once per id, starting at frame
zero; one already over when first seen (its `started_motion_s` + `duration_s` lies behind `motion_now`) is marked seen,
never played. `Core/Figures/FinaleClip.cs` owns its independent frame clock (frozen with the world), in CLIP seconds:
it advances by dt · the block's `tempo` and ends at `duration_s · tempo` (the player runs at `SpeedScale = tempo`); `FinaleClipTests`
uses the same hand-derived numbers as browser smoke [1]–[9]. A pair half uses its own root path at the
interaction anchor while the action clock continues underneath. A solo temporarily replaces the place pose;
the arrived own B1 avatar uses seeked playback and returns to its held clip. Finales use the figure's set
chain without stand-ins, play without looping, and wait at frame zero for an on-demand fit. A missing clip
skips only the finale; losing both interaction and place ends it immediately. One `[figures] finale …` line
records each start, and one `finale skipped …: missing clip …` line records a missing clip. The pairs and
prop-actions checks cover these paths without a server or world database.

Alternative halves (G6, Task 112) are appended from the listing's `alt_clips` under
`<kind>__<role>~<alt>`, with their own raw root paths and normal per-rig lazy fitting.
Both interactions and finales prefer that exact half; if this rig lacks it or its root,
they use the role's own `<kind>__<role>`. Placement always reads the root of the clip
actually played at the same anchor and phase. Missing both halves retains ordinary
placement. `--check pairs` Q112 covers imported alternatives, missing-alt fallback,
rig/root availability and alternative finales; the shared geometry vector runner
consumes all 28 current cases, including the G6 name cases.

**Finale effects** (`Core/Effects/DropletSim.cs`, `Core/Effects/DropletSurface.cs`, `Figures/FinaleDroplets.cs`,
`Figures/DropletSurfaces.cs`): a finale's `"droplets"` entries fire deterministic ballistic pulses from the emitter bone
on a real-seconds clock (halted while frozen) up to the client-wide 1500-droplet budget. Figures with a skinned mesh use
no capsule broad phase (collision capsules stay in use only to suppress pulses born inside another figure and to set the
rest plane; figures without a skinned surface keep capsule-skin hits): each mesh surface is partitioned once into
dominant-bind triangle groups with rest-space bounding spheres (built on the thread pool when the effect starts; a cast
waits only if a surface's groups are not ready yet), and `DropletSurfaces.Cast` culls segments against the
figure's posed bounding sphere and the frame's posed bone-group spheres, then lazily skins only the unique vertices of
passing groups. Inside each bone group, triangles are ordered by a 30-bit rest-centroid Morton code into 32-triangle
chunks whose exact posed AABBs are built right after group skinning to reject non-overlapping chunks before testing
front-face triangles. Landed droplets bind to a `SurfaceAnchor` (triangle + barycentric weights + tangent-plane downhill slide
offsets) and batch re-anchor onto the posed surface per figure once any droplet slides `ReanchorSlideM` (3 mm), tracking
curved and deforming surfaces without drifting off small triangles. Each `FinaleDroplets` node sets `TopLevel = true` at
an identity transform so its `MultiMesh` instances render directly in world coordinates regardless of `FigureManager`'s
transform, and frees its resources and the shared `DropletSurfaces` buffers once finished. Checked by
`tests/DropletSimTests.cs`, `tests/DropletSurfaceTests.cs`, `--check pairs` and `--check channels-real`.

### Hair chains (hair-chain port, stages 1 and 2)

The browser's hair-chain runtime, own body only. **Ported:**

- the collision core (`Core/Figures/Collision.cs`, Godot-free): the `collision` payload of the model answer
  (`CollisionPayload`, read by `FigureManager.FetchInfo` from `model.collision`, handed to the figure as
  `Figure.Collision`), `bindCollision` (`CollisionBinding`, the endpoint rule `jointNowFrom` / `capsuleNow`),
  the push `pushOutOfCapsules` with the squeeze rule and the bind rule, `tipBindFactors`, `contactAngle` and the
  point form of `keepHairTipOutside` (`HairTipTurn`);
- the hair chains in `Core/Figures/SecondaryMotion.cs`: the group fields `hair` / `anchor_blend` / `anchor_from`
  (`MotionGroup`), today's skin (`todayBlend` / `swingShare`, the hair pass after the solve, rows-only groups),
  the tip contact against the `HAIR_REGIONS` capsules with the bind rule (the tip per link: next joint, else the
  measured reach, else twice the centroid), `contactTips()`;
- the wiring in `SecondaryMotionModifier.TryCreate`: body joints from the NON-garment skins (a `garment_` name or
  a `garment` object in the glTF extras, ancestors included), the reach cached per template mesh beside the
  centroids, `SetCollision` per body.

Checked by `shared/test-vectors/collision_core.json` (187 cases, 1e-9) and `hair_chains.json` (11 end-to-end
cases, 1e-8 m), generated from the TypeScript by `scripts/export_hair_vectors.mjs` and replayed by
`tests/HairVectorTests.cs`, and by `--check secondary` H1–H3 (`Check/HairCheck.cs`, GLBs built in the check:
a chain tip kept out of the head capsule, 16 mm → ≤ 1 mm; today's skin following the payload rows).

The partner capsule contact and the partner's `channels` are ported, see "Channel guidance in a pair interaction".
The garment push shader (stage 3) is ported but OFF by default, see "Garment push" below.
**Accepted deviations:** the collision bind space is the skinned geometry space (Godot's bind poses; three's
`bindMatrix` = identity, the mesh instance assumed to sit in the skeleton's frame); distances use `Math.Sqrt`
where the TypeScript uses `Math.hypot` (last-bit differences, inside the tolerances).

### Garment push (stage 3, OFF by default: `--garment-push`)

The browser's GPU garment push (`packages/scene-render/src/garmentCollision.ts`): the vertices of every skinned garment
mesh (card hair included) are pushed out of the figure's own collision capsules in the vertex shader, after
skinning. **Ported, OFF unless the client is started with `--garment-push`** (no rebuild needed; the start log says
`garment push: ON`). Off, nothing is created and no mesh or material of a figure changes (not even the GLB's
`_COLLIDE` is read). There is no Graphics-tab entry: that tab lives in the shared React HUD
(`packages/player-ui`, outside `native/`), so the switch is the command-line flag only.

- **Pure half** (`Core/Figures/GarmentPush.cs`, Godot-free): `garmentKind` from the name (`garment_<kind>_…`; the
  runtime reads `extras.garment.kind` first), `garmentCapsules` (hair → `HAIR_REGIONS`; footwear / accessory → none;
  every other kind → all but `CLOTH_EXCLUDED_REGIONS` = arm + hair-only + partner-only regions; at most
  `COLLIDE_MAX` 16), and the GLSL. That GLSL is a line-by-line transcription of the browser's `GLSL_PASS_OWN` /
  `glslAxisOffset` / `GLSL_SETUP_OWN` / `glslSqueezeFunction` (own list), with `COLLIDE_PASSES` 2, the bind rule, and
  the `SQUEEZE` for hair. Every constant comes from `Collision` as a `#define`. `Inject` puts the declarations and
  the function before `vertex()` and `VERTEX = mix(VERTEX, collidePush(VERTEX, CUSTOM0.xyz), clamp(CUSTOM0.w, 0, 1))`
  as its last statement (three: `patchCollisionVertexShader`). It refuses a shader it cannot carry (already patched,
  `skip_vertex_transform` / `world_vertex_coords`, `CUSTOM0` in use, a `return` in `vertex()`).
- **Runtime** (`Figures/GarmentPushModifier.cs`, one per figure body, created in `Figure.SetBody`): each surface of a
  pushed garment wears a per-figure `ShaderMaterial` that is its own material's shader plus the push. A
  StandardMaterial3D goes through the generator port `StandardShaderCode` and is fed by
  `CutMaterials.FeedStandard`, the same port and values as the room cut. A ShaderMaterial, such as the secondary
  motion's skinned-normal twin, keeps its own code and every parameter (its `skin_linear` is copied each frame).
  The mesh is a per-template copy with `CUSTOM0` = RGBA float: the unskinned position, plus the GLB's `_COLLIDE` in w
  (read from the GLB bytes like the strand attributes, matched to Godot's vertex order by position; default 1). Each
  frame a `SkeletonModifier3D` runs after the secondary motion and the strand hair, and before the first-person head.
  It writes the capsules into the space `VERTEX` is in at the end of `vertex()`: world capsule (skeleton global ·
  bone global pose, the CPU twins' convention) → mesh global⁻¹, radius × linear scale. The bind capsules are
  the binding's, in geometry space. While the per-strand hair runs on a mesh, that mesh wears its own materials
  again (the browser's `excludeMesh`). Godot draws the shadow pass with the same material's `vertex()`, so the
  shadow is pushed too, and no second material exists.

Checked by `tests/GarmentPushTests.cs`. That suite runs the shader TEXT itself through a small GLSL interpreter
(`tests/GlslMini.cs`) on every `pushOutOfCapsules` case of `collision_core.json` and on 300 random cases, both
squeeze and plain. Each result is compared with the C# twin `Collision.PushOutOfCapsules` within 1e-12. The suite
also checks the `#define`s against the C# constants textually, with no other number literal allowed, and checks
that `Inject` only adds text. It covers the refusals and the capsule sets per kind as well. `--check secondary` G1–G7
(`Check/GarmentPushCheck.cs`, on a GLB built in the check) proves these points:

- Off, every mesh and override is the same object.
- On, hair and shirt are pushed and the boots and body are not. The capsule counts are 4 and 2 (≤ 16).
- `CUSTOM0` holds the position and the right `_COLLIDE`.
- Each material is the source text plus the push, compiles, and keeps every uniform and value. The hair keeps
  scissor 0.15, `cull_disabled` and the vertex-colour albedo.
- The uniform ends equal Godot's own skinning of the bind ends (≤ 1e-4 m) on a figure that is scaled, turned
  and posed.
- A pose change moves the uniforms but not the bind uniforms.
- A secondary twin is wrapped again. Exclude and release restore the meshes and materials.

**What to look for when judging (`./native … -- --garment-push`):**

- **Success:** hair and clothes no longer sink into the shoulders, chest or upper arms, in motion and in the shadow.
- **Failure modes:**
  - A garment that turns invisible or magenta: the shader did not compile on the real backend. The log may show
    `shader garment-push[…]: FAILED`, but only the driver's compiler sees SPIR-V.
  - Garment vertices exploding or stretching to a fixed point: the capsules are in the wrong space.
  - A garment that differs in colour, alpha or sidedness from the run without the flag: the look was not
    preserved.

**Unverified headlessly:** pixels and the backend compile. The dummy renderer runs Godot's shader-language parser
and type checker, which the check uses (a deliberately broken push is refused), but not the GLSL/SPIR-V
generation or the driver. Also unverified are the cost per frame on a GPU, and meshes whose instance does not sit in
the skeleton's frame (every glTF import does).
**Partners (hair only):** a hair mesh's material carries the partner block (`GarmentPush.FunctionSqueezePartner`,
garmentCollision.ts `COLLIDE_GLSL_FUNCTION_SQUEEZE_PARTNER`): while the figure plays a pair interaction, every frame
the 8 partner capsules (hair consumer of the frame's partner snapshots) nearest to the mesh's world sphere go into
`partnerA/B` / `partnerCount`; the push fades per vertex (D7, `Collision.PartnerRadius`, max 4 cm), partners first, the
own body last. A pushed hair makes the figure a partner reader in the sphere plan (`PairChannelFrame.Entry.HairReader`).
**Deviation:** the push reads the frame's one partner snapshot (taken before any solve); the browser re-reads it after
every figure's secondary step, so a partner capsule on a bone the partner's secondary motion drives is read at its clip
position here. Not numerically checked in Godot: the uniform values `WritePartners` writes (the GLSL and the block's
data are, in `tests/GarmentPushTests.cs`).
Vectors: `collision_core.json` [pp]/[rp]; `tests/GarmentPushTests.cs` runs them through the shader text and checks
the uniform block against scripts/smoke_partner_hair_push.mjs [3].
**Not ported:** the per-garment-mesh LODs and shadow meshes
make a garment skip the push (logged), as does a surface whose material is neither a supported StandardMaterial3D
nor a spatial ShaderMaterial.

### Rigid shaft (`MotionGroup.rigid`)

The browser's RIGID SHAFT (`secondaryMotion.ts` module docstring, commit 7ed4aa305): an extension chain whose
active state names a rigid pose moves only at its root link. **Ported** in `Core/Figures/SecondaryMotion.cs`
(`MotionPayload.cs` reads the optional `rigid`, default 0, and blends it over 1.5 s like the other state fields):
the root's blended r for a chain of ≥ 2 links (`RigidOf`); the swing share (`ShareOf`: root share + r(1 − share),
inner share × (1 − r)) for the motion limit and the own-capsule contact limit (the hair pass keeps the plain share,
as in the browser); an inner link's share of the static droop × (1 − r) before the normalisation; an inner link's
gain, translate and spill × (1 − r) and its length ratio s → 1 + (s − 1)(1 − r); the root keeps lerp(own tip,
shaft tip, r) outside its own capsules, the shaft tip being the chain's last tip in the root's bone frame as
rendered at the end of the last update (bind before the first), with the bind-rule factors taken at that point and
recomputed while r moves (`ShaftFactors`). r = 0 leaves every existing vector bit-identical.

Checked by `shared/test-vectors/rigid_shaft.json` (11 end-to-end cases, 1e-8 per number), generated from the
TypeScript by `scripts/export_hair_vectors.mjs` on the fixture of `scripts/smoke_rigid_shaft.mjs` (static droop at
r 0 / .5 / 1, the lateral shake at r 0 / .5 / 1 and 0 → 1, own-capsule contact at the shaft's end, a bind-capped
capsule while r blends) and replayed by `tests/HairVectorTests.cs` (`RigidShaftVectorTests`, plus r 0 against an
absent r bit for bit). The channels' radial guidance and the depth scale parts of the rule run in a pair interaction
("Channel guidance in a pair interaction"), the partner capsule contact too.

### Channel guidance in a pair interaction

While a pair or group interaction runs, the attached part's chain is guided as in the Game-Admin Pose library
(packages/scene-render is the reference; nothing here decides geometry of its own).

- **Core** (Godot-free, `Core/Figures/`): `Channels.cs` (channels.ts — zones Φ ∪ C, the engagement with its
  hysteresis and 0.2 s ramp, the gate, the radial guidance, the depth joint and scale, the region weights and
  `ChannelBinding` = `bindChannels` on the body skin), `ContactTarget.cs` (contactTarget.ts + mouthOpen.ts
  `mouthApproach`: the mouth channel from the head bones, the hands as point targets), `PartnerFrame.cs`
  (partnerContact.ts spheres and selection, partnerFrame.ts `planPartnerFrame`), `ChainBend.cs` (chainBend.ts —
  limits by raised fraction, shares, distance gate, the solve, the root angle; pairFit.ts `findContact` /
  `contactSampleOf` / `bendSample`), `PairContact.cs` (figureRuntime.ts `applyRootAngle` / `bodyFrame` /
  `targetsNow`), and in `SecondaryMotion.cs` `stepChannels`, `guideLink`, `zoneOf`, `finishChain`,
  `opChains()`, `channelOccupants()`, `bendChain()`. The payload: `collision.channels`, `collision.mouth`,
  a capsule's `r_surface`, a motion group's `op`.
- **Clip data** (`ClipContact`, `Core/Figures/ClipIndex.cs`): the listing row's `contact_target.relations`,
  `bend_limits.limits` and `root_angle` — the server has already resolved clip value over package default over
  shipped default. `ClipLibrary.ContactFor(clip, sets)` reads them from the file the figure plays.
- **The frame** (`Figures/PairChannels.cs`, frameLoop.ts `runFigureFrame`): `FigureManager.Tick` poses every
  figure and enters each one that plays a half (`Figure.EnterPairFrame`); in the deferred skeleton updates the first
  entered modifier to step takes every entered figure's snapshot once (`FigureChannels.Take`: channels + hands on
  the posed bones); each `SecondaryMotionModifier` step then runs the solver with its partners, the clip's root
  angle and the chain bend toward the relation's target, and files its occupants; `PairChannelFrame.Completed`
  fires after the skeleton updates of the frame, when `OccupantsOf(name)` (channel, w, link segments, k, approach,
  the entering figure) is complete. Channels and hands hang on body bones no modifier moves, so there is no frame
  of lag between the partners.

- **Partner capsules** (`Core/Figures/PartnerContact.cs`, partnerContact.ts; in `SecondaryMotion.cs` `gatherPair`,
  `pairTurn`, `keepTipOutsidePair` with its hysteresis): the snapshot carries the partner's capsules on the posed
  bones; a chain's tip is kept out of them unless the channel it is engaged in lists the capsule in `suppress`
  (`suppressedIds`). Who is whose partner is the sphere plan (`PartnerFrame.Plan`), run over the figures entered
  in the pair frame.
- **The surface** (`Figures/FigureSurface.cs`; core `ChannelOpening.cs` = channelOpening.ts, `MouthOpen.cs` =
  mouthOpen.ts, `ChannelReadout.cs` = channelReadout.ts + hud readoutReports.ts; the consumers are figureRuntime.ts
  `driveMouth` / `applyChannelOpenings` / `channelReadouts` and frameLoop.ts' budget). `PairChannelFrame.RunSurface`
  runs once per frame after every entered modifier has stepped, before `Completed`:
  - *The opening.* The body surfaces around an occupied channel are displaced on the CPU exactly as in the
    reference (bind-space write-back through the inverse of the vertex's blended skin matrix, normals recomputed
    over the touched triangles). Godot side: the figure gets its OWN uncompressed `ArrayMesh` clone of the body mesh
    on the first occupied frame (the pattern of the strand hair), the `MeshInstance3D` shows the clone only while a
    channel is open and the shared template otherwise, and a recompute uploads only the candidate vertex range with
    `RenderingServer.MeshSurfaceUpdateVertexRegion` (positions, normals). At most `ChannelOpening.Budget` = 1 bind
    or recompute per frame over all figures, with a rotating start; a recompute is skipped while nothing moved more
    than 1 mm / 0.5°. A shader was not chosen: the rule needs, per vertex, the nearest of several link segments, the
    vertex's own skin inverse and new normals, and it would have to replace every body material.
  - *The mouth.* A built payload channel `mouth` with `open_height` / `teeth_gap` on a body with a jaw bone
    (`jaw`, opening angle from the bone's `mouth_open_deg` extra, default 30°) and/or the morph `mouth_open`: the
    value is the larger of the engaged one and the approach. Nothing else writes the jaw or a blend shape natively;
    as in the reference the jaw pose REPLACES what a clip wrote while the value is above 0, is left alone at 0, and
    gets its rest once on the way back. Neither jaw nor morph → not driven. The value is computed in the surface
    pass and posed in the next frame's phase A (right after the clip player), one frame later than the reference.
  - *The readout.* Per occupied channel the raw readout; `ReadoutReporter` sends the means once per second and key
    to `POST /play/scene/readouts` (`AnimaApi.PostSceneReadoutsAsync`, scene id from the roster's `interaction.scene_id`).

Checked by `shared/test-vectors/channel_rules.json` (292 cases, 1e-9) and `channel_frame.json` (10 end-to-end
cases, 1e-8), generated from the TypeScript by `scripts/export_channel_vectors.mjs` and replayed by
`tests/ChannelVectorTests.cs`, and by `--check channels` (`Check/ChannelCheck.cs`): the same cases through real
figures and the modifier (1e-4 m), guided against unguided, the engine-stepped frame, the cost; the opening on a
skinned patch from the uploaded bytes (1e-5 m against the rule), the mouth 0 → open → 0 with jaw and morph, the
readout reports, the cost of the surface pass. The check reads `channel_frame.json`; `package.sh` ships it, so it
also runs from the AppImage (`AnimaNative-….AppImage --headless -- --check channels`), and without the file it
stops with a message that says so.

**Pair height** (the vertical size compensation, `Figures/FigureManager.PairHeight.cs` + `Figures/PairHeightPose.cs`,
rule `Core/Figures/PairHeight.cs`): at the start of a pair interaction, and whenever a member's model, clip, size or
the anchor changes, the loop is sampled at 24 phases without rendering — each member placed and posed from the clip's
own tracks, the part's chain at rest on that pose against THIS receiver's opening — spread over ticks at 1.5 ms per
tick, everything put back within the tick. The offset is written into the bone poses in phase A (not as a skeleton
modifier: the partner snapshot of phase B reads every figure's poses before its modifiers ran). With every member at
1.70 m nothing is measured or applied.

**Not ported:** the shared partner cull (`cullPartnerList`); the HUD-bus publisher of
the readout (no consumer in the game). **Deviation:** the sphere plan runs over the figures entered in a pair frame,
not over every figure in the scene. Own capsules only reach hair groups natively (the extension-tip contact is
not ported, see Hair chains), so the own-capsule shaft contact runs for a hair group with rigid > 0.

### Per-strand hair (stage 4: core and runtime)

The browser's per-strand hair (`packages/scene-render/src/hairSimMath.ts`, `hairSim.ts`, `strandBudget.ts`).
**Ported, Godot-free** (`Core/Figures/StrandSim.cs`, `Core/Figures/StrandHairDriver.cs`):

- the served strand record `GET /characters/{n}/model/hair-strands` (`HairStrandRecord.Parse`, version 2), its
  parameters with the JavaScript `Number` / truthiness rules (`StrandSim.ParamsOf`), the int8 head SDF and its
  trilinear sample + gradient (`DecodeSdf` / `SdfAt`);
- `bindStrands` (`StrandSim.Bind`, the per-vertex card/u attributes checked against the record — a mismatch
  throws `StrandMismatch`), `strandTargets`, the sim step (gravity T-U3, Verlet in the target frame, distance + bend
  Gauss-Seidel, the root angle limit, collide = SDF → own capsules with the bind rule → face box → SDF, tether,
  the 1.05× length clamp), `rebuild` of positions and normals in head-bind space, `RootInertia` with its carry, the
  factor tables (two kept, keyed by the bind object's identity);
- the clock of `createStrandHair` (`StrandHairDriver.Update`): fixed 1/60 s steps with the remainder carried, at
  most 4 per frame (a longer frame keeps its last 4/60 s and carries the head's motion before them rigidly), every
  step posed at its own time (`lerpFrame` slerp of the follow/head matrices, the capsule ends linear), reset on
  delta > 0.25 s or a head jump > 0.5 m, frozen = nothing stepped, the cost EMA (`cards × 0.015 ms` before the first);
- the budget `pickStrandFigures` (`StrandBudget.Pick`, `STRAND_LIMITS` 2 figures / 8 m in, 9 m out / 8 ms).

For stage 3 and the strand runtime, these facts about Godot 4.7 were checked in the source (master, `gltf_document.cpp`,
`renderer_rd/shaders/skeleton.glsl`, `shader_types.cpp`). Skinning is a compute pass (GLES3: transform feedback) BEFORE
the user `vertex()`. So `VERTEX` / `NORMAL` there are already skinned, and the bind position has to come from a
custom channel. The shadow pass runs the same `vertex()` (`IN_SHADOW_PASS` tells them apart). `VERTEX_ID`,
`CUSTOM0..3`, `BONE_INDICES` and `BONE_WEIGHTS` exist in `vertex()`. User functions cannot read built-ins, while
local arrays, uniform arrays and `#define` sizes compile. The headless dummy renderer parses shaders but does not
build SPIR-V, so a shader here cannot be verified on pixels. The runtime glTF import reads only the custom attributes
`_CUSTOM0..3` and `TEXCOORD_2+`; `_STRAND_CARD`, `_STRAND_U` and `_COLLIDE` are DROPPED and must be read from the
GLB bytes. Vertex order per primitive is kept, but vertices that no index references are removed.

Checked by `shared/test-vectors/strand_sim.json` (55 cases: the hand-numbered cases of `scripts/smoke_hair_sim.mjs`
`[1]`–`[14]`, the fixture digest, the small maths, `pick`) and `strand_clock.json` (3 cases: `createStrandHair`
through three — a Spine2/Head rig with a skinned card mesh and the torso capsule, 128 frames over every clock branch:
60 Hz, 20 Hz, 7 Hz (the 4-step cap), a 0.3 s reset, 144 Hz remainders, a 1 m jump reset, frozen frames, a walk;
plus the rest pose rebuilt bit for bit), generated by `scripts/export_strand_vectors.mjs` and replayed by
`tests/StrandVectorTests.cs` (plus the factor-table identity of smoke `[7b]`, V8's `Math.hypot` and the record
parser by hand). Tolerances: 1e-12 for the small maths, 0 for the rest pose and "hang = targets", 1e-7 m for the
simulation runs (measured: the C# lands within 5e-8 m after 4 s of walking; the files hold float rows at 9
significant digits, so the bind rows sit at 1e-8). `Math.hypot` is ported exactly (`StrandMath.Hypot`, V8's
Kahan sum); the capsule push inside the step is `Collision.PushOutOfCapsules` (`Math.Sqrt`, inside the tolerance).

**The runtime (wired, ON wherever a full-tier model names `hair_strands`):**

- the record: `ModelInfo.HairStrands` (api.ts: both `url` and `sha256` non-empty, else none),
  `IWorldSource.GetHairStrandRecordAsync` (`Core/Api/StrandRecordApi.cs`, through the byte cache) and
  `StrandRecordCache` (`Core/Figures/StrandRecordCache.cs`, one per manager, keyed by sha256): 404 = none for good,
  any other failure, a network error or bytes with another SHA-256 = forgotten and asked again after 30 s
  (`STRAND_RETRY_MS`), a record of another version = none;
- the attributes: `StrandGlb.Read` (`Core/Figures/StrandGlb.cs`) reads every primitive carrying `_STRAND*` accessors
  from the plain GLB bytes in the template's parse task, with Godot's kept-vertex order (`KeptVertices`: the
  referenced vertices ascending, all of them for an unindexed primitive). The binding takes a skinned surface only
  when its imported positions equal the primitive's kept positions BIT FOR BIT (`StrandGlb.Matches`; skinned
  surfaces import uncompressed) — anything else refuses the strands and the hair keeps its chains;
- the handle: `Figures/StrandHairModifier.cs` (a `SkeletonModifier3D` before the first-person one; `createStrandHair`):
  head/follow binds by `BoneNames.Norm` over the hair skin, the record's capsules minus region `head` bound to
  the BODY skins (`CollisionBinding`, `Collision.Version`), `StrandSim.Bind` on Godot's arrays with card/u in
  Godot order. On: the MeshInstance wears an owned uncompressed `ArrayMesh` clone whose card vertices are skinned
  to the Head bind alone (the scalp cap, card 0, keeps its skin); each frame that rebuilt, positions + octahedral
  normals are encoded into the clone's own vertex-buffer bytes (`StrandUpload`, layout from
  `RenderingServer.MeshSurfaceGetFormat*`) and sent with ONE `MeshSurfaceUpdateVertexRegion`. The upload runs in
  the modifier pass, before the skeleton's skin upload of the same update, whose version bump makes renderer_rd
  re-skin the instance from the new buffer. Off: the template mesh goes back;
- the figure (`Figures/Figure.Strands.cs`): `PrepareStrandHair` (full tier only, refused once with a log line),
  `SetStrandHair` (never in first person; `SetFirstPerson(true)` switches it off), and while it runs the secondary
  motion gets `StrandRules.WithoutHairGroups` (revision `<rev>:strands`, no hair group);
- the budget (`Figures/FigureManager.Strands.cs`, every `_Process` after the figures' tick): visible, not first
  person, within 9 m and a ready handle → `StrandBudget.Candidates` → `Pick` (2 figures, 8 m / 9 m, 8 ms);
  everyone else runs the chains. No camera: nobody.

Checked by `tests/StrandRuntimeTests.cs` (the record cache through the cases [a]–[d] of
`smoke_strand_record.mjs` plus version/network failure; the GLB reader with an unreferenced vertex and a strided
POSITION; Godot's octahedral quantisation by hand values; the byte layout of the upload; `WithoutHairGroups`) and
by `--check secondary` S1–S5 (`Check/HairStrandCheck.cs`, GLBs built in the check and imported by Godot):
S1 the unreferenced vertex dropped and mapped around, card/u on the right Godot vertices, the head capsule left out,
a record of other cards refused; S2 the clone, Head-only card skin, cap skin kept, the uploaded bytes equal to the
vertex buffer Godot itself builds for the same arrays (byte for byte), off restores the template mesh; S3 90 frames
at 60 Hz with horizontal cards falling and the head pitching: the positions decoded from the uploaded bytes equal a
twin `StrandHairDriver` posed by hand from the rig within 9.3e-6 m (float bone matrices), normals within 6.6e-4
(16-bit octahedral), the tips fell 79 mm; S4 five figures: the nearest two run strands with no hair chain, the
third (`MaxFigures`), the one at 12 m and the first-person one keep their chains; S5 the bench line.
**Cost (bench S5, headless, Debug build, this machine):** 400 cards / 13 610 vertices: sim + rebuild 11.7 ms, encode
+ upload call 0.6 ms per figure and frame (the GPU copy is the dummy renderer's no-op). With the 8 ms budget the
first figure is always admitted, a second only while the sum fits, so a hair of that size runs on one figure at a
time.

**Unverified:** pixels — no display server here, so that the re-skin really picks up the new buffer in renderer_rd
is read from the source, not seen. The clone's skinned AABB is the template's (Godot keeps per-bone AABBs from the
surface data), so a long hair falling far outside the bind pose could be culled at a screen edge.
**Partners:** while the figure plays a pair interaction, `StrandHairModifier` hands the frame's partner capsules
(hair consumer) to `StrandHairDriver.SetPartners`; each stepping frame the nearest ones (to the rest centre carried by
the head) join the step capsules without a bind, ahead of the own ones (hairSim.ts). Vector `strand_clock.json`
[clock-p] (smoke_partner_hair_push.mjs [6]: no row stays inside the partner sphere).
**Not ported:** the check-only metrics
`scalpExposure` / the raster cameras. The strand hair mesh leaves the garment push (stage 3, above) while it runs,
as the browser excludes it. **Deviation:** the record is fetched only when the
template's GLB carries a strand primitive (the browser fetches it for every full-tier `hair_strands` model and
refuses at binding).

### Clip memory and figure cost (Task 35, ruling P3-R11)

Measured on the world copy (`--offline`, 14 model figures + 1 portrait, the dump's model rotation as in Task 28):

- **What a template holds.** Every character model is fitted once per tier (the template key is URL + set chain +
  height) with the whole library: ~110 clips, 5 800 tracks, 312 000–320 000 keys. Godot keeps a key as
  `TKey<Quaternion>` (32 B); inserted one by one, a track's vector grows by 1.5× and keeps the spare slots. Measured
  with `FigureTemplates.ProbeClipMemory` (one template re-fitted, the static memory its Animations give back): **41.4 B
  per key = 12.6 MiB per template** before Task 35.
- **One-call keys** (`KeyWriter` in `Figures/ClipLibrary.cs`): a retargeted track's keys are written with ONE
  `tracks/N/keys` set — exact vector size — whenever that stores exactly what the inserts would (every time a float,
  strictly ascending far above Godot's merge tolerance; else key by key). On the world copy every track qualified:
  **35.7 B per key = 10.9 MiB per template** (−14 %), the fit's interop calls drop from one per key to one per track.
  `--check pairs` Q9 retargets a whole template both ways and compares every key bit for bit.
- **Identical clips shared** (`FigureTemplates.ShareIdentical`): a retargeted clip carries a SHA-256 of everything
  written into it; a later template whose clip comes out bit-identical binds the earlier Animation instead of a copy.
  That happens for the same model at another height or set chain and for the fallback pool, NOT across the two tiers
  of one model (the server's low bake moves the rests by ~1e-6 and the fitted clips then differ by up to 2.5° on a
  bone: a near-match would change what plays). Root-motion clips are re-locked per template and never shared.
- **Retired models** (figures.ts `retireModels`/`freeRetired`): once a character's model changed (new URL) and no
  figure shows the old template, both tiers of the old model are freed on the 1 Hz tier tick (`--check figures`).
- **The loop flag is per figure** (Task 32's minor): Godot keeps `loop_mode` on the shared Animation, three on the
  per-figure action. The shared Animation keeps the listing's flag; a figure that needs the other one (a pair stored
  with another `loop`, a bridge — always one-shot like the browser's `bridge.setLoop(LoopOnce)`) plays its own
  bit-identical twin `loop/<clip>` (`Figure.PlayName`, `--check pairs` Q8).

The offline log's `figures memory:` line (and the bench log's `bench figures memory:`) states figures, templates, build
fit times min/median/max, keys planned / fitted / held, the estimate at `FigureTemplates.KeyBytes` = 36 B/key, the per-clip
fit times at build and on first use (wall, main thread, worker) with the longest main-thread turn and body swap, the
probe (debug engine only), Godot's static memory / objects / resources and the managed heap (with the probe: live after
a full collection). Every bench result carries `figures`, `figuresAnimated` and `clipMemMiB`;
`--bench-matrix=no-figures` measures what the figures cost per frame (all hidden and their tick stopped against the
interleaved baselines).

### Lazy clip fit (Task 35b, ruling P3-R15)

Task 35 measured the cost of fitting the WHOLE library per template: ~40 s of the boot (mostly the per-clip ground
measurement of Task 31), ~11 MiB per template (~300 MiB in a world where every character has its own model at both
tiers) and main-thread frames of 30–60 ms whenever a figure's other tier was fitted during play. Now
(`Figures/TemplateClips.cs`, `FigureManager.ClipFit`):

- **The build only PLANS** the library: per candidate clip whether it binds on the rig (the fit's own loop, counting
  only) and the action table — so a figure's kinds, bound tracks and keys, missing kinds are what they were. It FITS
  the movement poses (standing, walking, running, swimming, treading water, crawling) and, before a figure is shown on
  a template, what that figure plays (its activity, its current clip on a tier swap, its pair half).
- **Every other clip is fitted when a figure first needs it** (play / crossfade / bridge / pair) and then serves every
  figure of the template. Until it is in, the figure keeps what it plays; a bridge waiting for its clip holds the figure
  (pace 0, the height too), a pair half holds it on its point.
- **Off the main thread**: the retarget's key math (`ClipLibrary.Compute`, on keys read once at the clip import), the
  bridge relock and the ground measurement run on worker threads; the engine work (writing the Animation, sampling it,
  adding it to the library) runs on the main thread in turns of ≤ `FigureTemplates.ClipBudgetMs` (4 ms) per frame. The
  model's GLB is parsed on a worker too; the scene generation, bind box gathering, rest correction and plan each take
  their own frame. The skinned arrays of a model are read once by that worker and
  stay with its meshes for every reader (`Figures/MeshData.cs`); the fit keeps only the ~1 000 vertices the ground
  measurement samples.
- **Identity**: `--check clips` compares every lazily fitted clip (the bridges fitted on their first play, the rest
  afterwards) with an eager fit of the same world — every key, the travel/turn/lift/ground extras and the skeleton pose
  at five times per clip bit for bit. Every other check runs `ClipFitMode.OnDemandSync` (the same plan, a needed clip
  fitted inside the call that asks for it) and gives the numbers of the eager fit.

On the world copy (`--offline`, same dump as Task 35): boot `figures` stage 44.6 s → 9.1 s; fit per template
2.3–5.6 s → 24–75 ms (plan + movement poses); a clip on first use ~13 ms wall, ≤ 4 ms per main-thread turn; after the
bench drive (28 templates) clip keys held 2.69 M ≈ 92 MiB → 0.17 M ≈ 6 MiB, fitted (= what a world with a distinct model
per character holds) 8.83 M ≈ 300 MiB → 0.41 M ≈ 14 MiB; Godot's static memory 2728 → 2527 MiB; no headless frame
over 15 ms of process time in the drive (before: ~490 samples).

### § B5a verify (Task 15)

After each mount `Core/Scene/SceneVerifier.cs` diffs every mounted plate and wall (its box from the emitted
vertices, through the location group's transform, back into the tile frame) and every placement (world box +
outer position, with its storey-0 lift; `surface_scale`/`surface_box` where a spec bakes a surface) against the
payload through the vector-checked cores of `SceneVerify`; a spec that placed nothing is a `geladen` row (the
browser's field name). The log line is the browser's, in English: `[verify] <loc>: N numbers checked, no deviation
> 0.01 m (models P/T)`, or the deviation count plus a table. Differences to `window.__sceneVerify`: one report per
location (the browser's detail report overwrites its shell report), degenerate pieces are not built here and
therefore not measured; every storey is (Task 16).

## Offline: the real world without the server (Task S3c)

`tools/dump_payloads.py` opens a COPY of a world directory through the FastAPI
app itself (`TestClient`, no lifespan — no agent loop, no LLM), logs in as a
temporary player that mirrors a user of that copy, and writes exactly the
answers the client reads, laid out like `fixtures/` (binaries as hard links into
the copy where possible). It refuses a world inside the repository's `worlds/`
and an output inside the repository — the user's content stays out of git.

```bash
./.venv/bin/python native/tools/dump_payloads.py --world /path/to/COPY --out /path/to/dump --as-user NAME
$GODOT --headless --path native -- --offline=/path/to/dump --goto=LOCATION
```

The offline run builds the same world as online (`Check/FixtureSource.cs` serves
the dump) and prints `offline world …`, `offline scatter …` (with a `digest=` of every placed instance — two runs
that placed the same scatter print the same digest), `offline figures …`, `offline veil[…]`
and the shader lines, then quits; with `--verify` it also prints every location's verify table. The dump tool
refuses every non-loopback connection and stubs the image service (a copy's config never makes it probe a gateway).

## Scatter (Task S3)

`--scatter` turns on BOTH layers the browser bench's `&scatter=0` hides
(`terrainGround.debugParts().scatter` + `.undergrowth`), from the same inputs:
`GET /play/terrain` (areas bottom to top with their `meta.scatter` rows — the
server already puts the prop's `variants`, `model_variants`, `prop_height_m`,
`sway_factor` on each row — the type catalog's `meta.undergrowth`/`sway_m`/
`color`, and `prop_boxes`) plus the worldmap rows' `boundary` (location
footprints) and `game_time.total_seconds`. `/assets/props` is not read: the
browser's ground does not read it either (§ A9: the row carries the prop facts).

- **Where** — `Core/Scatter/ScatterMath.cs` is an exact port of the shared sampler
  `packages/scene-render/src/scatter.ts` (+ `occupancy.ts`): same PRNG, same
  candidate stream, same verdict order. `--check` compares it with vectors the
  TS function itself wrote (`fixtures/scatter_reference.json`, frozen since plan E3) within 1e-6 m.
- **Scattered props** (`Scatter/ScatterField.cs`, port of `ground.ts`
  `buildScatter`/`binProp`/`mountUrl`): the 64 m cell window around the camera
  target (k = ceil(120/64)), one occupancy grid per cell, clearance estimated
  until the mesh is measured, then re-sampled; one `MultiMeshInstance3D` per
  (row, model variant, tier) — the tuft cone until the GLB lands, the `low` tier
  on the cheap buffer and the `full` tier on its own buffer; the per-instance LOD
  of `scatterLod.ts` with its defaults (full < 35 m, hysteresis 35–45, low to
  120 m with the share sinking to 0.25, `instanceHash` thinning, view cone).
- **Vegetation on rock** (terrain look stage 3, client-side only): a spread scatter row and the undergrowth thin out
  with the slope where the ground shader paints rock — kept share `1 − smoothstep(32°, 45°, slope)` of the ground
  normal over ±2 m, decided per instance by a deterministic hash (`GroundDetailMath.KeepsVegetation`). The shared
  TS port and `scatter_reference.json` stay untouched: the rule filters after the port's sampling.
- **Undergrowth** (`Scatter/UndergrowthField.cs`, placement ported from `undergrowth.ts`):
  cells within 128 m of the target, seed per (area, cell), density
  `0.8/m² × meta.undergrowth` — the sampler's PARENT points, unchanged. Terrain look stage 4a styles them
  (`Core/Scatter/UndergrowthStyles.cs`, `UndergrowthArt.cs`): the kind's `meta.undergrowth_style` (grass, meadow,
  forest, scrub, rocky, reeds; absent = grass) is a weighted mix of twelve procedural elements (grass, tall grass,
  flower, fern, leaf litter, mushroom, dry grass, bush, pebble, stone, reed, sedge), chosen per parent from a hash of
  its position; cells within 40 m of the target add 2–6 clump children per parent (fill mix, within 0.9 m, drawn to
  17 m). Colour = the mean colour of the ground's surface slice × the ground's own brightness patches at the
  instance, moved toward the element's colour, ± brightness/hue per instance, root dark → tip light painted in the
  art; flowers/seed heads/cattails/caps/leaves take an accent colour. Every element has its own cull (24–90 m) and
  the shader shrinks instances smoothly over the fade band before it (no popping); stones and mushrooms are lit
  solids without wind; nothing casts a shadow. One MultiMesh per (cell, area, element, parent/child).
- **Wind** (`Scatter/ScatterShaders.cs`): the browser's `applySway` vertex
  displacement as a Godot spatial shader on every scatter/undergrowth material.
- **Cadence** (`Scatter/ScatterLayer.cs`): the browser's 1 Hz tick (LOD pass,
  then the window/cells follow the camera target) plus its movement driver
  (another pass after ≥ 100 ms when the camera moved > 8 m or turned > 10°).
- **Off the main thread** (Task 26): a moved window, a re-drape, a measured
  clearance or a new terrain asks for ONE rebuild (`Coalescer`); the sampling,
  the ground heights and the instance buffers are made on a worker from frozen
  inputs (`ScatterField.SampleWindow`, `UndergrowthField.SampleCells`, a
  `WorldHeight.Snapshot`), only the MultiMesh nodes on the main thread; the old
  props draw until the new ones stand. The boot's first window runs the same
  functions inline. The summary line carries `worker_ms= mount_ms= ug_worker_ms=
  ug_mount_ms= discarded=` (last/largest). On the real world: worker 85–145 ms,
  mount ≤ 3 ms per 64 m step (was 100–160 ms of one frame).

Far impostors (Tasks 38/91) use a 128² RGBA8 midday bake and its full mip chain.
Finished bakes share the client disk cache's budget, LRU and Clear cache
action. Keys include the model URL's content version (`v=`), texture size and
`ImpostorDiskCache.BakeCodeVersion` (bump for any bake change). URLs without a
content version remain session-only. A disk hit uploads the finished image
without loading a GLB, rendering or reading back. A miss uses the global
RenderingDevice's asynchronous readback on the render thread; mip generation
and raw serialization run on a worker. One viewport bakes at a time, and the
session cache retains 256 released bakes (~21.3 MiB of pixels). The per-bake
log reports the main-thread readback request time. `--check scatter` checks
disk identity, restart, corruption, shared clear/limit/LRU; with a Vulkan
display it also compares a fixture's async RGBA8 and mips bit for bit against
the old `GetImage()` path and measures the request (< 5 ms). Headless runs
explicitly report that GPU proof as skipped.

Not drawn (this favours Godot): the `along`/`edge`/`center` rows (counted, logged as
`skipped`), the camera corridor fade. Different but cost-neutral: the
`aligned` yaw uses the angle without the surface axis; the undergrowth's layer
mask gate is the geometric "topmost painted area" test.

## Audio (Task 59 / E8-T2)

Task 59 (E8-T2) owns native audio. `Music`, `Ambient` and `Voice` send to
`Master`; all are non-positional linear-amplitude buses with a 50-ms volume
ramp. `av3d.audio.v1` is read from the per-server HUD storage mirror before
HUD handoff, including with `--no-hud`. Defaults match the browser:
master .8, music .5, ambient .6, voices 1, music/ambient enabled, TTS auto.

`App/Audio/AudioOut.PlayPlaylist(PlaylistBus.Music|Ambient, urls,
crossfadeS: 3, seed: null)` is the Task 60 driver boundary. An identical URL
list keeps playing; an empty list stops. Lists shuffle with the browser's
seeded PRNG, preload six seconds before the seam, and crossfade through eight
linear sin/cos segments. Fade is capped at one third of the decoded duration;
the seam is begin + duration − fade. Playlist changes fade old sources out
linearly. Godot starts at the first frame at/after the seam, so timing has
frame jitter compared with Web Audio's scheduled clock.

All formats are detected by signature and fetched through the current
session's `IWorldSource.GetBytesAsync`, including `/tts/tmp/` URLs. Runtime
MP3/Ogg/WAV decoding occurs on the Godot thread. Playlist streams cache per
URL; speech streams release at end/stop and are never cached. Broken files
are skipped with one application log line per failed attempt; an all-broken
round becomes silence.

The Graphics tab shows a Local cache section when the host publishes
`clientCache {bytes, limitBytes, entries}` (the browser publishes null).
Clear cache writes `pending_clear` under `--cache-dir` (default
`user://cache`), shows zero immediately and leaves all active files usable.
The next process start removes the cache's version trees before any worker
loads. `--clear-cache` performs the same cold start without the HUD; scene
and character reloads do not consume the flag. If clearing fails, that process
runs without disk caching, logs the failure and retains the flag for a later
restart. "Cache size" in the same section sets the limit (`cacheGb` of the
graphics prefs: 4, 8, 12 or 20 GiB, default 8, per server; it is read before the
store opens). Full, the least recently used bodies go. A model, clip or clip pack
stored under a new `v=` takes the older versions of its address with it; a
character's address keeps its last three, one per outfit worn. The `cache:` log
line counts both (`evicted=`, `replaced=`).

Bridge v4 `speak(url)` waits for a correlated `speech-done` acknowledgement
on playback end, failure, stop or overflow (Task 65 / P3-R38). The HUD renders
and plays one line at a time, as in the browser. The native cap of three
waiting lines remains as a safety net. `stopSpeech`
stops now and clears the queue; a late download cannot restart it. HUD page
reload also stops speech. `setVolumes` applies only changed volume targets;
`applyAudioPrefs` updates music/ambient switches and raises `PrefsChanged`
for Task 60. TTS selection, rendering and its switch remain in CEF.

`--headless -- --check=audio` (also `--check audio`, included in full
`--check`) loads `fixtures/audio/` and checks codec durations, real bus and
player gains on a fake clock, capped fades, seams, stop ramps, queue overflow,
handler wiring and broken-file skipping. It does not assert audible sound.
Task 60 supplies the live day/night/terrain soundtrack driver; listening
acceptance against real music and TTS remains Task 61.

## HUD (Task S4)

The browser HUD itself — `hud/hud.html` of the `hud` workspace, built to `static/hud/` and served by the Anima server at
`/static/hud/hud.html?bridge=gdcef` — runs in an off-screen Chromium
(gdCEF) and is drawn over the world (`Hud/HudOverlay.cs`):

- **View**: a full-window `TextureRect` on canvas layer 5 (above the status
  line, below the login screen), 60 fps. gdCEF never sets a CEF
  `background_color`, so the windowless page paints with a transparent
  background and the alpha arrives in the texture; Chromium's alpha is
  premultiplied, so the rect blends premultiplied. 3 s after the page loaded a
  log line `hud: transparency probe: … alpha=…` reports the painted alpha
  outside every HUD surface (0 = transparent) and inside the first one.
- **Bridge**: protocol v4 of `hud/src/hud/bridge.ts` (prop-action preparation and
  correlated mutation invalidation, plus speech completion), one JSON string per
  message over gdCEF's JS binding (`window.godotMethods.hud_bridge(json)` →
  `HudOverlay.hud_bridge`, Godot's `js_emit("hud_bridge", json)` →
  `window.godotEvents`); the page picks `gdcefTransport` by `?bridge=gdcef`.
  Godot is the scene side: it sends `boot`, the game state the chat, plaque
  and menu read (`clock`, `connection`, `mode: overview`, `selected`,
  `openView`), and `ui` actions; it receives the HUD's ui state
  (`hitRects`, `typing`, `overlayOpen`, `menuOpen`) and game actions
  (`zoomTo`, `clearSelection`, `closeOpenView`, `setVolumes`, `applyAudioPrefs`, `speak`, `stopSpeech`,
  `backToTitle`, `setShowAll` (admin only), `applyScatterPrefs`, `markResume`
  (acknowledged; the page reload after it rebuilds the world, see "Taking over another character"); the others
  are logged once, and a player-triggered one answers with a toast "Not available in the native client yet").
  The page's `localStorage` writes go over a second binding method, `hud_storage` (see "HUD settings across
  starts").
- **Input**: a mouse event goes to CEF over a HUD surface (`hitRects`) or
  anywhere while an overlay is open, otherwise to the camera; the side that
  got the press keeps the pointer until release; CEF always sees the pointer
  for hover. Keys go to CEF while the HUD types (or an overlay is open) — the
  camera's W/A/S/D are gated then — otherwise Enter/F → open chat,
  M → menu, Esc → close the menu.
- **One login**: the Godot login screen logs in; its session cookie
  (`av_session`) is then written into CEF by a script on `/health` (the
  server's smallest anonymous page, same origin) — gdCEF exposes no cookie
  manager — and the HUD opens already signed in. CEF requests incognito and uses a fresh private temporary
  profile per process, removed after CEF shuts down. This also isolates cookies when the Chrome runtime uses
  a disk profile despite the incognito setting. Reusing the same token skips browser logout; a different
  token retains the guarded cleanup of an unfinished back-to-title. Each handoff logs its outcome.
  HUD settings are kept by Godot, independently of the profile. CEF has no DevTools port; its log keeps warnings and
  errors (including the bridge's `console.warn`) while suppressing per-message info logs.
  Editor runs use `user://cef/debug.log`; unpacked exports use `<binary>/logs/cef-debug.log`.
  A read-only export/AppImage falls back to `user://cef/debug.log` (Linux:
  `~/.local/share/godot/app_userdata/Anima Native/cef/debug.log`). Before CEF starts,
  a log larger than 20 MiB moves to `.1`, replacing the previous backup. "Back to
  title" in the menu logs out through the HUD page (CEF drops its cookie),
  then Godot returns to its login screen (see "Start" → "Back to the title").

Start (the HUD is on whenever the gdCEF artifacts are next to the binary):

```bash
./anima-native.x86_64 -- --server=http://192.168.8.244:8000 --user=demo --goto=LOCATION
```

What to look at on the PC with a display:

1. After the login: the HUD appears over the world (rail, chat corner,
   clock) and the world is visible everywhere between the panels — no grey or
   black page background; half-transparent panels have no dark fringe. The log
   line `hud: transparency probe` says `alpha=0` outside the surfaces.
2. The chat: F or Enter opens it; click into the composer, type a line, send
   it — the line appears in the transcript and a character answers (the
   HUD's own requests are signed in).
3. While typing in the chat, W/A/S/D/M/F type letters and do NOT move the
   camera or open the menu.
4. The plaque: click a figure in the world → its plaque (name, activity,
   mood) appears; "Zoom to" flies the camera to it; the close button or a
   click on empty ground clears it.
5. The menu: M opens it, M or Esc closes it; "Back to title" returns to the
   Godot login screen and a second login brings the HUD back.
6. A click (and a drag, and the wheel) on a half-transparent chat panel does
   NOT reach the world: the camera neither pans nor zooms; a camera drag that
   starts in the world keeps going when it crosses a panel.

## Offline checks of the export

The exported build can run the check too: copy `fixtures/` next to the binary
and start it with `--headless -- --check` from inside the repository (the figure
fixtures read the clip FBX files and a demo character GLB in place — `repo:`
entries of `fixtures/urls.json`, resolved above the fixtures directory, then
above the working directory; the bench check compares the embedded camera path
with `shared/bench/camera_path_v1.json` the same way). `--headless -- --check-bench`
works the same way.

## Layout

| Path | Content |
|---|---|
| `Main.cs`, `Main.tscn` | entry scene: login → world build → camera → (`--bench`) the drive; `--check`/`--check-bench` dispatch |
| `App/Main*.cs` | the rest of the entry scene's class, by concern: `MainSession` (login, session, back to the title), `MainWorld` (world build, boot stages, bench/offline), `MainSync` (poll, push stream, show all), `MainHud` (HUD game actions, picking, info panel) |
| `Cli.cs` | command-line parameters |
| `Core/` | the Godot-free library `AnimaNative.Core` (same namespaces `AnimaNative.*`, same subfolders): `Api/AnimaApi.cs` (HttpClient + cookie session, the server getters, `IWorldSource`), `World/` (payloads, `WorldHeight` + bench `Anchor`, `LocationView`), `Ground/` (`LayerCut`, `TerrainNormal`, `WaterTileField`), `Water/` (`WaterShade` + the ripple twin, `WaterRaster`, `WaterProfile`, `Waterfalls`, `WaterGates`, `PropWater`), `Terrain/` (`TerrainLod`, `TerrainField`, `TerrainLodGlsl`, `TerrainShaderTwin`, `HeightTiles`), `Scatter/` (terrain payload, sampler, LOD and undergrowth maths), `Hud/HudProtocol.cs`, `Ui/LauncherSettings.cs` (the launcher file's rules: parse, serialise, merge with the flags, server-address normalising), `Ui/SessionFlow.cs` (login / character switch / back to title / lost session as one decision), `Ui/HudStorage.cs` (the kept HUD settings: file model, 256 KB cap, the handoff's seed script), `Bench/` (path + statistics, the embedded `camera_path_v1.json`), `Figures/` (CharacterRows + the placement orchestration, NpcPlacement, FigureGround, RoomSpots, FigureStands, the clip rules), `Gltf/` (Meshopt decoder + its P/Invoke), `Sync/` (Task 10: `PollScheduler` = pollCore.ts, `SyncStream` = syncHub.ts + `HttpEventSource`/`SseParser` for `/events/sync`, `BootTracker` + `BootRetry` = game/boot.ts + `retryBoot`, `LocationsCache`/`LocationsSync` = the ETag'd `/world/locations?view=3d`, `ConnectionState`, the frame-pumped `TimerQueue`) |
| `tests/` | xUnit project on Core (`dotnet test tests`) |
| `test.sh` | `dotnet test` + build + headless `--check` |
| `World/` | the Godot side of the world (payloads, height + anchor and the view rules are in `Core/World/`): the CDLOD terrain node (`TerrainLodNode.cs`), the waterfalls / underwater ghost / prop water sheets (`WaterfallLayer.cs`, `SubmergedGhost.cs`, `PropWaterSheets.cs`, `WorldBuilder.Water.cs`), `place()`, recipe meshes + materials, model cache + placements (`SceneModels.cs`), surface library, shader safety, the builder |
| `tools/dump_payloads.py` | Task S3c: dumps the client's HTTP answers from a COPY of a world for `--offline` |
| `Gltf/` | runtime GLB import (the Meshopt decode is in `Core/Gltf/`) |
| `Figures/` | world-map characters: figures (fed by Main's poll, placed by the room ladder once a second), portrait sprite, fallback pool, clip library (import, pick, retarget), rest-pose correction |
| `Ui/` | login screen (server, user, password), `LauncherStore` (`user://launcher.json`), `HudStorageStore` (`user://hud_storage.json`), the overview camera, the label overlay (`LabelOverlay.cs`: projection, order, the label CSS in `LabelStyle`), the performance probe (`PerfProbe.cs`) |
| `Hud/` | gdCEF wrapper (`GdCef.cs`, the one class that calls the extension), protocol v4 scene side (`Core/Hud/HudProtocol.cs`), input routing + figure picking (`HudRouting.cs`), the overlay node (`HudOverlay.cs`) |
| `link_cef.sh`, `cef_artifacts/` | the one-time gdCEF link; the linked folder is gitignored |
| `Ground/` | Task S3b: the layer-cut port + payload (`Core/Ground/LayerCut.cs`, incl. `wantedTiles` and the natural-ground maths), the shading-normal twin (`Core/Ground/TerrainNormal.cs`), the ground shader (`GroundShader.cs`, + its water variant), the loader that builds slices/masks/material (`GroundSurfaces.cs`); the water numbers are `Core/Water/` (the tile field `Core/Ground/WaterTileField.cs`), the water's fields ride on the terrain's near lattice (`Core/Terrain/TerrainField.cs`) |
| `Scatter/` | (payload, sampler and LOD/undergrowth maths are in `Core/Scatter/`) prop GLB → grounded mesh, the two MultiMesh layers, the sway shaders, the cadence driver |
| `Bench/` | the bench driver and its output (camera path `loadPath`/`samplePath` and statistics `summarize`/`percentile` are in `Core/Bench/`) |
| `Check/` | `--check`: fixture source and expectations, the S3c world (`S3cCheck.cs`: view rules, models, world props, water, shaders), § B5a (`VerifyCheck.cs`), the crossfade and occlusion (`PickCheck.cs` G), bench maths, scatter (`ScatterCheck.cs`, incl. the Task 26 worker build), the exploration veil (`VeilCheck.cs`), ground surfaces (`GroundCheck.cs`: requests, window bytes and probes vs. the TS functions, slices, shader parameters and its front-end compile, AO and normal by hand, the fallbacks), HUD (`HudCheck.cs`: rects incl. the CSS/window scale, routing table, message validation, outgoing strings, picking, cookie script, name lists vs. the TS sources, every gdCEF method this client calls when the extension is linked); `--check-bench [--scatter]`: offline bench smoke |
| `fixtures/` | offline payloads (incl. `terrain.json`, the scatter reference vectors, the cut-down layer bake + surface library + the ground reference values) + a real Meshopt GLB pair + character/clip answers (hand-derived numbers in its README) |
| `third_party/meshoptimizer/` | meshoptimizer v1.3 sources (MIT, `src/*.cpp`, `meshoptimizer.h`, LICENSE) |


### Soundtrack driver (Task 60 / E8-T3)

The mounted world starts one session-authenticated `GET /assets/audio` through
`IWorldSource.GetAudioManifestAsync`. Each scene session fetches once, including
a failed request; a world reload (including a character switch) starts a fresh
fetch. Errors or malformed data become an empty manifest, with no retries. An
audio-only HTTP 401 also stays silent without expiring the game session.

Selection runs every second and immediately on manifest arrival, GAME-clock
updates and changes to `musicOn`/`ambientOn`. Music becomes night above 0.8 and
day below 0.2; values on or between those thresholds preserve the previous
choice. Music uses a 4-second list-change fade, ambience 3 seconds. Missing
buckets stay silent. Task 59 still owns shuffle, track seams and stop ramps.

Ambience reads the smallest mounted footprint under the overview camera target,
or under the rendered avatar in embodied mode. Missing positions/footprints
mean silence. Terrain is trimmed and lowercased; manifest keys prefer an exact
match, then a case-insensitive match. The first nonempty terrain applies
immediately. Later changes (including silence and returns from silence) must
hold for 5000 ms. Switches apply immediately from stored/live preferences;
terrain tracking continues while ambience is disabled. Volume changes alone
do not re-tick the driver.

`--check audio`, `--check=audio` and the full `--check` include the fixture-world
driver cases: day/night hysteresis, terrain hold, rendered-avatar selection,
missing matching playlists, one-fetch lifetime and the 4-second music stop.
Headless checks verify state and routing; real device listening is Task 61.

### Section view

Offered only when the server lists `"section_view"` in the worldmap root field
`client_features` (a package capability, `docs/schnittstellen-3d.md` § A1.3).
Without it the client builds no window and leaves `X` alone (the HUD page, the
free camera and `Main` treat it like any other key); `Main.ApplyClientFeatures`
reads the list from the first map and every poll, building the window when the
word appears and unbinding, removing and freeing it when it goes. The session's
on/off choice is kept across both.

`SectionViewWindow` (`Figures/SectionViewWindow.cs`, drawn by `Figures/SectionCanvas.cs`; the
geometry in `Core/Figures/SectionView.cs`, the drawing data in `Core/Figures/SectionArt.cs`) is a client-only
picture-in-picture overlay (`420 × 320` px, `CanvasLayer` with a 2D `SubViewport`) that draws a schematic,
animated lengthwise section of the channel and the part of a running pair interaction — zoomed tightly onto both,
with a depth bar ("Depth NN %", or "Not engaged · X.X cm to the opening") and a stretch bar ("Stretch ×N.NN"). Key
`X` (unmodified, not while the HUD page is typing) toggles it on or off for the current session (default: off). It
shows for the WHOLE interaction while the pair has a part-to-target contact relation (a declared channel or the
mouth) in `PairChannelFrame`, engaged or not — the player's own pair first, else the first pair with one — and
`X` is left unhandled only when no pair has such a relation.

Every frame takes its measures from the scene (`FigureManager.SectionViewTarget` → `SectionInput`): the channel's
opening, axis, depth and declared radius; the part's chain segments with their core radii r_c (the link capsules' fit,
which matches the mesh — the surface radius is what the channel opens to in 3D, not the visible thickness), drawn as
one radius, their median (so a bigger character draws a bigger part); the engagement weight; the body directions (hips → head, the front, the head's up). The
picture's x axis is the channel axis (0 at the opening); y is the body direction the drawing asks for. The part is
always drawn straight ON the axis (`SectionView.Straighten`: its links in order with their 3D lengths, centred at
y = 0), so the channel's centreline never kinks — neither the angle nor the offset at which the part meets the opening
in 3D nor its own bend is drawn. Engaged, its tip sits at the real tip's depth along the axis and gives the depth share. The channel's lumen widens to the part (`SectionView.LumenHalfWidth`: a raised-cosine
max-kernel over the part's stations, 1.5 rest radii wide) and closes behind it; the wall keeps its area
(`WallRadius`), the stretch is the widest opening over the rest half width (`Stretch`). Not engaged, the part
lies on the axis in front of the opening, its tip at its real distance (no farther than
max(half its length, 4 rest radii); the strip shows the real distance). Outlines are smooth curves (centripetal
Catmull-Rom through the art's points), the part fades in over 0.6 radii at its root, and the view holds the whole
part and the whole channel in one metre scale; at depth 100 % the tip is at the drawn end of the channel. The view frames the
focus area (`Fit`) and eases in log space with a 0.15 s time constant (`EaseView`), so nothing jumps.

A channel whose art says `"backdrop": "receiver"` gets a still picture of the receiving figure behind the drawing
(`SectionBackdropCapture`, plan in `Core/Figures/SectionBackdrop.cs`): when the window opens on a pair, the receiver's
body meshes are instanced once into an own `SubViewport` world (shared meshes, a skeleton copy frozen at this frame's
pose), shot orthographically with right = the channel axis and up = the drawing's up, over 2.2× the view, then inked on
the CPU (an outline from the alpha, a slight flat tone) and freed again. The texture is anchored in the channel frame
(the opening is the origin, the drawing's metre scale) and drawn under every layer; the opening's projection is checked
(≤ 2 px) and a failed capture draws no backdrop. `--check channels-real` prints the status, the error and the
instances left per case. The copy's arms hang (`SectionBackdropCapture.FrozenPose`: each upper arm turned down the
trunk from its shoulder joint, everything below it in its rest pose), so no hand covers the face; the check wants every
joint below the shoulder at least 150 mm from the head bone in the picture plane.

A part whose art says `"capture": true` takes its shape from the owner's own mesh (`SectionBackdrop.PlanPart`): shot
the same way side-on to its straight chain, only the chain's bones posed (`KeptPose` collapses every other bone onto the
root) and a slab of ±1.6 drawn radii around the chain in the camera's near and far planes, then cut out around the axis and
faded in at the root (`CutPart`). The picture is never drawn; `MeasureProfile` reads from it the length from the root to
the last opaque column (the mesh's real end) and the half-widths above and below the axis at 25 stations
(`SectionPartOutline`, handed in as `SectionInput.PartOutline`). The drawn part then ends where the mesh ends, its outline
passes through every station above and below, its layers are laid onto that outline (`v` in shares of the art's own
outline, tip-anchored points keep their distance to the tip), and once engaged the wall lies on it from the opening to its
widest station near the tip (`SectionView.LumenHugging`, full weight). `--check channels-real` prints a
`SECTION MEASURED` line per picture and wants the outline within 1 px of the measurement at every station, the length
within 2 px, the wall within 1 px of the part at every engaged station and the mesh's end inside the picture. No
measurement: the rig radius and the art's profile.


What is drawn comes from `GET /play/section-art` (`docs/schnittstellen-3d.md` § A1.10), loaded once when the
feature is offered (`Main.LoadSectionArtAsync`): layers of polygons, lines and ellipses per channel id and per
chain op, in coordinates normalised to the channel's rest radius and depth and to the part's length and radius.
Without a drawing (an older server, no package, a failed fetch) the client draws the neutral fallback — a tube
and a capsule (`SectionArt.FallbackChannel` / `FallbackPart`).

Placement: the window takes the first corner, in the order bottom-right,
top-right, bottom-left, top-left (16 px margin), that overlaps none of the HUD's
panels (`HudOverlay.PanelsInWindow`, the page's hit rectangles in viewport px; an
open overlay covers all). It moves only when its corner becomes covered (or the
view is resized), not every frame. Its title bar can be dragged (also in the free
camera; the drag goes through `Main.HandlePhotoInput` before anything else, so
neither the camera nor the page sees it); the rest of the window lets the mouse
through. A dragged place wins over the corners, is clamped onto the screen and is
kept for the session, also across the character-switch rebuild (`CarriedSession`).

Real pictures: `ANIMA_SECTION_SHOT=<dir>` with `--check channels-real` under a display (not `--headless`, whose
dummy renderer draws nothing) writes start / half / full (and apart) PNGs per case and prints one `SECTION SHOT`
line with the measures; `ANIMA_SECTION_ART=<file>` supplies drawings in the route's shape, and
`ANIMA_PAIR_REAL_PART=<length>,<girth>` resizes the entering part to compare sizes.
