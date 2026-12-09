# `packages/` — the shared workspaces

Three private npm workspaces that the browser apps of this repository (`frontend/` = Game-Admin, `hud/` = the
HUD page of the native client) depend on. They exist for one reason: everything in here used to exist
**twice**, once in `frontend/` and once in the browser 3D scene that plan E3 deleted, and the two copies
drifted. What several apps need lives here; what is a matter of view state stays in each app.

No package is published, bundled or built on its own. The two UI packages are TypeScript sources
consumed through the workspace link (`"@anima/player-ui": "*"` in the consumer's `package.json`), so
the consuming app's Vite build compiles them and the consuming app's `tsc` type-checks them.

| Package | Directory | Consumed by |
|---|---|---|
| `@anima/player-ui` | `packages/player-ui/` | `frontend/` (Game-Admin) and `hud/` (the HUD page of the native client) |
| `@anima/scene-render` | `packages/scene-render/` | `frontend/` (the admin floor-plan preview); the native client (`native/`) is a C# port of the same rules (contract § B) |
| `@anima/dev-proxy-rule` | `packages/dev-proxy-rule/` | both `vite.config.ts` (`frontend/`, `hud/`) — the one dev-proxy rule |

---

## `@anima/player-ui`

The player-facing React panels plus the plumbing they need: the API client, the i18n provider, the
toast, the polling hook and the queue hook.

The 3D player's HUD docks these panels beside the world. Game-Admin also uses
shared character forms and plumbing. This package owns their common behavior.

Exports (`packages/player-ui/src/index.ts`):

- **Panels** — `ScenePanel` (chat), `SelfPanel`, `OthersPanel`, `BelongingsPanel` (inventory),
  `MindPanel` (+ `MindThoughtsSection`), `PhonePanel`, `NewsPanel`, `QuestsPanel`, `TaskPanel`,
  `GalleryPanel`, `InstagramPanel`, `SceneView`, `ScenesRecap`.
- **Dialogs and pickers** — `ChatGalleryPicker`, `GiftPicker`, `PlayerPhotoDialog`, `Lightbox`,
  `ZoomButton`, `EmptyState`, `ErrorBoundary`, `Toast`.
- **Plumbing** — `api` (`apiGet`/`apiPost`/`apiDelete`, also available as the `./api` subpath),
  `I18nProvider` + `useI18n`, `usePolling`, `useQueue`, `thumbs`, `clockFormat`/`clockSettings`,
  `icons`.
- **Styles** — `@anima/player-ui/panels.css`. It is themeable: every colour is a CSS custom
  property, and each app brings its own theme (`hud/src/hud/hud.css` + `theme-fantasy.css`, loaded after it).

Two conventions matter when touching a panel:

- **A panel bound to a skill declares it.** `PANELS` in `hud/src/hud/Hud.tsx` carries a `requires` field with a skill id (e.g.
  `instagram`, `send_message`). `GET /play/scene` reports the world's capabilities, and a panel
  whose skill package is not installed disappears from the HUD launcher. That is what
  makes a package's deletion test hold all the way into the UI.
- **The package never imports an app.** It receives everything through props and the shared API
  client; `react` and `react-dom` are peer dependencies supplied by the consumer.

Gallery and Instagram regeneration controls expose `detected` and `available` as
character-name arrays. Their `detect-characters` API responses instead carry
`available` as `{name, type}[]`; each panel extracts the names at the API boundary.
Dialog selection and submitted `character_names` therefore use strings, never
the API objects.

## `@anima/scene-render`

The geometric half of the 3D scene contract (`docs/schnittstellen-3d.md`, part B) — the code that
turns a scene payload into meshes. The server computes, the clients render, and "render" must mean
the same thing in the admin's floor-plan preview and in the 3D world, so there is exactly one
implementation of it:

- `place.ts` / `placeGeometry.ts` — the one `place()` routine of § B2.
- `clip.ts`, `layerCut.ts`, `depthCut.ts`, `cutouts.ts` — the room clip of § B1 (this is the piece
  that had demonstrably been written twice and had already drifted).
- `verify.ts` — the numeric diff of § B5a, which is how a 3D finding is argued here.
- `types.ts` — the payload types both renderers read.
- The rest is the shared vocabulary of the scene: `primitives`, `materials`, `slotMaterials`,
  `surface`, `storeyGround`, `groundAreas`, `stroke`, `scatter`/`scatterAxis`, `occupancy`,
  `figure`, `clipRetarget`, `leafPivot`, `mirrorSurface`, `hillshade`, `worldHeight`, `waterfall`.

`three` is a **peer dependency and is never imported by the package** — it is passed in as a
parameter. That keeps the admin's lazy loading of Three.js intact: the preview only pulls the
library when a user opens a floor plan.

**Deliberately not shared:** camera and LOD handling, fades, culling, labels, pathfinding, NPC
logic and editor overlays. View state belongs to each app. If a rendering bug is fixed in only one
renderer, the fix is in the wrong place — it belongs in the payload spec, in this package, or it is
genuinely view state.

## `@anima/dev-proxy-rule`

The ONE rule of a dev server: **what Vite answers itself, everything else goes to the backend.**
Both apps forwarded a hand-kept LIST of backend prefixes before, and both lists rotted — a prefix
missing from one does not 404, the dev server answers the API call with its own HTML and a `200`,
`res.json()` fails and the component blows up far from the cause. The deleted browser 3D scene's list
still named the long-gone `/state` while 150 of the 547 backend routes had no entry at all.

`createDevTarget({ publicDir, entries, aliases })` returns the function the Vite `bypass` hook
wants: the path Vite serves, or `null` for "proxy this". What Vite owns is small and fixed (`/@…`,
`/__…`, `/src/…`, `/node_modules/…`) plus the two things that differ per app and are therefore
parameters: the HTML entries and `public/`. An entry `x.html` answers `/x.html`, `/x` and `/x/` —
nothing deeper, which is what keeps the player PAGE `/play` apart from the player API `/play/…`.

Two details set this package apart from its neighbours:

- It is **plain JavaScript with node builtins only** (`index.d.ts` beside it for the typed import).
  A `vite.config.ts` is bundled before it runs, and `scripts/smoke_vite_proxy.py` imports the module
  with `node` — so the guard checks the very function the dev server uses.
- It is imported by **relative path** (`../packages/dev-proxy-rule/index.js`), not through the
  workspace link, so a fresh checkout's dev server works before the first `npm install`.

Each app binds the rule to its own pages in its own `dev-proxy-rule.js` (`frontend/`: `index.html`
at `/` and `/game-admin`; `hud/`: `hud.html`). `scripts/smoke_vite_proxy.py` runs every route of the FastAPI decorators through
both bindings.

---

## Working on them

```bash
npm install                  # once, at the repository ROOT (workspace root)

npm run lint -w frontend     # eslint over frontend/ + packages/player-ui/src + packages/scene-render/src
npm run build:admin          # tsc -b && vite build — type-checks player-ui through its imports
npm run build:hud            # tsc --noEmit && vite build — the same for player-ui
```

There is no `build` or `test` script inside any of the packages, and none is wanted: a build step would
reintroduce a stale artefact between the source and its two consumers. Type errors surface in
whichever app imports the changed file, so **build both** after a change here — `npm run build` at
the root does exactly that.
