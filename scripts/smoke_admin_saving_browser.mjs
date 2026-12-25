#!/usr/bin/env node
/** The saving rule in a real browser: a field is a draft until the one Save of its editor; a named button or an on/off
 * switch of something running acts at once. Real server, temp world, no LLM, no GPU.
 *
 * Usage:  node scripts/smoke_admin_saving_browser.mjs [screenshot dir]   (after npm run build; environment: admin_browser.mjs;
 *         CASES=sheet,clip runs only those)
 *
 * The surface library and the model capabilities lie in the program's shared/ folder, so their requests are answered
 * here and never reach the server. EXPECTED, by hand ("writes" = every request that is not a GET):
 *   surface   name, class, roughness, size edited -> 0 writes; another kind asks, staying keeps the name; Save with the size
 *             refused -> 2 writes (/meta with exactly name + material, /size), still unsaved; Save again -> 1 write (/size)
 *   late      a new kind is sent off, then Road opened and renamed: the answer that comes now leaves Road and its name; sent
 *             off and waited for, the new kind (Lake) is opened
 *   gallery   two pictures tagged (type of a, room of b) -> 0 writes, both stay in view, "Save (2)"; the 3D tab asks;
 *             Save with the room refused -> 2 writes, the type stored, the room still chosen and unsaved ("Save (1)"); Save
 *             again -> 1 write (the room), stored
 *   room      the name, and of the mug in the room Hidden and difficulty 40 -> 0 writes; one Save with the mug refused -> 2 writes
 *             (the place, the mug with both), the mug still unsaved; Save again -> 1 write (the mug), stored
 *   building  rotation Y +90, width 12, shift X 2 of the building model -> 0 writes, the preview is asked with the three; the
 *             2D tab asks; Save -> 1 write (/model3d/placement with exactly the three and the file), stored
 *   roommodel the hall's model on the floor plan: rotation, width 7, floor 0.3 -> 0 writes; with the attic selected a bar
 *             with the hall's name stays; Save there -> 1 write (/placement with the three), stored.
 *             Then the pool of the model (water answered here): look Lake -> 0 writes, the rotation rests; Save -> 1 write (the
 *             area with its look alone). Look Pool and floor 0.4 with the placement refused -> 2 writes, the pool stored, the
 *             floor still 0.4 and unsaved; Save again -> 1 write (the floor alone). "Save (Blender run)" with a turn or a width.
 *   prop      two variants, 1 with a pane, 2 with water of level 0.5 m (1 unit = 1 m). Variant 1 turned by 90 -> the picture in the viewer
 *             changes at once, its water rests; pane Mirror and Active off; of variant 2 the level 70 cm and look Lake -> 0
 *             writes, 5 unsaved fields; leaving the tab asks. Save -> 1 write (/bulk with exactly these, 0.7 as level), stored.
 *             Focusing the level and leaving it is no edit. Level 60 while the water is switched off elsewhere: Save -> 409, the 60
 *             stands, the area is off; Save -> stored. Discard changes asks and puts the angle back.
 *   propwater water found again in the background (its file is written here): variant 2 opened while it is stale says so, and
 *             without a click shows it once the file is right, a name typed meanwhile stands. Level 40 of r1 while a detection
 *             runs (the file is stale): Save -> refused, both edits stay. It
 *             finds r7 instead: Save -> 422, the page says that the edits of the area were dropped, the name stands; Save -> stored
 *   pictures  no save, but what the library loads: Stool, Lamp and Shelf with a picture of 1024 px each -> their rows ask for the
 *             96 px thumbnail, lazily, and no full picture is loaded. Stool "is generated" (said by the answers here): in 7 s the
 *             status is asked at 3 and 6 s, the list not once. Stool gets a new picture and is done -> one new list, one
 *             address of the three is another one, one picture is loaded, and nothing is asked any more
 *   rest      no save, but what the page draws: the Basin's viewer stands still -> no frame in 1.5 s; turned with the mouse -> frames,
 *             then none again; a double-click turns it back over several frames, then none; the field "Rotation Y" -> at least one. The material preview of Road draws nothing more, that of Lake
 *             (water) goes on. On d2ceaea6e both drew every animation frame (smoke_render_on_demand [R6])
 *   requests  Characters opened: the roster's open-steps and npc/list each asked once, no hairstyle-cleanup, no clip listing and
 *             no /model3d, the places by name alone; Nora opened: still no /model3d. A click on "Clean up hairstyles" asks once
 *             and says there are none. The preview of a pair clip: the built characters once, the props once, no /model3d, and the
 *             preview rests 3 s after Pause. Lean answers: Tavern with its Taproom and nothing but ids and names; the sets of the clip listing
 *   stale     the Wardrobe's file is gone (404, as after a build). With a name typed in the sheet: the note with "Reload page",
 *             the page stays and General still has the name. Without: the page reloads itself once, the second time the note stands.
 *             The hashed files are immutable for a year, static/admin/settings.js is not
 *   mapview   20 wheel events within one frame or two -> the map is drawn at most 3 times (old: 20) and has the zoom of all 20:
 *             1.2^-20 of the one before, clamped to 0.05..40; the same for 20 events 5 ms apart, in and out. A drag of 40 moves
 *             4 ms apart ends 120 and 80 px away, the last move included
 *   boundary  a corner of the 20 m plot dragged -> 0 writes, Save lights up; Save -> 1 write (the place), the corner stored
 *   german    no save, but the page in German: Manor's floor plan with the props open -> the tabs Bibliothek (open) and Platziert,
 *             which rests and says why while no room is selected; Hall selected -> it opens and names the empty room
 *   map       Tavern set down (it gets the 10 m square) and turned by 90, Manor set down 40 m beside it -> 0 writes, "Save (2)"; Save ->
 *             1 write (/placements with both, a boundary with its base for Tavern alone), stored. A corner of Tavern dragged ->
 *             0 writes; Save -> 1 write (id, boundary, base; no position). Turned again: Discard changes asks and takes it
 *             back. Unplace -> 0 writes; Save -> 1 write ({id, unplace: true}), the boundary stays stored
 *   mapforms  a flight path of two points: Create -> 1 write; renamed: the mark, Discard changes puts the name back and stays
 *             open, renamed again: Save -> 1 write. A stack of boxes (no Blender) opened: Save rests; columns 4 -> 0 writes, Discard
 *             changes -> 3 again; 4, Save -> 1 write and the dialog stays open, clean. The world edge of three points:
 *             Save rests until it is closed, then Create -> 1 write; opened again it is clean
 *   describe  the proposal (answered here, no LLM) applied -> 0 writes besides the question; Save -> 1 write (the place with the text)
 *   access    one character ticked -> 0 writes; the sheet's Save -> 1 write (/config), stored
 *   engine    minutes 30 typed -> 0 writes; the switch -> {enabled: true} alone, 30 still typed; Save -> {idle_minutes: 30} alone
 *   models    vision switched and a note typed -> 0 writes; a search that hides the row leaves it; Save -> 1 write with all five
 *             two providers list "gamma", P reports vision Yes and Q No: a note typed in one row leaves both values
 *   lora      name and word edited -> 0 writes; Save -> 1 write with both, stored under the new name; a scan that drops the
 *             entry while it is edited names it
 *   frame     Model Capabilities (a row; the sampler preset), LLM Templates and User management inside the settings page: with an edit another section
 *             asks, Cancel keeps the edit, Discard opens the section; without an edit nothing is asked
 *   controls  four things that look the same on every page. The resting Save of a clean place does not change under the mouse;
 *             the open sub-tab is no coloured button (background clear, line in the colour of its text), an arrow key moves the focus
 *             and opens nothing; a bare number field is 7 x its font size wide (plus nothing: border-box). Two refused saves -> one
 *             message "x2" with role alert that still stands after 4 s and goes with its x. Server -> Agent loop leads to
 *             /admin/settings#_agent_loop with that page in the frame, also after a reload; the log opened at one turn (as the Agent loop does) keeps its query; "Back to Game-Admin" leads back
 *   dialog    New character from the list: the focus stands in Name, 12 x Tab never leaves the dialog. Clean: Escape closes it and the
 *             focus is on the button again. A name typed: Escape, the × and a click beside it each ask and take nothing; Escape
 *             on the question closes the question alone; Discard closes both. 0 writes. The page behind does not scroll.
 *             The name refused by the server (answered here): the message lies over the open dialog, its x can be clicked. With the
 *             help panel open the dialog lies over the panel. Generate with LLM (Quests, answered here) while the request runs:
 *             Cancel rests, Escape asks nothing; answered, the dialog closes, and opened again it is empty and nothing asks
 *   poseowner the pose Posing given to the package "party" -> 0 writes, the choice says that it is not active here; another pose
 *             asks; Save -> 1 write (the entry with requires_package), stored; "none" and Save takes the field away again
 *   storyteller a skill's row shows the label and the sentence the skill itself declares (no list in the page), Change Outfit is on in a
 *             fresh world; switched off -> 0 writes; Save -> 1 write, stored
 *   preset    choosing -> 0 writes; "Apply preset now" -> 1 write
 *   face      skin colour correction 40 %, then the source "Front view" -> 0 writes and the slider still says 40 (the source was
 *             stored at once before, and its reload put the slider back); another part of the tab asks; Save -> 1 write
 *             (/model3d/options with both), stored
 *   bodyfrom  "Body from: Sliders" -> 0 writes, Run all rests; Save -> 1 write (/base-body/shape with the source alone), and every Save rests
 *   hairstyle text and mode edited -> 0 writes; Save -> 1 write (/hair/settings with both), stored
 *             afterwards its stored HairDeck hair of other backend settings shows the mark, 0 writes
 *   outfit    hairstyle of the saved outfit chosen -> 0 writes, Apply rests; another outfit asks; Save -> 1 write, stored
 *   pose      the Wardrobe opened for an outfit without a default-pose picture -> 0 writes, "No render yet" with a Generate and no
 *             Auto box; Generate (answered here) -> 1 write ({kinds: [pose]})
 *   piece     "Can be worn open" (on for an outer piece) taken off and the material of a held coat -> 0 writes; a filter asks, "Remove from inventory" names the edits; Save -> 1 write (/outfit-piece with
 *             exactly both), stored, the slots as before; the mode off Own mesh with 7 stored files -> Save asks, "stay stored", Cancel -> 0 writes
 *   garment   left sleeve, trunk, depth in the coat's dialog -> 0 writes, Run all rests, closing asks; Save -> 1 write (/fit-settings
 *             with exactly the three), stored
 *   takefrom  Kai has the coat finished (offer and answer given here): one button with his name -> 0 writes; its click -> 1 write
 *             (/take-from/Kai), the offer goes
 *   sheet     home Tavern and its room Taproom -> 0 writes, "Save (1)"; a slot of the daily rhythm painted too; a setting of a skill -> "Save (2)".
 *             Save with the skill refused -> 2 writes (/home-location with both keys, the skill with exactly the field), the home stored,
 *             the setting still chosen, "Save (1)"; Save again -> 1 write; stored. The rhythm's own edit is still there after both
 *   address   Nora's word for Kai typed and the field left -> 0 writes; another part of the tab asks; Save -> 1 write ({outgoing} alone), stored
 *   clip      of a pair clip loop on, 3 repeats and "manual: done" -> 0 writes; another kind asks; Save -> 2 writes in the order done (the
 *             A file), then {loop, loop_count}; stored; Discard changes rests
 *   item      name on Details, placeable and size on Mesh -> 0 writes, one Save -> 1 write (the item with all three), nothing made; changed
 *             elsewhere, the next Save is refused and Discard shows the item as it is stored now
 * Run on 2026-12-25 against the bundle and pages before the rule (d2ceaea6e): every case fails, all but late and frame
 * at their first count of writes; piece, garment and item against 0f2e92f09: all three fail. room, building, roommodel, boundary and describe against the bundle of
 * 7969d0eaf: all five fail; map and mapforms fail against it as well. Those of 187ef4583 fail late, models (gamma), lora (the scan) and frame.
 */
import assert from 'node:assert/strict'
import { readFileSync, writeFileSync } from 'node:fs'
import { withAdminBrowser } from './admin_browser.mjs'

const prepare = `
from PIL import Image
from app.models import world as w
from app.models.character import add_character_outfit, save_character_profile
from app.core import garment_hair, lora_library
place = w.add_location("Tavern", "", rooms=[{"id": "taproom", "name": "Taproom"}], create_new=True)["id"]
manor = w.add_location("Manor", "", rooms=[{"id": "hall", "name": "Hall", "layout": {"x": 0.0, "y": 0.0, "w": 4.0, "d": 4.0, "level": 0}},
                                           {"id": "attic", "name": "Attic", "layout": {"x": 5.0, "y": 0.0, "w": 3.0, "d": 3.0, "level": 0}}], create_new=True)
w.upsert_location({**w.get_location_by_id(manor["id"]), "map3d": {"boundary": [[-10.0, -10.0], [10.0, -10.0], [10.0, 10.0], [-10.0, 10.0]], "storey_height_m": 3.0}}, sync_world=True)
import json, struct
def box_glb():
    """A box of 2 x 1 x 1 m."""
    points = [(x, y, z) for x in (-1.0, 1.0) for y in (0.0, 1.0) for z in (-0.5, 0.5)]
    faces = [0, 1, 3, 0, 3, 2, 4, 6, 7, 4, 7, 5, 0, 4, 5, 0, 5, 1, 2, 3, 7, 2, 7, 6, 0, 2, 6, 0, 6, 4, 1, 5, 7, 1, 7, 3]
    data = b"".join(struct.pack("<3f", *p) for p in points) + struct.pack("<36H", *faces)
    head = json.dumps({"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}], "buffers": [{"byteLength": len(data)}],
        "bufferViews": [{"buffer": 0, "byteLength": 96}, {"buffer": 0, "byteOffset": 96, "byteLength": 72}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 8, "type": "VEC3", "min": [-1, 0, -0.5], "max": [1, 1, 0.5]},
                      {"bufferView": 1, "componentType": 5123, "count": 36, "type": "SCALAR"}]}).encode()
    head += b" " * (-len(head) % 4)
    return struct.pack("<4sII", b"glTF", 2, 28 + len(head) + len(data)) + struct.pack("<I4s", len(head), b"JSON") + head + struct.pack("<I4s", len(data), b"BIN\\0") + data
from app.core import location_model3d
from app.core.model_store import write_sidecar
models = {}
for room in ("", "hall"):
    gallery = location_model3d._gallery(manor["id"], room); gallery.dir.mkdir(parents=True, exist_ok=True)
    path = gallery.new_path(); path.write_bytes(box_glb())
    write_sidecar(path, {"format": "glb", "tier": "full"}); gallery.select(path.name, "full"); models[room or "building"] = path.name
from app.core import props
from app.core.model_surface import _source_of
from app.core.model_water import water_path
prop = props.create_prop(name="Basin")["id"]
props.add_variant(prop)
for i, areas in enumerate(([{"id": "glass_1", "kind": "glass", "size_m": [1, 1], "normal": [0, 0, 1], "source": "manual", "faces": 2}], [])):
    gallery = props.model_gallery(prop, i); path = gallery.new_path(); path.write_bytes(box_glb())
    write_sidecar(path, {"format": "glb", "tier": "full", "areas": areas}); gallery.select(path.name, "full")
    water_path(path).write_text(json.dumps({"version": 1, "source": _source_of(path), "rotation": {"x": 0, "y": 0, "z": 0},
        "detected_at": "2026-01-01T00:00:00", "target_m": 2, "measure": "xyz", "box_min": [-1, 0, -0.5], "box_max": [1, 1, 0.5],
        "extent_snapped": [2, 1, 1], "regions": [{"id": "r1", "kind": "basin", "confidence": "sure", "enabled": True, "holes": [],
        "level": 0.5, "bed": 0.0, "outline": [[-0.8, -0.4], [0.8, -0.4], [0.8, 0.4], [-0.8, 0.4]], "area_m2": 1.28, "depth_m": 0.5,
        "look": {"preset": "pool", "tint": "#3aa7c4", "clarity": 0.75}}]}))
import io
def big_png(colour):
    out = io.BytesIO(); Image.new("RGB", (1024, 1024), colour).save(out, "PNG"); return out.getvalue()
pictured = {}
for name, colour in (("Stool", (200, 90, 60)), ("Lamp", (90, 200, 60)), ("Shelf", (60, 90, 200))):
    pictured[name] = props.create_prop(name=name)["id"]; props.save_source_image(pictured[name], big_png(colour))
folder = w.get_gallery_dir(place); folder.mkdir(parents=True)
for i, name in enumerate(("a.png", "b.png")):
    Image.new("RGB", (32, 32), (90 + 60 * i, 90, 60)).save(folder / name)
    w.set_gallery_image_type(place, name, "day")
for name in ("Kai", "Mira"):
    save_character_profile(name, {"name": name}, create_new=True)
save_character_profile("Nora", {"name": "Nora", "template": "human-roleplay", "age": "30", "gender": "female"}, create_new=True)
bun = garment_hair._mint_hairstyle("Nora", "head", "a bun", "body")["id"]
# Bun's hair made with other settings of HairDeck than today's (another fingerprint, the same inputs).
from app.core import garment_store
deck = garment_store.hairdeck_dir("Nora", bun, "a" * 12); deck.mkdir(parents=True)
for end in ("_nohead", ""):
    (deck / f"hair_seed42{end}.glb").write_bytes(box_glb())
garment_store.write_record(deck / garment_store.HAIRDECK_RECORD, {"accepted": True, "attempt": 1, "seed": 42, "seeds": [42],
    "created_at": "2026-01-01T00:00:00+00:00", "made_from": garment_store.hair_made_from("Nora", bun, "hairdeck")})
from app.models import inventory
coat = inventory.add_item("Coat", category="outfit_piece", outfit_piece={"slots": ["outer"], "mesh_mode": "own_mesh"})["id"]
inventory.add_to_inventory("Nora", coat)
work, leisure = (add_character_outfit("Nora", {"name": name, "pieces": []}) for name in ("Work", "Leisure"))
mug = inventory.add_item("Mug")["id"]
inventory.add_item_to_room(place, "taproom", mug)
lora_library.add_manual_entry("old-name")
from app.core import pose_catalog
pose_catalog.replace_world_entries("pose", {"posing": {"prompt": "posing", "animation": "idle", "group": "stand"}})
from app.models.relationship import set_address
set_address("Nora", "Kai", "Sir")
pool = str(water_path(props.model_path(prop, variant=1)))
import shutil
from pathlib import Path
shipped = Path(paths.__file__).resolve().parents[2] / "shared/models/clips"
for name in ("greeting-hug__a.fbx", "greeting-hug__b.fbx", "greeting-hug.json", "idle.fbx", "idle.json"):
    shutil.copy(shipped / name, paths.get_animation_clips_dir() / name)
ready = {"place": place, "mug": mug, "manor": manor["id"], "models": models, "prop": prop, "pictured": pictured, "pool": pool, "bun": bun, "coat": coat, "work": work, "leisure": leisure}
`
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNsaGj4DwAFhAKAjM1mJgAAAABJRU5ErkJggg==', 'base64')

/** POSTs that only ask for something. */
const ASKING = /^\/events|^\/play\/scene-preview$|^\/world\/props\/[^/]+\/validate$/

let failed = 0
await withAdminBrowser({ name: 'admin-saving', shots: process.argv[2], prepare }, async ({ page, base, ready, shot, step, expectErrors }) => {
  page.setDefaultTimeout(8000)
  let writes = []
  page.on('request', r => {
    const { pathname } = new URL(r.url())
    if (r.method() !== 'GET' && !ASKING.test(pathname)) writes.push([pathname, r.postDataJSON()])
  })
  const json = async path => (await page.request.get(base + path)).json()
  const settle = () => page.waitForTimeout(500)
  const open = async name => {
    await page.goto(base + '/game-admin')
    await page.locator('.ga-tabs button, [role="tablist"].ga-tabs [role="tab"]').filter({ hasText: new RegExp('^' + name + '$') }).first().click()
    await settle()
    writes = []
  }
  const saveButton = () => page.getByRole('button', { name: /^Save( \(\d+\))?$/ })
  /** One case; the next one starts from a fresh page. */
  const run = async (name, check) => {
    if (process.env.CASES && !process.env.CASES.split(',').includes(name)) return
    try { await check(); step(name) } catch (e) { failed += 1; console.log('  FAIL', name + ':', String(e.message).split('\n').slice(0, 12).join(' ')) }
  }

  const kinds = [
    { kind: 'road', name: 'Road', description: 'cobbles', material: null, versions: [{ filename: 'road.png', size_m: 4, active: true, url: '/stub/road.png' }] },
    { kind: 'lake', name: 'Lake', description: '', material: { class: 'water', tint: '#3f7fb8' }, versions: [] },
  ]
  let refuseSize = true
  await page.route(url => url.pathname.startsWith('/stub/'), route => route.fulfill({ contentType: 'image/png', body: PNG }))
  await page.route(url => url.pathname.startsWith('/world/surface-textures'), async route => {
    const request = route.request(), path = new URL(request.url()).pathname
    if (request.method() === 'GET') return route.fulfill({ json: { textures: kinds, backends: [{ name: 'Fake', prompt_style: '', prompt_negative: '' }], blends: {} } })
    const body = request.postDataJSON()
    if (path.endsWith('/size')) {
      if (refuseSize) return route.fulfill({ status: 400, json: { detail: 'bad size' } })
      kinds[0].versions = [{ ...kinds[0].versions[0], size_m: body.size_m }]
    } else Object.assign(kinds[0], body)
    return route.fulfill({ json: { status: 'ok' } })
  })
  await run('surface', async () => {
    await open('Surface textures')
    await page.locator('.ga-list-row').filter({ hasText: 'Road' }).first().click()
    const name = page.getByPlaceholder('road', { exact: true })
    await name.fill('Main road')
    await page.locator('select').filter({ hasText: 'gloss' }).or(page.locator('select:has(option[value="gloss"])')).first().selectOption('gloss')
    const size = page.locator('.ga-tex-card input[type=number]').first()
    await size.fill('6')
    await size.press('Tab')
    await settle()
    await shot('surface')
    assert.deepEqual(writes, [])
    await page.locator('.ga-list-row').filter({ hasText: 'Lake' }).first().click()
    await page.getByText('Discard unsaved changes?').waitFor()
    await page.getByRole('button', { name: 'Cancel' }).last().click()
    assert.equal(await name.inputValue(), 'Main road')
    await saveButton().first().click()
    await settle()
    const [meta, sent] = writes
    assert.equal(writes.length, 2)
    assert.deepEqual([meta[0], Object.keys(meta[1]).sort(), meta[1].name, meta[1].material.class],
      ['/world/surface-textures/road/meta', ['material', 'name'], 'Main road', 'gloss'])
    assert.deepEqual(sent, ['/world/surface-textures/road/size', { size_m: 6, file: 'road.png' }])
    assert.equal(await size.inputValue(), '6')
    writes = []
    refuseSize = false
    await saveButton().first().click()
    await settle()
    assert.deepEqual(writes, [['/world/surface-textures/road/size', { size_m: 6, file: 'road.png' }]])
    assert.equal(await page.getByText('Unsaved changes').count(), 0)
  })

  await run('late', async () => {
    await open('Surface textures')
    let answer
    await page.route(url => url.pathname === '/world/surface-textures/generate', async route => {
      await new Promise(done => { answer = done })
      await route.fulfill({ json: { status: 'started', kind: 'lake' } })
    })
    const send = async () => {
      await page.getByRole('button', { name: /New$/ }).first().click()
      await page.getByPlaceholder('e.g. Dark stone').fill('Lake')
      await page.getByRole('button', { name: 'Generate', exact: true }).click()
      await settle()
    }
    const name = page.getByPlaceholder('road', { exact: true })
    await send()
    await page.locator('.ga-list-row').filter({ hasText: /road/i }).first().click()
    await page.getByRole('button', { name: 'Discard', exact: true }).last().click()
    const before = await name.inputValue()
    await name.fill('Edited')
    answer()
    await settle()
    assert.equal(await name.inputValue(), 'Edited')
    await name.fill(before)
    await send()
    answer()
    await page.getByPlaceholder('lake', { exact: true }).waitFor()
  })

  await run('gallery', async () => {
    await open('Locations')
    await page.locator('.ga-list-row').filter({ hasText: 'Tavern' }).first().click()
    await page.getByRole('tab', { name: '2D world', exact: true }).click()
    const cards = page.locator('.ga-gallery-card')
    await cards.nth(1).waitFor()
    const card = file => cards.filter({ has: page.locator('img[alt="' + file + '"]') })
    await card('a.png').locator('select').nth(0).selectOption('night')
    await settle()
    assert.deepEqual(writes, [])
    await card('b.png').locator('select').nth(1).selectOption('taproom')
    await settle()
    assert.deepEqual([writes, await cards.count()], [[], 2])
    await shot('gallery')
    await page.getByRole('tab', { name: '3D world', exact: true }).click()
    await page.getByText('Discard unsaved changes?').waitFor()
    await page.getByRole('button', { name: 'Cancel' }).last().click()
    const stored = () => json('/world/locations/' + ready.place + '/gallery')
    await page.route(url => url.pathname.endsWith('/gallery/b.png/room'), route => route.fulfill({ status: 400, json: { detail: 'no' } }), { times: 1 })
    await page.getByRole('button', { name: 'Save (2)' }).click()
    await page.getByRole('button', { name: 'Save (1)' }).waitFor()
    await settle()
    const part = await stored()
    assert.deepEqual([writes.length, part.image_types['a.png'], part.image_rooms['b.png'] || '', await card('b.png').locator('select').nth(1).inputValue()],
      [2, 'night', '', 'taproom'])
    writes = []
    await page.getByRole('button', { name: 'Save (1)' }).click()
    await page.waitForFunction(() => document.querySelectorAll('.ga-gallery-card').length === 1)
    assert.deepEqual(writes, [['/world/locations/' + ready.place + '/gallery/b.png/room', { room: 'taproom' }]])
    const now = await stored()
    assert.deepEqual([now.image_types['a.png'], now.image_types['b.png'], now.image_rooms['b.png']], ['night', 'day', 'taproom'])
  })

  const asksAndStay = async () => {
    await page.getByText('Discard unsaved changes?').waitFor()
    await page.getByRole('button', { name: 'Cancel' }).last().click()
  }

  const placeOf = async id => {
    const all = await json('/world/locations')
    return (all.locations || all).find(l => l.id === id)
  }
  let roomName = 'Taproom'  // what the case "room" has made of it when it ran before
  await run('room', async () => {
    await open('Locations')
    await page.locator('.ga-list-row').filter({ hasText: 'Tavern' }).first().click()
    await page.locator('.ga-list-row-nested').filter({ hasText: 'Taproom' }).first().click()
    await page.getByText('Items in this room').waitFor()
    await settle()
    writes = []
    await page.locator('input.ga-input').evaluateAll(all => all.find(i => i.value === 'Taproom').setAttribute('data-probe', ''))
    await page.locator('[data-probe]').fill('Bar')
    const mug = page.locator('.ga-room-mini-list li').filter({ hasText: 'Mug' })
    await mug.locator('input[type=checkbox]').check()
    await mug.locator('input[type=number]').fill('40')
    await mug.locator('input[type=number]').press('Tab')
    await settle()
    await shot('room')
    assert.deepEqual(writes, [])
    const item = '/inventory/rooms/' + ready.place + '/taproom/' + ready.mug
    await page.route(url => url.pathname === item, route => route.fulfill({ status: 400, json: { detail: 'no' } }), { times: 1 })
    await saveButton().first().click()
    roomName = 'Bar'
    await settle()
    const [place, sent] = writes
    assert.deepEqual([writes.length, place[0], place[1].rooms.find(r => r.id === 'taproom').name, JSON.stringify(place[1]).includes('hidden:'), sent],
      [2, '/world/locations/' + ready.place, 'Bar', false, [item, { hidden: true, discovery_difficulty: 40 }]])
    assert.deepEqual([await mug.locator('input[type=number]').inputValue(), await page.getByText('Unsaved changes').count() > 0], ['40', true])
    writes = []
    await saveButton().first().click()
    await settle()
    assert.deepEqual(writes, [[item, { hidden: true, discovery_difficulty: 40 }]])
    const { items } = await json('/inventory/rooms/' + ready.place + '/taproom')
    assert.deepEqual(items.map(i => [i.hidden, i.discovery_difficulty]), [[true, 40]])
    assert.equal(await page.getByText('Unsaved changes').count(), 0)
  })

  const openManor = async tab => {
    await open('Locations')
    await page.locator('.ga-list-row').filter({ hasText: 'Manor' }).first().click()
    await page.getByRole('tab', { name: tab, exact: true }).click()
    await settle()
    writes = []
  }
  const fields = page.locator('.ga-model-placement'), field = label => fields.locator('label').filter({ hasText: label }).locator('input')
  const status = async room => (await json('/world/locations/' + ready.manor + room + '/model3d/status')).models[0]
  const previews = []
  page.on('request', r => { if (r.url().endsWith('/play/scene-preview')) previews.push(r.postDataJSON().model_placements) })
  await run('building', async () => {
    await openManor('3D world')
    await fields.getByRole('button', { name: '↻ Y' }).click()
    await field('Model width (m)').fill('12')
    await field('Shift X (m)').fill('2')
    await field('Shift X (m)').press('Tab')
    await page.waitForTimeout(900)
    await shot('building')
    const changes = { rotation: { x: 0, y: 90, z: 0 }, width_m: 12, offset_x: 2 }
    assert.deepEqual([writes, previews.at(-1)], [[], { '': changes }])
    await page.getByRole('tab', { name: '2D world', exact: true }).click()
    await asksAndStay()
    await fields.getByRole('button', { name: 'Save', exact: true }).click()
    await settle()
    assert.deepEqual(writes, [['/world/locations/' + ready.manor + '/model3d/placement', { ...changes, file: ready.models.building }]])
    const now = await status('')
    assert.deepEqual([now.rotation, now.width_m, now.offset_x], [changes.rotation, 12, 2])
    assert.equal(await page.getByText('Unsaved changes').count(), 0)
  })

  await run('roommodel', async () => {
    const look = { preset: 'pool', tint: '#3aa7c4', clarity: 0.75 }
    const water = { detected_at: 'now', target_m: 4, measure: 'xz', box_min: [-1, -0.5, -0.5], box_max: [1, 0.5, 0.5], extent_snapped: [2, 1, 1],
      regions: [{ id: 'w1', kind: 'painted', confidence: 'sure', enabled: true, look, level: 0.5, bed: 0.1, depth_m: 0.8, area_m2: 1, outline: [[-0.5, -0.3], [0.5, -0.3], [0.5, 0.3]], holes: [] }] }
    await page.route(url => url.pathname.endsWith('/model3d/water'), route => {
      if (route.request().method() === 'PATCH') water.regions[0].look = route.request().postDataJSON().regions[0].look
      return route.fulfill({ json: { status: 'valid', water, looks: { pool: { tint: '#3aa7c4', clarity: 0.75 }, lake: { tint: '#2d6a86', clarity: 0.5 } } } })
    })
    await openManor('Floor plan')
    await page.locator('.ga-plan-status').getByRole('button', { name: 'Hall' }).click()
    await fields.waitFor()
    await fields.getByRole('button', { name: '↻ Y' }).click()
    await field('Room width (m)').fill('7')
    await field('Walkable floor (m)').fill('0.3')
    await field('Walkable floor (m)').press('Tab')
    await settle()
    await shot('roommodel')
    assert.deepEqual(writes, [])
    assert.equal(await page.getByRole('button', { name: 'Bake surface' }).isDisabled(), true)
    await page.locator('.ga-plan-status').getByRole('button', { name: 'Attic' }).click()
    const bar = page.locator('.ga-inline-toolbar').filter({ hasText: 'Hall' })
    await bar.waitFor()
    await shot('roommodel-bar')
    await bar.getByRole('button', { name: 'Save (Blender run)', exact: true }).click()
    await settle()
    const path = '/world/locations/' + ready.manor + '/rooms/hall/model3d/'
    assert.deepEqual(writes, [[path + 'placement', { rotation: { x: 0, y: 90, z: 0 }, width_m: 7, walk_y: 0.3, file: ready.models.hall }]])
    const now = await status('/rooms/hall')
    assert.deepEqual([now.rotation, now.width_m, now.walk_y], [{ x: 0, y: 90, z: 0 }, 7, 0.3])
    assert.equal(await bar.count(), 0)
    await page.locator('.ga-plan-status').getByRole('button', { name: 'Hall' }).click()
    await page.locator('summary').filter({ hasText: 'Water' }).click()
    writes = []
    await page.locator('select:has(option[value="lake"])').selectOption('lake')
    await settle()
    await shot('water')
    assert.deepEqual([writes, await fields.getByRole('button', { name: '↻ Y' }).isDisabled()], [[], true])
    await fields.getByRole('button', { name: 'Save', exact: true }).click()
    await settle()
    assert.deepEqual(writes, [[path + 'water', { regions: [{ id: 'w1', look: { preset: 'lake', tint: '#2d6a86', clarity: 0.5 } }] }]])
    assert.equal(await fields.getByText('Unsaved changes').count(), 0)
    await page.route(url => url.pathname.endsWith('/model3d/placement'), route => route.fulfill({ status: 400, json: { detail: 'no' } }), { times: 1 })
    writes = []
    await page.locator('select:has(option[value="lake"])').selectOption('pool')
    await field('Walkable floor (m)').fill('0.4')
    await fields.getByRole('button', { name: 'Save', exact: true }).click()
    await settle()
    assert.deepEqual([writes.map(w => w[0]), water.regions[0].look.preset, await field('Walkable floor (m)').inputValue()],
      [[path + 'water', path + 'placement'], 'pool', '0.4'])
    writes = []
    await fields.getByRole('button', { name: 'Save', exact: true }).click()
    await settle()
    assert.deepEqual([writes, (await status('/rooms/hall')).walk_y], [[[path + 'placement', { walk_y: 0.4, file: ready.models.hall }]], 0.4])
    assert.equal(await fields.getByText('Unsaved changes').count(), 0)
  })

  await run('prop', async () => {
    const url = '/world/props/' + ready.prop
    const variants = async () => (await json(url + '/variants')).variants
    const [one, two] = await variants()
    await open('Props')
    await page.locator('.ga-list-row').filter({ hasText: 'Basin' }).first().click()
    const area = id => page.locator('#prop-tab-' + id).click()
    const pick = n => page.locator('.prop-variant-buttons button').nth(n).click()
    const bar = page.locator('.prop-workspace-save'), save = bar.getByRole('button', { name: /^Save/ })
    const canvas = page.locator('.prop-workspace-preview canvas').first()
    await area('assets')
    await canvas.waitFor()
    await page.waitForTimeout(2500)
    const before = await canvas.screenshot()
    assert.equal(await save.isDisabled(), true)
    await page.getByRole('button', { name: '↻ Y' }).click()
    await page.waitForTimeout(1000)
    assert.equal(await page.getByLabel('Rotation Y').inputValue(), '90')
    assert.equal(before.equals(await canvas.screenshot()), false, 'the viewer did not turn')
    await shot('prop-turned')
    await area('appearance')
    const level = page.locator('input[type=number][aria-label="r1: Water level (cm)"]'), look = page.locator('select:has(option[value="lake"])')
    assert.equal(await level.isDisabled(), true)
    await page.locator('select:has(option[value="mirror"])').selectOption('mirror')
    await area('overview')
    await page.getByRole('button', { name: /Active$/ }).click()
    await pick(1)
    assert.equal(await page.getByRole('button', { name: /Active$/ }).isDisabled(), true)
    await area('appearance')
    await level.fill('70')
    await look.selectOption('lake')
    await settle()
    await shot('prop')
    assert.deepEqual([writes, await save.innerText(), await level.inputValue()], [[], 'Save (Blender run)', '70'])
    await page.locator('.ga-tabs button, [role="tablist"].ga-tabs [role="tab"]').filter({ hasText: /^Items$/ }).first().click()
    await page.getByText('This tab holds changes that were never saved').waitFor()
    await page.getByRole('button', { name: 'Stay' }).click()
    await save.click()
    await page.getByText('the walking surface is baked again').first().waitFor()
    await settle()
    const [[path, sent]] = writes
    assert.deepEqual([writes.length, path, Object.keys(sent).sort(), sent.variants], [1, url + '/bulk', ['base_revision', 'variants'], {
      [one.uid]: { rotation: { x: 0, y: 90, z: 0 }, area_defaults: { glass_1: { preset: 'mirror' } }, active: false },
      [two.uid]: { water: [{ id: 'r1', level: 0.7, look: { preset: 'lake', tint: '#2d6a86', clarity: 0.5 } }] } }])
    const now = await variants()
    assert.deepEqual([now[0].rotation.y, now[0].active, now[0].area_defaults.glass_1.preset, now[1].water[0].level, now[1].water[0].look.preset],
      [90, false, 'mirror', 0.7, 'lake'])
    assert.equal(await save.isDisabled(), true)
    await level.focus()
    await level.blur()
    await page.locator('input[type=range][aria-label="r1: Water level (cm)"]').focus()
    await look.focus()
    assert.equal(await save.isDisabled(), true)
    await level.fill('60')
    const other = await page.request.patch(base + url + '/variants/1/water', { data: { regions: [{ id: 'r1', enabled: false }] } })
    assert.equal(other.status(), 200)
    await save.click()
    await page.getByText('Draft is retained').waitFor()
    await page.waitForTimeout(1000)
    assert.deepEqual([await level.inputValue(), await page.locator('label').filter({ hasText: 'r1 ·' }).locator('input').isChecked()], ['60', false])
    assert.equal((await variants())[1].water[0].level, 0.7)
    await bar.getByRole('button', { name: 'Save (1)' }).click()
    await settle()
    assert.deepEqual((await variants())[1].water[0].level, 0.6)
    await pick(0)
    await area('assets')
    await page.getByLabel('Rotation Y').fill('45')
    await bar.getByRole('button', { name: 'Discard changes' }).click()
    await page.getByRole('button', { name: 'Discard', exact: true }).last().click()
    assert.deepEqual([await page.getByLabel('Rotation Y').inputValue(), await save.isDisabled()], ['90', true])
  })

  await run('propwater', async () => {
    const stored = JSON.parse(readFileSync(ready.pool, 'utf8'))
    const publish = change => writeFileSync(ready.pool, JSON.stringify({ ...stored, ...change }))
    publish({ source: { ...stored.source, size: 1 } })
    await open('Props')
    await page.locator('.ga-list-row').filter({ hasText: 'Basin' }).first().click()
    const area = id => page.locator('#prop-tab-' + id).click()
    const bar = page.locator('.prop-workspace-save'), name = page.getByLabel('Name', { exact: true })
    await page.locator('.prop-variant-buttons button').nth(1).click()
    await area('overview')
    await name.fill('Basin with water')
    await area('appearance')
    await page.getByText('Water is stale').waitFor()
    publish({ detected_at: '2026-01-02T00:00:00' })
    await page.getByText('Water detected').waitFor({ timeout: 15000 })
    await settle()
    assert.deepEqual([writes, await bar.getByRole('button', { name: /^Save/ }).innerText()], [[], 'Save (1)'])
    await page.locator('input[type=number][aria-label="r1: Water level (cm)"]').fill('40')
    await settle()
    assert.equal(await bar.getByRole('button', { name: /^Save/ }).innerText(), 'Save (2)')
    // Turned elsewhere meanwhile: the list is empty until the water is found again, and no edit is dropped for that.
    publish({ source: { ...stored.source, size: 1 } })
    await bar.getByRole('button', { name: 'Save (2)' }).click()
    await settle()
    assert.deepEqual([await bar.getByRole('button', { name: /^Save/ }).innerText(), await page.getByText('no longer found on the model').count()], ['Save (2)', 0])
    publish({ detected_at: '2026-01-03T00:00:00', regions: [{ ...stored.regions[0], id: 'r7' }] })
    await bar.getByRole('button', { name: 'Save (2)' }).click()
    await page.getByRole('alert').getByText('no longer found on the model').first().waitFor()
    await settle()
    await shot('propwater')
    await page.locator('input[type=number][aria-label="r7: Water level (cm)"]').waitFor()
    await area('overview')
    assert.deepEqual([await name.inputValue(), await bar.getByRole('button', { name: /^Save/ }).innerText()], ['Basin with water', 'Save (1)'])
    await bar.getByRole('button', { name: 'Save (1)' }).click()
    await settle()
    const now = await json('/world/props/' + ready.prop + '/variants')
    assert.deepEqual([(await json('/world/props')).props.find(p => p.id === ready.prop).name, now.variants[1].water[0].id], ['Basin with water', 'r7'])
  })

  await run('pictures', async () => {
    const stool = ready.pictured.Stool, asked = { list: 0, status: 0 }, loaded = []
    let running = true
    const says = () => (running ? { pending: [stool], generating_variants: { [stool]: [0] }, stamps: { [stool]: '1' } } : { pending: [], generating_variants: {}, stamps: {} })
    const list = url => url.pathname === '/world/props', status = url => url.pathname === '/world/prop-status'
    await page.route(list, async route => { asked.list += 1; const got = await route.fetch(); await route.fulfill({ response: got, json: { ...await got.json(), ...says() } }) })
    await page.route(status, route => { asked.status += 1; return route.fulfill({ json: says() }) })
    const watch = r => { if (/\/source$/.test(new URL(r.url()).pathname) && r.method() === 'GET') loaded.push(r.url().slice(base.length)) }
    page.on('request', watch)
    try {
      await open('Props')
      const row = name => page.locator('.ga-list-row').filter({ hasText: name }).locator('img')
      const names = ['Stool', 'Lamp', 'Shelf']
      const look = () => Promise.all(names.map(name => row(name).evaluate(img => [img.getAttribute('src'), img.loading, img.naturalWidth])))
      await page.waitForFunction(() => [...document.querySelectorAll('img.ga-list-thumb')].filter(img => img.naturalWidth).length === 3)
      const first = await look()
      await shot('pictures')
      first.forEach(([src, loading, width], i) => {
        assert.match(src, new RegExp('^/thumbs/assets/props/' + ready.pictured[names[i]] + '/source\\?w=96&v=[0-9a-f]+$'))
        assert.deepEqual([loading, width], ['lazy', 96])
      })
      assert.deepEqual([...new Set(loaded)].sort(), first.map(one => one[0]).sort())
      const lists = asked.list, stati = asked.status
      await page.waitForTimeout(7000)
      assert.deepEqual([asked.list - lists, asked.status - stati >= 2], [0, true])
      loaded.length = 0
      const sent = await page.request.post(base + '/world/props/' + stool + '/variants/0/source', { multipart: { file: { name: 'new.png', mimeType: 'image/png', buffer: await (await page.request.get(base + '/assets/props/' + ready.pictured.Lamp + '/source')).body() } } })
      assert.equal(sent.status(), 200, await sent.text())
      running = false
      await page.waitForFunction(old => document.querySelector('img.ga-list-thumb[src^="' + old.split('?')[0] + '"]')?.getAttribute('src') !== old, first[0][0])
      await settle()
      const second = await look(), other = names.filter((_, i) => second[i][0] !== first[i][0])
      assert.deepEqual([other, asked.list - lists, loaded], [['Stool'], 1, [second[0][0]]])
      const done = asked.status
      await page.waitForTimeout(4000)
      assert.deepEqual([asked.status, asked.list - lists, writes], [done, 1, []])
    } finally { page.off('request', watch); await page.unroute(list); await page.unroute(status) }
  })

  const openNora = async tab => {
    await open('Characters')
    await page.locator('.ga-list-row').filter({ hasText: 'Nora' }).first().click()
    await page.getByRole('tab', { name: tab, exact: true }).first().click()
    await settle()
    writes = []
  }

  await run('rest', async () => {
    const drawn = async (n = 0) => Number(await page.locator('[data-frames]').nth(n).getAttribute('data-frames'))
    const during = async (ms, n = 0) => { const before = await drawn(n); await page.waitForTimeout(ms); return await drawn(n) - before }
    await open('Props')
    await page.locator('.ga-list-row').filter({ hasText: 'Basin' }).first().click()
    await page.locator('#prop-tab-assets').click()
    const canvas = page.locator('.prop-workspace-preview canvas').first()
    await canvas.waitFor()
    await page.waitForTimeout(3000)
    assert.deepEqual([await during(1500), await drawn() > 0], [0, true], 'a still model is drawn on and on')
    await shot('rest-still')
    const box = await canvas.boundingBox(), mid = [box.x + box.width / 2, box.y + box.height / 2]
    let before = await drawn()
    await page.mouse.move(...mid)
    await page.mouse.down()
    await page.mouse.move(mid[0] + 60, mid[1] + 10, { steps: 5 })
    await page.mouse.up()
    assert.ok(await drawn() > before, 'the drag drew nothing')
    await page.waitForTimeout(2500)
    await shot('rest-dragged')
    assert.equal(await during(1500), 0, 'no rest after the drag')
    before = await drawn()
    await canvas.dblclick()
    await page.waitForTimeout(2500)
    assert.ok(await drawn() - before > 3, 'the turn back to upright stopped')
    assert.equal(await during(1500), 0, 'no rest after the turn back')
    before = await drawn()
    await page.getByRole('button', { name: '↻ Y' }).click()
    await page.waitForTimeout(1000)
    assert.ok(await drawn() > before, 'the setting drew nothing')

    await open('Surface textures')
    await page.locator('.ga-list-row').filter({ hasText: 'Road' }).first().click()
    await page.locator('[data-frames]').first().waitFor()
    await page.waitForTimeout(1500)
    assert.equal(await during(1000), 0, 'a still surface is drawn on and on')
    await page.locator('.ga-list-row').filter({ hasText: 'Lake' }).first().click()
    await page.waitForTimeout(1500)
    assert.ok(await during(1000) > 3, 'the water stands still')
    await shot('rest-lake')
  })

  await run('requests', async () => {
    let asked = []
    page.on('request', r => { if (r.method() === 'GET') asked.push(new URL(r.url())) })
    const times = path => asked.filter(url => url.pathname === path).length
    const models = () => asked.filter(url => /^\/characters\/[^/]+\/model3d$/.test(url.pathname)).length
    // From another tab: the first connection of the push stream re-reads every badge once per page load.
    await open('Items')
    await page.waitForTimeout(1500)
    asked = []
    await page.locator('.ga-tabs').getByText('Characters', { exact: true }).click()
    await page.waitForTimeout(2000)
    const rows = ['/characters/open-steps', '/npc/list', '/characters/hairstyle-cleanup', '/assets/animation-clips', '/assets/animation-sets']
    assert.deepEqual([rows.map(times), models()], [[1, 1, 0, 0, 1], 0])
    assert.deepEqual(asked.filter(url => url.pathname === '/world/locations').map(url => url.search), ['?view=names'])
    await page.getByRole('button', { name: 'Clean up hairstyles' }).click()
    await page.getByText('No hairstyles to clean up.').waitFor()
    assert.equal(times('/characters/hairstyle-cleanup'), 1)
    await openNora('General')
    await page.waitForTimeout(1000)
    assert.equal(models(), 0)
    assert.equal((await json('/characters/Nora/config')).animation_set_derived, 'female')

    await open('Poses')
    await page.getByRole('tab', { name: 'Library', exact: true }).first().click()
    asked = []
    await page.locator('[data-kind="greeting-hug"]').click()
    await page.waitForTimeout(2500)
    await shot('requests-poses')
    // Playing it draws on and on; paused it swings out for 3 s and rests; played again it goes on.
    const frames = async ms => { const n = async () => Number(await page.locator('[data-frames]').first().getAttribute('data-frames')); const before = await n(); await page.waitForTimeout(ms); return await n() - before }
    assert.ok(await frames(1000) > 3, 'the playing preview stands still')
    await page.getByRole('button', { name: '⏸ Pause' }).click()
    await page.waitForTimeout(6000)
    assert.equal(await frames(1500), 0, 'the paused preview is drawn on and on')
    await page.getByRole('button', { name: '▶ Play' }).click()
    assert.ok(await frames(1000) > 3, 'played again it stands still')
    const preview = () => [times('/characters/built-models'), times('/assets/props'), models()]
    assert.deepEqual(preview(), [1, 1, 0])

    const { locations } = await json('/world/locations?view=names'), tavern = locations.find(l => l.id === ready.place)
    assert.deepEqual([tavern.name, Object.keys(tavern).sort(), tavern.rooms.find(r => r.id === 'taproom')],
      ['Tavern', ['id', 'name', 'rooms'], { id: 'taproom', name: roomName }])
    assert.deepEqual((await json('/assets/animation-sets')).sets, (await json('/assets/animation-clips')).sets)
    const built = (await json('/characters/built-models')).characters
    assert.deepEqual([built.map(c => c.name), built.some(c => c.built)], [['Kai', 'Mira', 'Nora'], false])
  })

  await run('stale', async () => {
    let loads = 0
    expectErrors(/WardrobeTab-/)
    page.on('load', () => { loads += 1 })
    await page.route(url => /\/assets\/WardrobeTab-[^/]+\.js$/.test(url.pathname), route => route.fulfill({ status: 404, body: '' }))
    const note = page.getByText('This part of the page could not be loaded.'), tab = name => page.getByRole('tab', { name, exact: true })
    await openNora('General')
    const field = page.locator('.ga-twocol-right input[type=text]:enabled').first()
    await field.fill('Edited')
    await field.blur()
    await settle()
    loads = 0
    await tab('Wardrobe').click()
    await note.waitFor()
    await shot('stale-note')
    assert.deepEqual([loads, await page.getByRole('button', { name: 'Reload page' }).count()], [0, 1])
    await tab('General').click()
    await settle()
    assert.deepEqual([await field.inputValue(), await note.count()], ['Edited', 0])
    await openNora('General')
    loads = 0
    await tab('Wardrobe').click()
    await page.waitForTimeout(2500)
    assert.equal(loads, 1, 'nothing unsaved: the page reloads itself')
    await page.locator('.ga-list-row').filter({ hasText: 'Nora' }).first().click()
    await tab('Wardrobe').click()
    await note.waitFor()
    await page.waitForTimeout(1000)
    assert.equal(loads, 1, 'and does it once')
    await page.unrouteAll()
    const cache = async path => (await page.request.get(base + path)).headers()['cache-control']
    const file = /assets\/[^"]+\.js/.exec(readFileSync(new URL('../static/game_admin/index.html', import.meta.url), 'utf8'))[0]
    assert.deepEqual([await cache('/static/game_admin/' + file), await cache('/static/admin/settings.js')], ['public, max-age=31536000, immutable', undefined])
  })

  await run('mapview', async () => {
    await open('Map')
    await page.locator('.ga-map-main svg').first().waitFor()
    await page.waitForTimeout(1500)
    const start = Number((await page.locator('[data-view]').getAttribute('data-view')).split(',')[2])
    const [draws, factor] = await page.evaluate(async () => {
      const svg = document.querySelector('.ga-map-main svg'), r = svg.getBoundingClientRect()
      const bar = () => [...svg.querySelectorAll('text')].map(e => e.textContent).join('|')
      let draws = 0
      const watch = new MutationObserver(() => { draws += 1 })
      watch.observe(svg, { childList: true, subtree: true, attributes: true, characterData: true })
      const before = bar()
      for (let i = 0; i < 20; i++) {
        svg.dispatchEvent(new WheelEvent('wheel', { deltaY: 100, clientX: r.x + r.width / 2, clientY: r.y + r.height / 2, bubbles: true, cancelable: true }))
        await new Promise(done => { const c = new MessageChannel(); c.port1.onmessage = done; c.port2.postMessage(0) })
      }
      await new Promise(done => setTimeout(done, 300))
      watch.disconnect()
      return [draws, before !== bar()]
    })
    assert.ok(draws >= 1 && draws <= 3, 'drawn ' + draws + ' times')
    assert.equal(factor, true)
    // Events that fall between the frames and the renders they cause: no step is lost, in or out, nor the end of a drag.
    const view = () => page.locator('[data-view]').getAttribute('data-view').then(text => text.split(',').map(Number))
    const near = (got, want, what) => assert.ok(Math.abs(got / want - 1) < 1e-9, what + ': ' + got + ' instead of ' + want)
    const clamp = zoom => Math.min(40, Math.max(0.05, zoom))
    const wheel = deltaY => page.evaluate(async deltaY => {
      const svg = document.querySelector('.ga-map-main svg'), r = svg.getBoundingClientRect()
      for (let i = 0; i < 20; i++) {
        svg.dispatchEvent(new WheelEvent('wheel', { deltaY, clientX: r.x + r.width / 2, clientY: r.y + r.height / 2, bubbles: true, cancelable: true }))
        await new Promise(done => setTimeout(done, 5))
      }
      await new Promise(done => setTimeout(done, 300))
    }, deltaY)
    const steps = (from, factor) => { let zoom = from; for (let i = 0; i < 20; i++) zoom = clamp(zoom * factor); return zoom }
    near((await view())[2], steps(start, 1 / 1.2), 'zoom of the burst')
    for (const [deltaY, factor] of [[-100, 1.2], [100, 1 / 1.2]]) {
      const from = (await view())[2]
      await wheel(deltaY)
      near((await view())[2], steps(from, factor), 'zoom after 20 steps')
    }
    const [cx, cz, zoom] = await view()
    await page.evaluate(async () => {
      const svg = document.querySelector('.ga-map-main svg'), r = svg.getBoundingClientRect(), x = r.x + r.width / 2, y = r.y + r.height / 2
      const send = (type, dx, dy) => svg.dispatchEvent(new PointerEvent(type, { button: 0, clientX: x + dx, clientY: y + dy, bubbles: true }))
      send('pointerdown', 0, 0)
      for (let i = 1; i <= 40; i++) { send('pointermove', i * 3, i * 2); await new Promise(done => setTimeout(done, 4)) }
      send('pointerup', 120, 80)
      await new Promise(done => setTimeout(done, 300))
    })
    const after = await view()
    near((cx - after[0]) * zoom, 120, 'drag across')
    near((cz - after[1]) * zoom, 80, 'drag down')
    await shot('mapview')
  })

  await run('boundary', async () => {
    await openManor('Floor plan')
    await page.getByRole('button', { name: /🟩/ }).first().click()
    await settle()
    const corner = page.locator('svg circle[style*="move"]').first(), box = await corner.boundingBox()
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
    await page.mouse.down()
    await page.mouse.move(box.x + 50, box.y + 40, { steps: 5 })
    await page.mouse.up()
    await settle()
    await shot('boundary')
    assert.deepEqual([writes, await saveButton().first().isEnabled()], [[], true])
    await saveButton().first().click()
    await settle()
    assert.deepEqual([writes.length, writes[0][0]], [1, '/world/locations/' + ready.manor])
    const [x, z] = (await placeOf(ready.manor)).map3d.boundary[0]
    assert.ok(x > -10 && z > -10 && writes[0][1].map3d.boundary[0][0] === x, JSON.stringify([x, z]))
    assert.equal(await saveButton().first().isEnabled(), false)
  })

  await run('german', async () => {
    await page.goto(base + '/game-admin?lang=de#/world')
    await page.locator('.ga-list-row').filter({ hasText: 'Manor' }).first().click()
    await page.getByRole('tab', { name: 'Grundriss', exact: true }).click()
    await page.getByRole('button', { name: /🪑/ }).first().click()
    const library = page.getByRole('tab', { name: 'Bibliothek', exact: true }), placed = page.getByRole('tab', { name: 'Platziert', exact: true })
    await placed.waitFor()
    await page.waitForTimeout(500)
    await shot('german')
    assert.deepEqual([await library.getAttribute('aria-selected'), await placed.isDisabled()], ['true', true])
    assert.match(await placed.getAttribute('title'), /^Nichts ausgewählt/)
    await page.getByText('Auf dem Plan:').locator('..').getByRole('button', { name: 'Hall', exact: true }).click()
    await placed.click()
    assert.equal(await placed.getAttribute('aria-selected'), 'true')
    await page.getByText('Hier sind noch keine Props platziert', { exact: false }).waitFor()
    await shot('german-placed')
  })

  await run('map', async () => {
    // Tavern has no plan, so its scene is a 404: normal here, but an error in the console.
    await page.route(url => url.pathname === '/play/locations/' + ready.place + '/scene', route => route.fulfill({ json: { problems: [] } }))
    await open('Map')
    const canvas = page.locator('.ga-map-main svg').first(), box = await canvas.boundingBox()
    const mid = [box.x + box.width / 2, box.y + box.height / 2]
    const tray = name => page.locator('.ga-map-tray-item').filter({ hasText: name })
    const chip = page.locator('.ga-map-chip'), save = page.locator('.ga-map-toolbar').getByRole('button', { name: /^Save/ })
    const place = async id => (await json('/world/locations')).locations.find(l => l.id === id)
    assert.equal(await save.isDisabled(), true)
    await tray('Tavern').click()
    await page.mouse.move(mid[0], mid[1])
    await page.mouse.click(mid[0], mid[1])
    await chip.getByRole('button', { name: '+90°' }).click()
    await tray('Manor').click()
    await page.mouse.move(mid[0] + box.width / 4, mid[1])
    await page.mouse.click(mid[0] + box.width / 4, mid[1])
    await settle()
    await shot('map')
    assert.deepEqual([writes, await tray('Tavern').count(), await save.innerText()], [[], 0, 'Save (2)'])
    const square = [[-5, -5], [5, -5], [5, 5], [-5, 5]], base = (await place(ready.place)).revision
    await save.click()
    await page.getByText('Map saved').waitFor()
    await settle()
    const [[path, sent]] = writes, [tavern, manor] = sent.placements
    assert.deepEqual([writes.length, path, tavern.id, tavern.yaw_deg, tavern.boundary, tavern.base_revision, Object.keys(manor).sort()],
      [1, '/world/locations/placements', ready.place, 90, square, base, ['id', 'pos_x', 'pos_z']])
    let stored = await place(ready.place)
    assert.deepEqual([stored.pos_x, stored.yaw_deg, stored.map3d.boundary, (await place(ready.manor)).map3d.storey_height_m], [tavern.pos_x, 90, square, 3])
    writes = []
    // The first frame of a world that had no place yet follows the save, so its pin is looked up.
    const shape = await page.locator('.ga-map-main svg g[style*="move"]').filter({ hasText: 'Tavern' }).locator('path').first().boundingBox()
    await page.mouse.click(shape.x + shape.width / 2, shape.y + shape.height / 2)
    await chip.getByText('Tavern').waitFor()
    await page.mouse.move(shape.x + shape.width, shape.y)
    await page.mouse.down()
    await page.mouse.move(shape.x + 2 * shape.width, shape.y - shape.height, { steps: 5 }) // 10 m: the grid of the map
    await page.mouse.up()
    await settle()
    assert.deepEqual([writes, await save.innerText()], [[], 'Save (1)'])
    await save.click()
    await page.waitForFunction(() => !document.querySelector('.ga-map-toolbar .ga-dirty-marker'))
    await settle()
    assert.deepEqual([writes.length, Object.keys(writes[0][1].placements[0]).sort()], [1, ['base_revision', 'boundary', 'boundary_openings', 'id']])
    const drawn = await place(ready.place)
    assert.notDeepEqual(drawn.map3d.boundary, square)
    assert.equal(drawn.pos_x, stored.pos_x)
    writes = []
    await chip.getByRole('button', { name: '+90°' }).click()
    assert.equal(await chip.locator('.ga-map-chip-yaw').inputValue(), '180')
    await page.locator('.ga-map-toolbar').getByRole('button', { name: 'Discard changes' }).click()
    await page.locator('[role=dialog]').getByRole('button', { name: 'Discard', exact: true }).click()
    await settle()
    assert.deepEqual([await chip.locator('.ga-map-chip-yaw').inputValue(), await save.isDisabled()], ['90', true])
    await chip.getByRole('button', { name: 'Unplace' }).click()
    await tray('Tavern').waitFor()
    assert.deepEqual(writes, [])
    await save.click()
    await settle()
    assert.deepEqual(writes, [['/world/locations/placements', { placements: [{ id: ready.place, unplace: true }] }]])
    stored = await place(ready.place)
    assert.deepEqual([stored.pos_x ?? null, stored.map3d.boundary], [null, drawn.map3d.boundary])
  })

  await run('mapforms', async () => {
    const made = await page.request.post(base + '/world/buildings', { data: { x: 73, z: 0, yaw_deg: 0, // beside Manor, which the case before put at (80, 0)
      blocks: null, signs: [], window_glow: null,
      spec: { kind: 'stack', module: 'container20', columns: 3, rows: 2, levels: 3, gap_m: 0.1, stairs: true, walkways: true } } })
    assert.equal(made.status(), 200, await made.text())
    await open('Map')
    const box = await page.locator('.ga-map-main svg').first().boundingBox()
    const at = (x, y) => page.mouse.click(box.x + box.width / 2 + x, box.y + box.height / 2 + y)
    const tool = name => page.locator('.ga-map-toolbar').getByRole('button', { name }).click()
    const bar = page.locator('.ga-map-tray .ga-inline-toolbar'), button = (scope, name) => scope.getByRole('button', { name, exact: true })
    const name = page.locator('.ga-map-tray label').filter({ hasText: 'Name' }).locator('input')
    await tool(/Air traffic/)
    await page.getByRole('button', { name: 'Draw a flight path' }).click()
    assert.equal(await button(bar, 'Create').isDisabled(), true)
    await at(-120, -80)
    await at(120, -80)
    await page.getByRole('button', { name: 'Done (2 points)' }).click()
    await name.fill('Patrol')
    assert.deepEqual(writes, [])
    await button(bar, 'Create').click()
    await page.getByRole('button', { name: 'Edit', exact: true }).click()
    assert.deepEqual([writes.length, writes[0][0], await button(bar, 'Save').isDisabled()], [1, '/world/scenery', true])
    writes = []
    await name.fill('Round')
    await bar.getByText('Unsaved changes').waitFor()
    await button(bar, 'Discard changes').click()
    assert.deepEqual([await name.inputValue(), await button(bar, 'Save').isDisabled()], ['Patrol', true])
    await name.fill('Round')
    await button(bar, 'Save').click()
    await settle()
    assert.deepEqual([writes.length, writes[0][1].label], [1, 'Round'])

    await tool(/Props/)
    writes = []
    const pin = await page.locator('.ga-map-main svg g[style*="move"]').last().locator('circle').last().boundingBox()
    await page.mouse.click(pin.x + pin.width / 2, pin.y + pin.height / 2)
    await page.getByRole('button', { name: 'Edit building' }).click()
    const dialog = page.locator('[role=dialog]').filter({ hasText: 'Backdrop building' }), columns = dialog.getByLabel('Columns')
    await columns.waitFor()
    await settle()
    assert.equal(await button(dialog, 'Save').isDisabled(), true)
    await columns.fill('4')
    await shot('building-dialog')
    await button(dialog, 'Discard changes').click()
    assert.deepEqual([await columns.inputValue(), writes], ['3', []])
    await columns.fill('4')
    await button(dialog, 'Save').click()
    await settle()
    assert.deepEqual([writes.length, writes[0][1].spec.columns, await columns.inputValue(), await button(dialog, 'Save').isDisabled()], [1, 4, '4', true])
    await button(dialog, 'Cancel').click()
    await dialog.waitFor({ state: 'detached' })

    await tool(/Borders/)
    writes = []
    await page.getByRole('button', { name: 'Draw edge' }).click()
    for (const [x, y] of [[-200, -150], [200, -150], [0, 150]]) await at(x, y)
    assert.equal(await button(bar, 'Create').isDisabled(), true)
    await button(page.locator('.ga-map-tray'), 'Close').click()
    await shot('world-edge')
    await button(bar, 'Create').click()
    await page.getByRole('button', { name: 'Edit edge' }).click()
    assert.deepEqual([writes.length, writes[0][0], await button(bar, 'Save').isDisabled()], [1, '/world/walk-bounds', true])
  })

  await run('describe', async () => {
    await page.route(url => url.pathname.endsWith('/description-sync'), route => route.fulfill({ json: { proposal: 'A bare hall.', inventory: [] } }))
    await openManor('Floor plan')
    await page.locator('.ga-plan-status').getByRole('button', { name: 'Hall' }).click()
    await page.locator('.ga-plan-toolbar, .ga-plan-tools').getByRole('button').filter({ hasText: '🪑' }).click()
    await page.getByRole('button', { name: '✨ Furnish', exact: true }).click()
    await page.getByRole('button', { name: /Sync description with inventory/ }).click()
    await page.getByRole('button', { name: 'Apply', exact: true }).waitFor()
    writes = []
    await page.getByRole('button', { name: 'Apply', exact: true }).click()
    await settle()
    await shot('describe')
    assert.deepEqual(writes, [])
    await page.locator('.ga-modal-backdrop button').filter({ hasText: '×' }).or(page.locator('.ga-modal-backdrop [aria-label="Close"]')).first().click()
    await saveButton().first().click()
    await settle()
    assert.deepEqual(writes.map(([path, body]) => [path, body.rooms.find(r => r.id === 'hall').description]),
      [['/world/locations/' + ready.manor, 'A bare hall.']])
    assert.equal((await placeOf(ready.manor)).rooms.find(r => r.id === 'hall').description, 'A bare hall.')
  })

  await run('access', async () => {
    await open('Characters')
    await page.locator('.ga-list-row').filter({ hasText: 'Kai' }).first().click()
    await page.getByRole('tab', { name: 'Gallery', exact: true }).first().click()
    await page.locator('.ga-gallery-access label').filter({ hasText: 'Mira' }).locator('input').check()
    await settle()
    await shot('access')
    assert.deepEqual(writes, [])
    await saveButton().first().click()
    await settle()
    assert.deepEqual(writes, [['/characters/Kai/config', { fields: { gallery_allowed_viewers: ['Mira'] } }]])
    assert.deepEqual((await json('/characters/Kai/config')).config.gallery_allowed_viewers, ['Mira'])
  })

  /** Nora's tab of that name, from a fresh page. */
  /** The question comes, and the admin stays. */
  await run('face', async () => {
    await openNora('Base body')
    await page.getByRole('tab', { name: 'Settings', exact: true }).first().click()
    const face = page.locator('.ga-face-settings'), skin = face.locator('input[type=range]').first()
    await skin.fill('40')
    await face.locator('select:has(option[value="front"])').selectOption('front')
    await page.waitForTimeout(2500)
    await shot('face')
    assert.deepEqual([writes, await skin.inputValue()], [[], '40'])
    await page.getByRole('tab', { name: 'Collision capsules', exact: true }).first().click()
    await asksAndStay()
    await face.getByRole('button', { name: 'Save', exact: true }).click()
    await settle()
    assert.deepEqual(writes.map(([path, body]) => [path, Object.keys(body).sort(), body.face_source, body.face_photo?.skin_recolor]),
      [['/characters/Nora/model3d/options', ['face_photo', 'face_source'], 'front', 0.4]])
    const { options } = await json('/characters/Nora/model3d')
    assert.deepEqual([options.face_source, options.face_photo.skin_recolor, await skin.inputValue()], ['front', 0.4, '40'])
  })

  await run('bodyfrom', async () => {
    await openNora('Base body')
    const from = name => page.getByRole('button', { name, exact: true }).and(page.locator('[aria-pressed]')).first()
    await from('Sliders').click()
    await settle()
    await shot('bodyfrom')
    assert.deepEqual([writes, await from('Sliders').getAttribute('aria-pressed')], [[], 'true'])
    assert.equal(await page.getByRole('button', { name: /^Run all/ }).first().isDisabled(), true)
    await saveButton().and(page.locator(':enabled')).click()
    await settle()
    // The preview of the sliders that opens now is a question, it stores nothing.
    assert.deepEqual(writes.filter(([path]) => !path.endsWith('/preview')), [['/characters/Nora/base-body/shape', { source: 'sliders' }]])
    assert.equal(await saveButton().and(page.locator(':enabled')).count(), 0)
  })

  await run('hairstyle', async () => {
    await openNora('Hairstyles')
    await page.getByRole('tab', { name: 'Settings', exact: true }).first().click()
    await page.getByLabel('Hair mode').first().selectOption('hairdeck')
    await page.locator('textarea.ga-input').first().fill('a long braid')
    await settle()
    await shot('hairstyle')
    assert.deepEqual(writes, [])
    await saveButton().and(page.locator(':enabled')).click()
    await settle()
    assert.deepEqual(writes, [['/characters/Nora/hair/settings', { item_id: ready.bun, mode: 'hairdeck', description: 'a long braid' }]])
    const { hairstyles } = await json('/characters/Nora/hairstyles')
    assert.deepEqual(hairstyles.map(h => h.mode), ['hairdeck'])
    // The stored hair of other backend settings is served and marked; showing it asks for nothing.
    writes = []
    await openNora('Hairstyles')
    await page.getByText(/Made with other settings of the backend than its current ones .*\(1 hub job\)/).first().waitFor()
    await shot('hairstyle-other-settings')
    assert.deepEqual(writes, [])
  })

  await run('outfit', async () => {
    await openNora('Wardrobe')
    const outfit = page.locator('#wardrobe-saved-outfit'), hair = page.locator('select:has(option:text-is("Hair stays as it is"))')
    await outfit.selectOption(ready.work)
    await hair.selectOption(ready.bun)
    await settle()
    await shot('outfit')
    assert.deepEqual([writes, await page.getByRole('button', { name: 'Apply', exact: true }).isDisabled()], [[], true])
    await outfit.selectOption(ready.leisure)
    await asksAndStay()
    assert.equal(await outfit.inputValue(), ready.work)
    await saveButton().and(page.locator(':enabled')).click()
    await settle()
    const path = '/inventory/characters/Nora/outfit-sets/' + ready.work
    assert.deepEqual(writes, [[path + '/hairstyle', { hairstyle: ready.bun }]])
    assert.equal((await json(path)).hairstyle, ready.bun)
  })

  await run('pose', async () => {
    await page.route(url => url.pathname === '/characters/Nora/model-refs/generate', route => route.fulfill({ json: { status: 'generating' } }))
    await openNora('Wardrobe')
    const field = page.locator('.ga-form').filter({ hasText: 'Made only when you press Generate' }).last()
    await field.getByText('No render yet').waitFor()
    await settle()
    await shot('pose')
    assert.deepEqual([writes, await field.getByText('Auto', { exact: true }).count()], [[], 0])
    await field.getByRole('button', { name: 'Generate', exact: true }).click()
    await settle()
    assert.deepEqual(writes, [['/characters/Nora/model-refs/generate', { kinds: ['pose'] }]])
  })

  await run('piece', async () => {
    await openNora('Wardrobe')
    const open = page.locator('label').filter({ hasText: 'Can be worn open' }).locator('input')
    await open.uncheck()
    await page.getByLabel('Material', { exact: true }).selectOption('leather')
    await settle()
    await shot('piece')
    assert.deepEqual(writes, [])
    await page.getByText('All slots', { exact: true }).locator('xpath=following::button[1]').click()
    await asksAndStay()
    assert.equal(await open.isChecked(), false)
    await page.getByTitle('Remove from inventory').click()
    await page.getByText('Its unsaved settings here are lost.').waitFor()
    await page.getByRole('button', { name: 'Cancel' }).last().click()
    await saveButton().and(page.locator(':enabled')).click()
    await settle()
    assert.deepEqual(writes, [['/inventory/items/' + ready.coat + '/outfit-piece', { closable: false, material: 'leather' }]])
    const { outfit_piece: piece } = (await json('/inventory/items')).items.find(i => i.id === ready.coat)
    assert.deepEqual([piece.material, piece.closable, piece.slots], ['leather', false, ['outer']])
    // Leaving Own mesh with stored files: Save asks first, says the files stay, and Cancel writes nothing.
    await page.route(url => url.pathname === '/inventory/items/' + ready.coat + '/own-mesh-files', route => route.fulfill({ json: {
      item_id: ready.coat, mode: 'own_mesh', kind: 'clothing', files: 7, bytes: 1001000, hub_jobs: 7, note: '',
      characters: [{ name: 'Nora', files: 7, bytes: 1001000, hub_jobs: 7, note: '' }], world: { files: 0, bytes: 0 } } }))
    writes.length = 0
    await page.locator('select').filter({ hasText: 'In the body' }).first().selectOption('in_body')
    await saveButton().and(page.locator(':enabled')).click()
    await page.getByText('(7 files, 978 KB) stay stored').waitFor()
    await shot('piece-leaves')
    await page.getByRole('button', { name: 'Cancel' }).last().click()
    await settle()
    assert.deepEqual(writes, [])
  })

  await run('garment', async () => {
    await openNora('Wardrobe')
    await page.getByRole('button', { name: 'Mesh steps' }).click()
    const dialog = page.locator('.ga-garment-dialog')
    await dialog.locator('.ga-garment-dialog-bar').waitFor()
    await dialog.locator('#fit-sleeve-left').selectOption('fitted')
    await dialog.locator('#fit-trunk').selectOption('generated')
    await dialog.locator('#fit-depth').selectOption('3')
    await settle()
    await shot('garment')
    assert.deepEqual([writes, await dialog.getByRole('button', { name: /^Run all/ }).isDisabled()], [[], true])
    await dialog.getByRole('button', { name: 'Close' }).click()
    await asksAndStay()
    await dialog.getByRole('button', { name: 'Save', exact: true }).click()
    await settle()
    const path = '/characters/Nora/garments/' + ready.coat
    assert.deepEqual(writes, [[path + '/fit-settings', { sleeves_left: 'fitted', trunk: 'generated', depth: 3 }]])
    const { settings } = (await json(path)).garment.fit_settings
    assert.deepEqual([settings.sleeves_left, settings.sleeves_right, settings.trunk, settings.depth], ['fitted', 'auto', 'generated', 3])
  })

  await run('takefrom', async () => {
    const path = '/characters/Nora/garments/' + ready.coat
    let offered = [{ character: 'Kai' }]
    await page.route(url => url.pathname === path, async route => {
      const response = await route.fetch(), body = await response.json()
      return route.fulfill({ response, json: { ...body, garment: { ...body.garment, take_from: offered } } })
    })
    await page.route(url => url.pathname === path + '/take-from/Kai', route => {
      offered = []
      return route.fulfill({ status: 202, json: { started: true, queued: false, position: 0, behind: null, beside: true } })
    })
    await openNora('Wardrobe')
    await page.getByRole('button', { name: 'Mesh steps' }).click()
    const dialog = page.locator('.ga-garment-dialog')
    const take = dialog.getByRole('button', { name: 'Take from Kai (CPU, 0 hub jobs)' })
    await take.waitFor()
    await settle()
    await shot('takefrom')
    assert.deepEqual(writes, [])
    await take.click()
    await settle()
    assert.deepEqual(writes, [[path + '/take-from/Kai', {}]])
    assert.equal(await dialog.locator('[data-take-from]').count(), 0)
  })

  await page.route(url => url.pathname === '/inventory/items/' + ready.coat + '/image', route => route.fulfill({ contentType: 'image/png', body: PNG }))
  await run('sheet', async () => {
    const { skills } = await json('/characters/Nora/skills/available')
    const skill = skills.find(s => Object.values(s.config_fields || {}).some(f => ['int', 'bool'].includes(f.type)))
    const [key, field] = Object.entries(skill.config_fields).find(([, f]) => ['int', 'bool'].includes(f.type))
    await page.request.put(base + '/characters/Nora/skills/' + skill.skill_id + '/enabled', { data: { enabled: true } })
    const want = field.type === 'bool' ? !field.value : Number(field.value || 0) + 7
    await openNora('Skills')
    await page.getByText(skill.capability_label || skill.name, { exact: true }).first().click()
    const input = page.locator(field.type === 'bool' ? '.ga-form-check' : '.ga-field').filter({ hasText: field.label || key }).locator('input').first()
    await (field.type === 'bool' ? input.setChecked(want) : input.fill(String(want)))
    await input.blur()
    await page.getByRole('tab', { name: 'Activity & Home', exact: true }).click()
    await settle()
    const selects = page.locator('.ga-form select')
    await selects.nth(0).selectOption(ready.place)
    await selects.nth(1).selectOption('taproom')
    await page.locator('.tagesablauf-table tr').filter({ hasText: 'Sleep' }).last().locator('td').nth(3).click()
    await settle()
    await shot('sheet')
    const painted = () => page.locator('.tagesablauf-filled').count()
    assert.deepEqual([writes, await painted()], [[], 1])
    const path = '/characters/Nora/skills/' + skill.skill_id
    await page.route(url => url.pathname === path, route => route.fulfill({ status: 400, json: { detail: 'no' } }), { times: 1 })
    await page.getByRole('button', { name: 'Save (2)', exact: true }).click()
    await page.getByRole('button', { name: 'Save (1)', exact: true }).waitFor()
    await settle()
    const home = ['/characters/Nora/home-location', { home_location: ready.place, home_room: 'taproom' }], sent = [path, { config: { [key]: want } }]
    assert.deepEqual(writes, [home, sent])
    assert.deepEqual([await json('/characters/Nora/home-location'), await selects.nth(1).inputValue(), await painted()],
      [home[1], 'taproom', 1])
    writes = []
    await page.getByRole('button', { name: 'Save (1)', exact: true }).click()
    await settle()
    const now = (await json('/characters/Nora/skills/available')).skills.find(s => s.skill_id === skill.skill_id)
    assert.deepEqual([writes, now.config_fields[key].value, now.enabled, await painted()], [[sent], want, true, 1])
  })

  await run('address', async () => {
    await openNora('Relationships')
    const word = page.locator('label').filter({ hasText: 'How Nora addresses Kai' }).locator('input')
    await word.fill('Captain')
    await word.press('Tab')
    await settle()
    assert.deepEqual(writes, [])
    await shot('address')
    await page.getByRole('tab', { name: 'Skills', exact: true }).first().click()
    await asksAndStay()
    await page.locator('.ga-inline-toolbar').getByRole('button', { name: 'Save', exact: true }).click()
    await settle()
    assert.deepEqual(writes, [['/characters/Nora/relationships/Kai/address', { outgoing: 'Captain' }]])
    assert.equal((await json('/characters/Nora/relationships/addresses')).items[0].outgoing, 'Captain')
    assert.equal(await page.getByText('Unsaved changes').count(), 0)
  })

  await run('clip', async () => {
    await open('Poses')
    await page.getByRole('tab', { name: 'Library', exact: true }).first().click()
    await page.locator('[data-kind="greeting-hug"]').click()
    await page.locator('[data-tab=files]').click()
    const half = page.getByTestId('clip-viewer').locator('li').filter({ hasText: 'greeting-hug__a' })
    const loop = half.locator('label').filter({ hasText: 'Loop' }).locator('input'), was = await loop.isChecked()
    await settle()
    writes = []
    await loop.setChecked(!was)
    if (was) await loop.setChecked(true)
    await half.locator('label').filter({ hasText: 'Repeats' }).locator('input').fill('3')
    await page.getByTestId('clip-align-done').check()
    await settle()
    await shot('clip')
    assert.deepEqual(writes, [])
    await page.locator('[data-kind="idle"]').click()
    await asksAndStay()
    const bar = page.getByTestId('align-consequence')
    await bar.getByRole('button', { name: 'Save', exact: true }).click()
    await settle()
    const file = '/assets/animation-clips/free/greeting-hug__a.fbx'
    assert.deepEqual(writes, [[file, { align_status: { done: true } }], [file, was ? { loop_count: 3 } : { loop: true, loop_count: 3 }]])
    const row = (await json('/assets/animation-clips')).clips.find(c => c.filename === 'greeting-hug__b.fbx')
    assert.deepEqual([row.loop, row.loop_count, row.align_status.done], [true, 3, true])
    assert.deepEqual([await page.getByText('Unsaved changes').count(), await bar.getByRole('button', { name: 'Discard changes' }).isDisabled()], [0, true])
  })

  await run('item', async () => {
    await open('Items')
    await page.locator('.ga-list-row').filter({ hasText: 'Coat' }).first().click()
    await settle()
    writes = []
    await page.locator('input.ga-input').and(page.locator('input:not([type=search])')).evaluateAll(all => all.find(i => i.value === 'Coat').setAttribute('data-probe', ''))
    await page.locator('[data-probe]').fill('Long coat')
    await page.getByRole('tab', { name: 'Mesh', exact: true }).first().click()
    await page.locator('label').filter({ hasText: /placeable/i }).locator('input[type=checkbox]').first().check()
    await page.getByPlaceholder('0.25').fill('0.6')
    await settle()
    await shot('item')
    assert.deepEqual(writes, [])
    await saveButton().first().click()
    await settle()
    assert.deepEqual(writes.map(([path, body]) => [path, body.name, body.world_placeable, body.world_size_m]),
      [['/inventory/items/' + ready.coat, 'Long coat', true, 0.6]])
    const item = (await json('/inventory/items')).items.find(i => i.id === ready.coat)
    assert.deepEqual([item.name, item.world_placeable, item.world_size_m, item.image || ''], ['Long coat', true, 0.6, ''])
    assert.equal(await page.getByRole('button', { name: 'Make image and mesh' }).isEnabled(), true)
    // Changed elsewhere meanwhile: the Save is refused, Discard shows the stored item.
    await page.request.patch(base + '/inventory/items/' + ready.coat + '/outfit-piece', { data: { material: 'denim' } })
    await page.request.put(base + '/inventory/items/' + ready.coat, { data: { name: 'Winter coat',
      base_revision: (await json('/inventory/items')).items.find(i => i.id === ready.coat).revision } })
    await page.getByPlaceholder('0.25').fill('0.7')
    await saveButton().first().click()
    await page.getByText('This item was changed elsewhere').waitFor()
    await page.getByRole('button', { name: 'Discard changes' }).first().click()
    await page.locator('[role=dialog]').getByRole('button', { name: 'Discard', exact: true }).click()
    await page.locator('.ga-items-toolbar-row').getByText('Winter coat').waitFor()
    assert.deepEqual([await page.getByPlaceholder('0.25').inputValue(), await page.getByText('This item was changed elsewhere').count()], ['0.6', 0])
  })

  await run('engine', async () => {
    await open('Improvements')
    const minutes = page.locator('.ga-imp-idle input')
    await minutes.fill('30')
    await minutes.press('Tab')
    await settle()
    await shot('engine')
    assert.deepEqual(writes, [])
    await page.locator('.ga-imp-switch input').click()
    await settle()
    assert.deepEqual(writes, [['/improvements/settings', { enabled: true }]])
    assert.equal(await minutes.inputValue(), '30')
    writes = []
    await saveButton().first().click()
    await settle()
    assert.deepEqual(writes, [['/improvements/settings', { idle_minutes: 30 }]])
    const status = await json('/improvements/status')
    assert.deepEqual([status.enabled, status.idle_minutes], [true, 30])
  })

  await page.route(url => url.pathname === '/admin/models/data', route => route.fulfill({ json: { unmatched_entries: [], models: [
    { name: 'alpha', provider: 'P', has_result: true, capabilities: { vision: true, notes_de: '' }, reported: { vision: 'provider' } },
    { name: 'beta', provider: 'P', has_result: true, capabilities: { tool_calling: true, notes_de: 'kept' } },
    ...[['P', true], ['Q', false]].map(([provider, vision]) =>
      ({ name: 'gamma', provider, has_result: true, capabilities: { vision }, reported: { vision: 'provider' } }))] } }))
  await page.route(url => url.pathname === '/admin/models/capabilities', route => route.fulfill({ json: { status: 'success' } }))
  await run('models', async () => {
    await page.goto(base + '/admin/models')
    const row = page.locator('#modelsBody tr').filter({ hasText: 'alpha' })
    await row.waitFor()
    await settle()
    writes = []
    await row.locator('[data-field=vision]').click()
    await row.locator('[data-field=vision]').click()
    await row.locator('.notes-input').fill('slow')
    await row.locator('.notes-input').press('Tab')
    await settle()
    assert.deepEqual(writes, [])
    await page.locator('#searchInput').fill('beta')
    await shot('models')
    assert.deepEqual([await row.count(), await row.locator('.notes-input').inputValue()], [1, 'slow'])
    await row.getByRole('button', { name: 'Save', exact: true }).click()
    await row.getByText('Saved', { exact: true }).waitFor()
    // Shown true by the provider: the first click takes it over, the second turns it.
    assert.deepEqual(writes, [['/admin/models/capabilities',
      { pattern: 'alpha', tool_calling: null, vision: false, uncensored: null, notes_de: 'slow', tool_instruction: '' }]])
    await page.locator('#searchInput').fill('')
    const both = page.locator('#modelsBody tr').filter({ hasText: 'gamma' })
    await both.nth(1).locator('.notes-input').fill('x')
    assert.deepEqual([await both.locator('[data-field=vision]').allInnerTexts(), await both.locator('.notes-input').evaluateAll(all => all.map(i => i.value))],
      [['Yes', 'No'], ['x', 'x']])
  })

  await run('lora', async () => {
    await page.goto(base + '/admin/settings')
    await page.locator('.sidebar a').first().waitFor()
    await page.waitForFunction(() => Boolean(SCHEMA.image_generation)) // eslint-disable-line no-undef
    await settle()
    await page.evaluate(() => {
      const target = resolvePages(SCHEMA.image_generation).find(p => p.sub_arrays.includes('lora_triggers')) // eslint-disable-line no-undef
      activateSection('image_generation', target.id) // eslint-disable-line no-undef
    })
    const row = page.locator('.lora-row').first(), item = page.locator('.lora-item')
    await row.waitFor()
    writes = []
    await row.locator('input').nth(0).fill('new-name')
    await row.locator('input').nth(1).fill('spark')
    await row.locator('input').nth(1).press('Tab')
    await settle()
    await shot('lora')
    assert.deepEqual(writes, [])
    await item.getByRole('button', { name: 'Save', exact: true }).click()
    await item.getByText('Saved', { exact: true }).waitFor()
    assert.deepEqual(writes, [['/admin/settings/lora-library/entry', { lora: 'old-name', rename_to: 'new-name', word: 'spark' }]])
    const { entries } = await json('/admin/settings/lora-library')
    assert.deepEqual(entries.map(e => [e.lora, e.word]), [['new-name', 'spark']])
    await page.route(url => url.pathname === '/admin/settings/lora-library/sync',
      route => route.fulfill({ json: { entries: [], scanned: [], added: 0, removed: 1, missing: 0 } }))
    await row.locator('input').nth(1).fill('lost')
    await page.getByRole('button', { name: 'Discover now' }).click()
    await page.locator('[role=dialog]').getByText('"new-name"').waitFor()
    assert.equal(await item.count(), 0)
  })

  await run('controls', async () => {
    await openManor('2D world')
    const style = (locator, ...names) => locator.evaluate((el, list) => list.map(name => getComputedStyle(el)[name]), names)
    const rest = page.locator('.ga-btn:disabled:visible').first()
    const calm = await style(rest, 'backgroundColor', 'borderColor', 'cursor', 'opacity')
    await rest.hover({ force: true })
    await settle()
    assert.deepEqual(await style(rest, 'backgroundColor', 'borderColor', 'cursor', 'opacity'), calm)
    const on = page.getByRole('tab', { name: '2D world', exact: true }), next = page.getByRole('tab', { name: '3D world', exact: true })
    const [back, line, ink] = await style(on, 'backgroundColor', 'borderBottomColor', 'color')
    assert.deepEqual([back, line, await on.getAttribute('aria-selected')], ['rgba(0, 0, 0, 0)', ink, 'true'])
    await on.focus()
    await page.keyboard.press('ArrowRight')
    assert.deepEqual([await next.evaluate(el => el === document.activeElement), await next.getAttribute('aria-selected')], [true, 'false'])
    const [width, size] = await page.evaluate(() => {
      const el = Object.assign(document.createElement('input'), { type: 'number', className: 'ga-input' })
      document.querySelector('.ga-app, #root').append(el)
      const out = [el.getBoundingClientRect().width, parseFloat(getComputedStyle(el).fontSize)]
      el.remove()
      return out
    })
    assert.ok(Math.abs(width - 7 * size) < 0.5, `${width} px at ${size} px`)

    await page.getByRole('tab', { name: 'General', exact: true }).click()
    await page.locator('input.ga-input').evaluateAll(all => all.find(i => i.value === 'Manor').setAttribute('data-probe', ''))
    await page.locator('[data-probe]').fill('Manor house')
    const place = '/world/locations/' + ready.manor
    await page.route(url => url.pathname === place, route => (route.request().method() === 'GET' ? route.fallback()
      : route.fulfill({ status: 400, json: { detail: 'not like this' } })))
    for (let i = 0; i < 2; i += 1) { await saveButton().first().click(); await settle() }
    const said = page.locator('.ga-toasts [role=alert]')
    await page.waitForTimeout(4000)
    assert.equal(await said.count(), 1)
    assert.match(await said.innerText(), /not like this[^]*×2/)
    await page.getByRole('button', { name: /^Server/ }).click()
    await shot('controls')
    await said.getByRole('button', { name: 'Close' }).click()
    assert.equal(await said.count(), 0)

    await open('Locations')
    await page.getByRole('button', { name: /^Server/ }).click()
    await page.getByRole('link', { name: 'Agent loop' }).click()
    const frame = page.locator('#content iframe')
    await frame.waitFor()
    for (const again of [false, true]) {
      if (again) { await settle(); await page.reload(); await frame.waitFor() } // settled: a reload in the middle of its first request logs an error
      assert.deepEqual([new URL(page.url()).pathname + new URL(page.url()).hash, await frame.getAttribute('src')], ['/admin/settings#_agent_loop', '/admin/agent-loop'])
    }
    await settle()
    await shot('controls-server')
    await page.evaluate(() => activateIframe('_llm_log', '/logs/llm?task=x')) // eslint-disable-line no-undef
    assert.deepEqual([new URL(page.url()).hash, await frame.getAttribute('src')], ['#_llm_log', '/logs/llm?task=x'])
    await page.getByRole('link', { name: /Back to Game-Admin/ }).click()
    await page.locator('.ga-tabs').waitFor()
    assert.equal(new URL(page.url()).pathname, '/game-admin')
  })

  await run('frame', async () => {
    await page.goto(base + '/admin/settings')
    await page.locator('#nav-links a').first().waitFor()
    await settle()
    const frame = page.frameLocator('#content iframe'), question = page.locator('[role=dialog]')
    const link = name => page.locator('.sidebar a').filter({ hasText: name }).first()
    const check = async (section, field, elsewhere, reach = async () => {}) => {
      await link(section).click()
      await settle()
      await reach()
      await field.waitFor()
      await link(section).click() // nothing is edited: opens again, unasked
      assert.equal(await question.count(), 0, section + ' asks while clean')
      await settle()
      await reach()
      await field.fill('typed here')
      await link(elsewhere).click()
      await question.waitFor()
      await shot('frame-' + section)
      await question.getByRole('button', { name: 'Cancel' }).click()
      assert.equal(await field.inputValue(), 'typed here')
      await link(elsewhere).click()
      await question.getByRole('button', { name: 'Discard' }).click()
      await field.waitFor({ state: 'detached' })
    }
    await check('Model Capabilities', frame.locator('.notes-input').first(), 'Memory')
    await check('Model Capabilities', frame.locator('#rpPresetNote'), 'Agent Loop', () => frame.getByRole('tab', { name: 'Roleplay' }).click())
    await check('LLM Templates', frame.locator('#editor'), 'Dashboard')
    await check('User management', frame.locator('#edit-username'), 'Shipped defaults', () => frame.getByRole('button', { name: 'Edit', exact: true }).first().click())
    await page.unrouteAll({ behavior: 'ignoreErrors' })
  })

  await run('dialog', async () => {
    await open('Characters')
    const opener = page.getByRole('button', { name: 'New character' }).first()
    const box = page.getByRole('dialog', { name: 'New character' }), question = page.getByRole('dialog', { name: 'Discard unsaved changes?' })
    const name = box.getByPlaceholder('Character name')
    const focusIn = target => target.evaluate(node => node.contains(document.activeElement))
    await opener.click()
    await box.waitFor()
    assert.ok(await focusIn(name))
    for (let i = 0; i < 12; i++) { await page.keyboard.press('Tab'); assert.ok(await focusIn(box), 'Tab ' + i) }
    assert.equal(await page.evaluate(() => getComputedStyle(document.body).overflow), 'hidden')
    await page.keyboard.press('Escape')
    await box.waitFor({ state: 'detached' })
    assert.ok(await focusIn(opener))
    await opener.click()
    await name.fill('Lena')
    for (const leave of [() => page.keyboard.press('Escape'), () => box.getByRole('button', { name: 'Close' }).click(), () => page.mouse.click(5, 5)]) {
      await leave()
      await question.waitFor()
      if (leave.toString().includes('5, 5')) await shot('dialog')
      await page.keyboard.press('Escape')
      await question.waitFor({ state: 'detached' })
      assert.equal(await name.inputValue(), 'Lena')
      assert.ok(await focusIn(box), 'the dialog has the focus again')
    }
    await page.keyboard.press('Escape')
    await question.getByRole('button', { name: 'Discard' }).click()
    await box.waitFor({ state: 'detached' })
    assert.deepEqual([writes, await page.evaluate(() => getComputedStyle(document.body).overflow)], [[], 'visible'])

    const onTop = target => target.evaluate(node => {
      const r = node.getBoundingClientRect()
      return node.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2))
    })
    await page.route(url => url.pathname === '/characters/create', route => route.fulfill({ status: 400, json: { detail: 'not this name' } }))
    await page.getByRole('button', { name: '? Help' }).click()
    const panel = page.locator('[data-side-panel]')
    await panel.waitFor()
    await opener.click()
    assert.equal(await onTop(panel), false, 'the dialog covers the help panel')
    await name.fill('Lena')
    await box.getByRole('button', { name: 'Create' }).click()
    const said = page.locator('.ga-toasts [role=alert]')
    await said.waitFor()
    await settle()
    await shot('dialog-message')
    assert.ok(await onTop(said), 'the message lies over the dialog')
    await said.getByRole('button', { name: 'Close' }).click()
    assert.deepEqual([await said.count(), await box.count()], [0, 1])

    await open('Quests')
    await page.getByRole('tab', { name: 'Templates', exact: true }).click()
    let answer
    await page.route(url => url.pathname === '/quests/generate', async route => { await new Promise(resolve => { answer = resolve }); await route.fulfill({ json: { task_id: 't1' } }) })
    // The job ends at the first look, or the button would rest.
    await page.route(url => url.pathname === '/quests/generate/jobs', route => route.fulfill({ json: { jobs: [{ task_id: 't1', status: 'failed', state: 'failed', phase: '', error: 'x', issues: [] }] } }))
    const start = page.getByRole('button', { name: /Generate with LLM/ }), generate = page.getByRole('dialog', { name: 'Generate with LLM' })
    const brief = generate.locator('textarea'), cancel = generate.getByRole('button', { name: 'Cancel' })
    await start.click()
    await brief.fill('Herbs for the inn')
    await generate.getByRole('button', { name: 'Generate', exact: true }).click()
    await settle()
    assert.equal(await cancel.isDisabled(), true)
    await page.keyboard.press('Escape')
    assert.deepEqual([await question.count(), await generate.count()], [0, 1])
    answer()
    await generate.waitFor({ state: 'detached' })
    await start.click()
    await settle()
    assert.deepEqual([await brief.inputValue(), await question.count(), await cancel.isDisabled()], ['', 0, false])
  })

  await run('poseowner', async () => {
    await open('Poses')
    const stored = async () => (await json('/poses')).entries.find(e => e.key === 'posing').requires_package
    const owner = page.locator('select', { has: page.locator('option[value="party"]') })
    await page.getByText('posing', { exact: true }).first().click()
    await owner.selectOption('party')
    await settle()
    await owner.scrollIntoViewIfNeeded()
    await shot('poseowner')
    assert.deepEqual([writes, await owner.locator('option:checked').innerText()], [[], await owner.locator('option[value="party"]').innerText()])
    assert.match(await owner.locator('option:checked').innerText(), /\(not active\)$/)
    await page.getByText('standing', { exact: true }).first().click()
    await page.getByRole('button', { name: 'Cancel' }).last().click()
    await saveButton().first().click()
    await settle()
    assert.deepEqual([writes.length, writes[0][0], writes[0][1].requires_package, await stored()], [1, '/poses/posing', 'party', 'party'])
    await owner.selectOption('')
    await saveButton().first().click()
    await settle()
    assert.deepEqual([writes.length, await stored()], [2, ''])
  })

  await run('storyteller', async () => {
    await open('Storyteller')
    const row = page.locator('.ga-checkbox-row', { hasText: 'Change Outfit' })
    await row.waitFor()
    assert.match(await row.innerText(), /^Change Outfit\s+Lets the storyteller change the subject's outfit/)
    assert.equal(await row.locator('input').isChecked(), true)
    await row.locator('input').uncheck()
    await settle()
    await shot('storyteller')
    assert.deepEqual(writes, [])
    await saveButton().first().click()
    await settle()
    const stored = await json('/admin/storyteller/config')
    assert.deepEqual([writes.length, stored.config.enabled_skills.outfit_change], [1, false])
  })

  await run('preset', async () => {
    await page.goto(base + '/admin/settings')
    await page.locator('.sidebar a').first().waitFor()
    await settle()
    await page.evaluate(() => activateSection('llm_routing', 'tasks')) // eslint-disable-line no-undef
    const select = page.locator('#rt-preset')
    await select.waitFor()
    writes = []
    await select.selectOption({ index: 1 })
    await settle()
    await shot('preset')
    assert.deepEqual(writes, [])
    await page.getByRole('button', { name: 'Apply preset now' }).click()
    await settle()
    assert.equal(writes.length, 1)
    assert.ok(writes[0][0].endsWith('/runtime-preset') && writes[0][1].preset !== 'none', JSON.stringify(writes))
  })
})
if (failed) { console.log('FAILED ' + failed); process.exit(1) }
console.log('PASS smoke_admin_saving_browser')
