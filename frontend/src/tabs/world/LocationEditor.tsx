import { StatRatesEditor } from './StatRatesEditor'
import { useCallback, useEffect, useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { apiDelete, apiGet, apiPost, apiPut } from '../../lib/api'
import { WindowGlowEditor } from './LightEditors'
import { FacadeSignsEditor } from './FacadeSigns'
import { useToast } from '../../lib/Toast'
import { UnsavedScopeProvider } from '../../lib/UnsavedScopeProvider'
import { useRecordDraft, useUnsavedScope, type SaveResult } from '../../lib/useDraft'
import { Field } from '@anima/player-ui'
import { ConfirmDialog } from '@anima/player-ui'
import { DetailToolbar } from '../../components/DetailToolbar'
import { ExportButton, PublishButton } from '../../components/ImportExport'
import { type ItemRef } from '../../lib/refs'
import { DANGER_LEVELS, GROUND_ROOM_ID, MAP3D_STYLES, TERRAIN_TYPES, floorRoomLevel, isFloorRoom, roomLabel, type Location, type Map3D, type SurfaceKind } from './worldTypes'
import { RandomEventsEditor } from './RandomEventsEditor'
import { NpcSlotsEditor } from './NpcSlotsEditor'
import { LocationGallery } from './LocationGallery'
import { BuildingModelPanel, GenerateModelButton, type GenerateModelAction } from './BuildingModelPanel'
import { RoomLayoutEditor } from './RoomLayoutEditor'
import { FloorPlanPreview } from './FloorPlanPreview'
import { PlanSplit } from './PlanSplit'
import { RoomModelAdjust } from './RoomModelAdjust'
import { useScenePreview, type ModelPlacements } from './useScenePreview'
import { newId } from './placeTypes'
import { roomsToSave, usePlaceRevision } from './placeRevision'
import { StalePlaceNotice } from './StalePlaceNotice'

// ── Location editor ────────────────────────────────────────────────────────
// Split into four tabs: General (gameplay data), 2D world (day/night
// images), 3D world (map metadata + building images + the building model
// with its tile placement) and Floor plan (room layout editor + live 3D
// preview). One draft spans all tabs — Save persists it all.

type LocTab = 'general' | '2d' | '3d' | 'floor'

interface LocationEditorProps {
  location: Location
  items: ItemRef[]
  /** All places — handed through to the gallery. */
  allLocations: Location[]
  /** Reloads the places; false = they could not be read. */
  onChanged: () => Promise<boolean>
  onDeleted: () => void
}

/**
 * "Prompt changed" marker — the server sets `prompt_changed` on a location or
 * a room whenever its image prompts really changed (a content import, an edit
 * that rewrote a prompt), which means the existing pictures no longer match
 * the text. Generating an image clears it again; this is the manual way back
 * for a flag that was set by accident.
 *
 * Backend: POST /world/locations/{id}/prompt-changed with
 * `{value: false, room_id?}` — the route can set the flag too, the UI only
 * ever clears it.
 */
export function PromptChangedBadge({
  locationId,
  roomId,
  changed,
  onCleared,
}: {
  locationId: string
  /** Empty = the location's own flag. */
  roomId?: string
  changed: boolean | undefined
  onCleared: () => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [busy, setBusy] = useState(false)
  if (!changed) return null
  const clear = async () => {
    setBusy(true)
    try {
      await apiPost(
        `/world/locations/${encodeURIComponent(locationId)}/prompt-changed`,
        { value: false, room_id: roomId || '' },
      )
      toast(t('Marked as up to date'))
      onCleared()
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="ga-form-hint" style={{
      display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap',
      margin: '4px 8px 0', padding: '4px 8px', borderRadius: 6,
      background: 'rgba(224,160,6,0.14)', border: '1px solid rgba(224,160,6,0.45)',
    }}>
      <span>⚠ {t('The image prompts changed — the pictures here are older than the text.')}</span>
      <button className="ga-btn ga-btn-sm" disabled={busy}
        onClick={() => { void clear() }}>
        {t('Mark as up to date')}
      </button>
    </div>
  )
}

export function LocationEditor({ location, items, allLocations, onChanged, onDeleted }: LocationEditorProps) {
  const { t } = useI18n()
  const { toast } = useToast()
  // Everything edits the ONE draft and only Save persists it. A reload of the places keeps the edited fields; when one
  // of them was changed elsewhere, `loaded` stays the version before that, so a save over the foreign change is refused.
  const { draft, set: setDraft, dirty, saving, save, discard, loaded, takeNext } = useRecordDraft<Location>({
    id: location.id, stored: location, save: (changed, next) => write(changed, next),
  })
  const revision = usePlaceRevision(loaded)
  /** "Reload" of the stale notice: the next state replaces the edits. */
  const reloadPlace = useCallback(() => { void takeNext(onChanged) }, [onChanged, takeNext])
  const [tab, setTab] = useState<LocTab>('general')
  // The place's own draft outlives a tab switch; what a tab keeps for itself (the gallery's tags) does not.
  const { scope: tabScope, guard: guardTab, dialog: tabDialog } = useUnsavedScope()
  // Floor-plan tab: selected room, for the model adjustment strip.
  const [floorRoomSel, setFloorRoomSel] = useState('')
  // Inline "+ Room" input — no browser prompt dialogs in this UI.
  const [newRoomName, setNewRoomName] = useState('')
  // Terrain suggestions come from the LIBRARY, with the name next to the id.
  // A hardcoded list would suggest kinds that do not exist and hide the ones
  // that do; the vocabulary stays open, so free text remains possible.
  const [terrainKinds, setTerrainKinds] = useState<SurfaceKind[]>([])
  useEffect(() => {
    apiGet<Array<{ kind?: string; name?: string; url?: string }>>(
      '/assets/surface-textures')
      .then((list) => setTerrainKinds(
        (Array.isArray(list) ? list : [])
          .filter((e) => (e?.kind || '').trim())
          .map((e) => ({ kind: e.kind!.trim(),
                         name: (e.name || '').trim() || e.kind!.trim(),
                         url: e.url || '' }))
          .sort((a, b) => a.name.localeCompare(b.name))))
      .catch(() => setTerrainKinds([]))
  }, [])
  // A terrain that names no library entry decides nothing: the server
  // resolves it to '' and the ground keeps its default kind. That used to be
  // silent — a typo just fell through to the procedural fallback and looked
  // like every other value. It is marked now (plan-grundflaeche.md § 5).
  const terrainText = (draft.terrain || '').trim().toLowerCase()
  const terrainEntry = terrainKinds.find((k) => k.kind === terrainText)
  const terrainUnknown = !!terrainText && terrainKinds.length > 0 && !terrainEntry

  useEffect(() => {
    // A floor-plan selection belongs to the previous location — never carry
    // it over.
    setFloorRoomSel('')
  }, [location.id])

  const upd = useCallback(<K extends keyof Location>(k: K, v: Location[K]) => {
    setDraft((prev) => ({ ...prev, [k]: v }))
  }, [setDraft])

  // undefined removes the key; the backend drops an all-empty map3d object
  const updMap3d = useCallback(<K extends keyof Map3D>(k: K, v: Map3D[K] | undefined) => {
    setDraft((prev) => {
      const m3 = { ...(prev.map3d || {}) }
      if (v === undefined) delete m3[k]
      else m3[k] = v
      return { ...prev, map3d: m3 }
    })
  }, [setDraft])

  const footprint = draft.map3d?.footprint || []
  const setFootprint = useCallback((idx: 0 | 1, raw: string) => {
    const n = parseInt(raw, 10)
    setDraft((prev) => {
      const cur = prev.map3d?.footprint || []
      const next = [cur[0] || 0, cur[1] || 0]
      next[idx] = Number.isFinite(n) && n > 0 ? n : 0
      const m3 = { ...(prev.map3d || {}) }
      if (!next[0] && !next[1]) delete m3.footprint
      else m3.footprint = [next[0] || 1, next[1] || 1]
      return { ...prev, map3d: m3 }
    })
  }, [setDraft])

  const write = async (changed: Partial<Location>, next: Location): Promise<SaveResult<Location>> => {
    try {
      const base = revision.base()
      const saved = await apiPut<{ revision?: string }>(`/world/locations/${encodeURIComponent(location.id)}`, {
        base_revision: base,
        name: next.name,
        description: next.description,
        rooms: roomsToSave(next.rooms),
        entry_room: next.entry_room || '',
        // Always sent, empty included: that is how the place's default door
        // is taken away again (the server normalizes it through safe_prop_id).
        default_door_prop_id: next.default_door_prop_id || '',
        default_door_style: next.default_door_style || '',
        default_window_style: next.default_window_style || '',
        danger_level: next.danger_level,
        stat_rates: next.stat_rates || [],
        indoor: next.indoor || '',
        decency: next.decency,
        style_hint: next.style_hint,
        swim_allowed: next.swim_allowed,
        // Always sent, null included: that is how the override is taken away
        // again (the server then drops the key and the world value counts).
        chattiness: next.chattiness ?? null,
        activity_hint: next.activity_hint,
        knowledge_item_id: next.knowledge_item_id,
        terrain: next.terrain,
        map3d: next.map3d,
        image_prompt_day: next.image_prompt_day,
        image_prompt_night: next.image_prompt_night,
        image_prompt_building: next.image_prompt_building,
        event_settings: next.event_settings,
        // Always sent, even as an empty list: that is how the last slot of a
        // place can be removed (the server drops the key on an empty list).
        npc_slots: next.npc_slots || [],
      })
      revision.written({ revision_before: base, revision: saved.revision })
      return {}
    } catch (e) {
      revision.failed(e)
      return { failed: Object.keys(changed) as (keyof Location)[], message: '' }
    }
  }

  // The click arms the in-app question, the dialog at the end deletes.
  const [confirmRemove, setConfirmRemove] = useState(false)
  const remove = useCallback(() => { setConfirmRemove(true) }, [])
  const doRemove = useCallback(async () => {
    setConfirmRemove(false)
    try {
      await apiDelete(`/world/locations/${encodeURIComponent(location.id)}`)
      toast(t('Deleted'))
      onDeleted()
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
  }, [location.id, onDeleted, t, toast])

  const addRoom = useCallback(() => {
    const name = newRoomName.trim()
    if (!name) return
    const id = newId()
    setDraft((prev) => {
      const rooms = [...(prev.rooms || []), { id, name, description: '' }]
      return { ...prev, rooms }
    })
    setNewRoomName('')
  }, [newRoomName, setDraft])

  const generalTab = (
    <div className="ga-form">
      <div className="ga-form-row">
        <Field label={t('Name')}>
          <input
            className="ga-input"
            value={draft.name || ''}
            onChange={(e) => upd('name', e.target.value)}
          />
        </Field>
        <Field
          label={t('Entry')}
          hint={t('Optional. Set: arrivals land in that room and one has to be there to leave. Empty: one arrives on the ground and may leave from anywhere.')}
        >
          <select
            className="ga-input"
            value={draft.entry_room || ''}
            onChange={(e) => upd('entry_room', e.target.value)}
          >
            <option value="">— {t('arrive on the ground')} —</option>
            {/* Of the reserved storey corridors ONLY the ground floor's may be
                the entry room (§ A13b) — nobody arrives in a basement
                corridor, and the server drops any other one on save. */}
            {(draft.rooms || []).filter((r) => !isFloorRoom(r.id) || floorRoomLevel(r.id) === 0).map((r) => (
              <option key={r.id || r.name} value={r.id || ''}>
                {roomLabel(r, t) || '?'}
              </option>
            ))}
          </select>
        </Field>
      </div>

      <StatRatesEditor value={draft.stat_rates || []} onChange={rates => upd('stat_rates', rates)} />

      <div className="ga-form-row">
        <Field label={t('Danger level')}
          hint={t('Used by character template rates and danger-based rules; higher = more dangerous.')}>
          <select
            className="ga-input"
            value={draft.danger_level ?? 0}
            onChange={(e) => upd('danger_level', parseInt(e.target.value, 10) || 0)}
          >
            {DANGER_LEVELS.map((d) => (
              <option key={d.value} value={d.value}>{d.value} — {t(d.label)}</option>
            ))}
          </select>
        </Field>
        <Field label={t('Chattiness')}
          hint={t('How likely a bystander chimes in on a line not addressed to them (0–1). Empty = world default from Chat settings.')}>
          <input
            className="ga-input"
            type="number"
            min={0}
            max={1}
            step={0.05}
            value={draft.chattiness ?? ''}
            onChange={(e) => upd('chattiness', e.target.value === '' ? null : Number(e.target.value))}
          />
        </Field>
      </div>

      <Field label={t('Description')}>
        <textarea
          className="ga-textarea"
          rows={2}
          value={draft.description || ''}
          onChange={(e) => upd('description', e.target.value)}
        />
      </Field>

      <div className="ga-form-row">
        <Field label={t('Indoor/Outdoor')} hint={t('Used as a coherence hint for event generation and storyteller narration.')}>
          <select
            className="ga-input"
            value={draft.indoor || ''}
            onChange={(e) => upd('indoor', e.target.value)}
          >
            <option value="">{t('— not set —')}</option>
            <option value="indoor">{t('Indoor')}</option>
            <option value="outdoor">{t('Outdoor')}</option>
          </select>
        </Field>
        <Field label={t('Decency')} hint={t('Hard rule: public requires top+bottom covered. private allows nudity when alone/intimate. nude_ok always allows.')}>
          <select
            className="ga-input"
            value={draft.decency || ''}
            onChange={(e) => upd('decency', (e.target.value || '') as Location['decency'])}
          >
            <option value="">{t('— inherit / default public —')}</option>
            <option value="public">public</option>
            <option value="private">private</option>
            <option value="nude_ok">nude_ok</option>
          </select>
        </Field>
        <Field label={t('Knowledge item')} hint={t('Item that grants knowledge of this location.')}>
          <select
            className="ga-input"
            value={draft.knowledge_item_id || ''}
            onChange={(e) => upd('knowledge_item_id', e.target.value)}
          >
            <option value="">— {t('none')} —</option>
            {items.map((it) => (
              <option key={it.id} value={it.id}>
                {it.name || it.id}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <div className="ga-form-row">
        <Field label={t('Style hint')} hint={t('Soft suggestion for the LLM (e.g. business, elegant, casual). No code effect.')}>
          <input
            className="ga-input"
            list="style-hint-options"
            value={draft.style_hint || ''}
            onChange={(e) => upd('style_hint', e.target.value)}
          />
        </Field>
        <Field label={t('Swim allowed')} hint={t('If true, top/bottom can be replaced by swimwear when the character is wet.')}>
          <label className="ga-form-check">
            <input
              type="checkbox"
              checked={!!draft.swim_allowed}
              onChange={(e) => upd('swim_allowed', e.target.checked)}
            />
            <span>{t('Allow swimwear when wet')}</span>
          </label>
        </Field>
        <Field label={t('Activity hint')} hint={t('Free-text: what people usually do here. Goes to the LLM as inspiration.')}>
          <textarea
            className="ga-textarea"
            rows={2}
            value={draft.activity_hint || ''}
            onChange={(e) => upd('activity_hint', e.target.value)}
          />
        </Field>
      </div>

      <div className="ga-form-section-label">{t('NPC slots')}</div>
      <NpcSlotsEditor
        locationId={location.id}
        rooms={draft.rooms || []}
        value={draft.npc_slots}
        onChange={(slots) => upd('npc_slots', slots)}
      />

      <div className="ga-form-section-label">{t('Random events')}</div>
      <RandomEventsEditor
        value={draft.event_settings}
        onChange={(es) => upd('event_settings', es)}
      />

      {/* Rooms list intentionally omitted — the location tree on the
          left already shows the rooms below the location, no need to
          duplicate them here. The "+ Room" action stays so new rooms
          can be added from the location editor. */}
      <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
        <input
          className="ga-input"
          style={{ maxWidth: 220 }}
          value={newRoomName}
          placeholder={t('Room name')}
          onChange={(e) => setNewRoomName(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') addRoom() }}
        />
        <button
          className="ga-btn ga-btn-sm"
          disabled={!newRoomName.trim()}
          onClick={addRoom}
        >
          + {t('Room')}
        </button>
      </div>
    </div>
  )

  const tab2d = (
    <div className="ga-form">
      <div className="ga-form-section-label">{t('Image prompts')}</div>
      <div className="ga-form-row">
        <Field label={t('Day prompt')} help="image_prompt">
          <textarea
            className="ga-textarea"
            rows={4}
            value={draft.image_prompt_day || ''}
            onChange={(e) => upd('image_prompt_day', e.target.value)}
          />
        </Field>
        <Field label={t('Night prompt')} help="image_prompt">
          <textarea
            className="ga-textarea"
            rows={4}
            value={draft.image_prompt_night || ''}
            onChange={(e) => upd('image_prompt_night', e.target.value)}
          />
        </Field>
      </div>
      <LocationGallery
        mode="2d"
        locationId={location.id}
        location={location}
        room={null}
        allLocations={allLocations}
      />
    </div>
  )

  // ONE scene recipe for the whole editor: the floor-plan preview renders its
  // primitives, the 2D editor its per-room block — and the 3D model panel its
  // building placement spec, so the model tab and the floor plan cannot show
  // the same model differently (user finding 2026-07-28).
  // Which stored building model the 3D panel previews ('' = the active
  // one) — the scene recipe is computed for THAT file, so the placement
  // dials of a non-active model move the model they belong to.
  const [previewModelFile, setPreviewModelFile] = useState('')
  // Unsaved placements of the models ('' = the building): the scene preview shows them.
  const [placements, setPlacements] = useState<ModelPlacements>({})
  const showPlacement = useCallback((roomId: string, changes: ModelPlacements[string] | null) => {
    setPlacements((cur) => {
      if (!changes && !(roomId in cur)) return cur
      const next = { ...cur }
      if (changes) next[roomId] = changes
      else delete next[roomId]
      return next
    })
  }, [])
  const showBuildingPlacement = useCallback(
    (changes: ModelPlacements[string] | null) => showPlacement('', changes), [showPlacement])
  const { scene, error: sceneError } = useScenePreview(
    location.id, draft.rooms || [], draft.map3d,
    draft.terrain || '', previewModelFile, placements)
  // The building model panel owns the mesh generation (dialog, pending state,
  // reload); its button sits in the "Building images" action row — with the
  // images it meshes — so the panel hands the action up and the gallery
  // renders it.
  const [generateModel, setGenerateModel] = useState<GenerateModelAction | null>(null)

  const tab3d = (
    <div className="ga-form">
      {/* Two columns: metadata + building images left, the whole building
          model panel right. */}
      <div className="ga-loc-twocol">
        <div className="ga-form" style={{ gap: 6 }}>
      <WindowGlowEditor value={draft.map3d?.window_glow} onChange={(v) => updMap3d('window_glow', v)} />
      <FacadeSignsEditor signs={draft.map3d?.facade_signs ?? []} wallsPath={`/world/locations/${location.id}/walls`}
        revision={JSON.stringify([location.map3d, location.rooms?.length])}
        onChange={(v) => updMap3d('facade_signs', v.length ? v : undefined)} />
      <div className="ga-form-section-label">{t('Map metadata (3D clients)')}</div>
      {/* 3-column grid; the building prompt spans 2×2 cells next to the
          figure-scale field, the remaining fields flow around it. */}
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 12, alignItems: 'start' }}>
        <Field label={t('Terrain')}
          hint={terrainUnknown
            ? (
              <span className="ga-field-warn">
                {t('No surface-texture entry with this id — the ground falls back to the default kind. Pick a listed id or create the surface in Assets.')}
              </span>
            )
            : terrainEntry?.name
              || t('Ground type of this map cell — a surface-texture id. Free text; without it, clients guess from the name.')}>
          <input
            className="ga-input"
            list="terrain-type-options"
            value={draft.terrain || ''}
            placeholder={t('auto (from name)')}
            onChange={(e) => upd('terrain', e.target.value)}
          />
          <datalist id="terrain-type-options">
            {terrainKinds.map((k) => (
              <option key={k.kind} value={k.kind} label={k.name} />
            ))}
            {/* Kinds the library has no entry for yet still make sense as a
                suggestion — the vocabulary is open by contract (§ A9). */}
            {TERRAIN_TYPES.filter((v) => !terrainKinds.some((k) => k.kind === v))
              .map((v) => <option key={v} value={v} />)}
          </datalist>
        </Field>
        <Field label={t('Footprint (W × D)')} hint={t('Building base size in map grid cells.')}>
          <div style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
            <input
              className="ga-input"
              type="number"
              min={1}
              style={{ width: 70 }}
              value={footprint[0] || ''}
              placeholder="1"
              onChange={(e) => setFootprint(0, e.target.value)}
            />
            <span>×</span>
            <input
              className="ga-input"
              type="number"
              min={1}
              style={{ width: 70 }}
              value={footprint[1] || ''}
              placeholder="1"
              onChange={(e) => setFootprint(1, e.target.value)}
            />
          </div>
        </Field>
        {/* "Rotation on tile (°)" (map3d.rotation) is GONE with v6 Nr. 10:
            it turned the building mesh around the same axis the model
            sidecar's own orientation fix already turns, so it duplicated a
            dial instead of adding one. The location is turned by its anchor
            pin, the mesh by its sidecar fix. */}
        <Field label={t('Floors')} hint={t('Procedural fallback only (no building model). Empty = derived from the floor plan (highest level + 1).')}>
          <input
            className="ga-input"
            type="number"
            min={1}
            value={draft.map3d?.floors ?? ''}
            placeholder={(() => {
              // Derived from the room layouts: highest above-ground level + 1
              // (matches the worldmap fallback the 3D client receives).
              const levels = (draft.rooms || [])
                .filter((r) => r.layout)
                .map((r) => r.layout?.level || 0)
                .filter((l) => l >= 0)
              return levels.length
                ? `${t('auto')} (${Math.max(...levels) + 1})`
                : t('auto')
            })()}
            onChange={(e) => {
              const n = parseInt(e.target.value, 10)
              updMap3d('floors', Number.isFinite(n) && n > 0 ? n : undefined)
            }}
          />
        </Field>
        <Field label={t('Storey height (m)')} hint={t('The height of ONE storey in REAL metres — a normal room is 2.5 to 3. It stacks the floor-plan levels; the world height follows from the plan width like every other length.')}>
          <input
            className="ga-input"
            type="number"
            min={0.5}
            max={50}
            step={0.1}
            value={draft.map3d?.storey_height_m ?? ''}
            placeholder="3"
            onChange={(e) => {
              const n = parseFloat(e.target.value)
              updMap3d('storey_height_m', Number.isFinite(n) && n > 0 ? n : undefined)
            }}
          />
        </Field>
        <div style={{ gridColumn: 'span 2', gridRow: 'span 2' }}>
          <Field label={t('Building prompt')} help="image_prompt">
            <textarea
              className="ga-textarea"
              rows={6}
              value={draft.image_prompt_building || ''}
              onChange={(e) => upd('image_prompt_building', e.target.value)}
            />
          </Field>
        </div>
        <Field label={t('Building style')} hint={t('Procedural fallback only — used by 3D clients when the location has NO building model. Free text; suggestions provided.')}>
          <input
            className="ga-input"
            list="map3d-style-options"
            value={draft.map3d?.style || ''}
            placeholder={t('auto')}
            onChange={(e) => updMap3d('style', e.target.value.trim() ? e.target.value : undefined)}
          />
          <datalist id="map3d-style-options">
            {MAP3D_STYLES.map((v) => (
              <option key={v} value={v} />
            ))}
          </datalist>
        </Field>
        <Field label={t('Building color')} hint={t('Base color for procedural buildings (hex).')}>
          <div style={{ display: 'flex', gap: 4 }}>
            <input
              type="color"
              value={draft.map3d?.color || '#8fa3b0'}
              onChange={(e) => updMap3d('color', e.target.value)}
            />
            <input
              className="ga-input"
              value={draft.map3d?.color || ''}
              placeholder="#8fa3b0"
              onChange={(e) => updMap3d('color', e.target.value.trim() ? e.target.value.trim() : undefined)}
            />
          </div>
        </Field>
      </div>

          <div className="ga-form-section-label">{t('Building images')}</div>
          <LocationGallery
            mode="3d"
            locationId={location.id}
            location={location}
            room={null}
            allLocations={allLocations}
            extraActions={generateModel ? <GenerateModelButton action={generateModel} /> : null}
          />
        </div>
        <BuildingModelPanel
          locationId={location.id}
          map3d={draft.map3d}
          scene={scene}
          onPreviewFileChange={setPreviewModelFile}
          onPlacement={showBuildingPlacement}
          onGenerateAction={setGenerateModel}
          onHullStarted={(answer) => {
            revision.written(answer)
            if (answer.hull_description) updMap3d('hull_description', answer.hull_description)
          }}
        />
      </div>
    </div>
  )

  // Calibration figure (§ B2a): the fixed 1.70 m reference standing in the
  // room whose width_m / walk_y are being dialed. Its spot is UI state — a
  // click on the 2D plan moves it, nothing is persisted.
  const [calibration, setCalibration] = useState<
    { roomId: string; at?: [number, number] } | null>(null)
  useEffect(() => {
    // Selecting another room ends the calibration of the previous one.
    setCalibration((cur) => (cur && cur.roomId === floorRoomSel ? cur : null))
  }, [floorRoomSel])
  // Preview pose per marker id (plan-posen-plaetze.md § 4): which pose of
  // the place type the 3D preview figures play. VIEW state shared by the
  // marker strip (writes) and the preview (reads); nothing is persisted and
  // an unlisted marker plays its group's default.
  const [previewPose, setPreviewPose] = useState<Record<string, string>>({})

  // The model-calibration strip belongs to a ROOM with a diorama. The yard is
  // the location surface and has neither (§ A13a), a storey corridor is the
  // complement of its rooms and has neither (§ A13b), so selecting either
  // shows no strip at all.
  const floorSelRoom = (draft.rooms || []).find((r) => r.id === floorRoomSel
    && r.id !== GROUND_ROOM_ID && !isFloorRoom(r.id))
  // Its fields stand in the inspector's Room panel (`modelSlot`, null while another panel is open); a room with unsaved
  // values keeps its strip when another one is selected.
  const [modelSlot, setModelSlot] = useState<HTMLElement | null>(null)
  const [unsavedModels, setUnsavedModels] = useState<string[]>([])
  const markModelRoom = useCallback((roomId: string, unsaved: boolean) => {
    setUnsavedModels((cur) => (cur.includes(roomId) === unsaved ? cur
      : unsaved ? [...cur, roomId] : cur.filter((id) => id !== roomId)))
  }, [])
  const modelRooms = (draft.rooms || []).filter((r) => r.id && (r.id === floorSelRoom?.id || unsavedModels.includes(r.id)))
  const tabFloor = (
    <div className="ga-form">
      {/* THE PLACE'S OWN DOOR MOVED INTO THE PLAN (§ W3). It used to stand
          here as a full-width row above everything — one select, the whole
          width of the page, above a plan that had none to spare. It is a
          setting OF this floor plan (the fallback every door opening on it
          inherits), so it now lives in the inspector's Doors & windows panel, handed down
          as `onDefaultDoorProp`. */}
      <PlanSplit
        sideLabel={t('3D')}
        main={(
        <>
        <RoomLayoutEditor
          onReload={onChanged}
          revision={revision}
          rooms={draft.rooms || []}
          onChange={(rooms) => upd('rooms', rooms)}
          locationId={location.id}
          map3d={draft.map3d}
          onMap3d={updMap3d}
          // The STORED position, not the draft's: placing happens on the map
          // tab, and the boundary editor states which of the two things the
          // green polygon currently is (covered ground vs. the shape a
          // placement will lay down).
          placedOnMap={typeof location.pos_x === 'number'
            && Number.isFinite(location.pos_x)
            && typeof location.pos_z === 'number'
            && Number.isFinite(location.pos_z)}
          fenced={location.fenced}
          onSelectRoom={setFloorRoomSel}
          scene={scene}
          calibrationRoomId={calibration?.roomId || ''}
          onCalibrationAt={(at) => setCalibration((cur) => (cur ? { ...cur, at } : cur))}
          previewPose={previewPose}
          onPreviewPose={(id, pose) => setPreviewPose((cur) => ({ ...cur, [id]: pose }))}
          unsaved={dirty}
          defaultWindowStyle={draft.default_window_style || ''}
          onDefaultWindowStyle={(id) => setDraft((prev) => ({ ...prev, default_window_style: id }))}
          defaultDoorStyle={draft.default_door_style || ''}
          defaultDoorPropId={draft.default_door_prop_id || ''}
          onDefaultDoorProp={(id, style) => setDraft((prev) => ({ ...prev, default_door_prop_id: id, default_door_style: style }))}
        >
          <div ref={setModelSlot} />
        </RoomLayoutEditor>
        {modelRooms.map((room) => (
          <RoomModelAdjust
            key={`${location.id}/${room.id}`}
            locationId={location.id}
            roomId={room.id || ''}
            roomName={room.name || room.id || ''}
            slot={room.id === floorSelRoom?.id ? modelSlot : null}
            onDirty={markModelRoom}
            onPlacement={showPlacement}
            calibration={calibration?.roomId === room.id}
            onCalibration={(on) => setCalibration(
              // Start on the diorama's own anchor, so switching the figure on does not move it — and the X/Y dials
              // have a value from the first moment. METRES from the room's min corner (v6 Nr. 2), or its centre.
              on && room.id
                ? { roomId: room.id,
                    at: (room.layout?.model_at as [number, number])
                      || [(room.layout?.w || 0) / 2, (room.layout?.d || 0) / 2] }
                : null)}
            calibrationAt={calibration?.roomId === room.id ? calibration?.at : undefined}
            roomSizeM={[room.layout?.w || 0, room.layout?.d || 0]}
            onCalibrationAt={(at) => setCalibration((cur) => (cur ? { ...cur, at } : cur))}
          />
        ))}
        </>
        )}
        side={(
        <FloorPlanPreview
          locationId={location.id}
          rooms={draft.rooms || []}
          map3d={draft.map3d}
          storeyHeightM={draft.map3d?.storey_height_m}
          onStoreyHeight={(v) => updMap3d('storey_height_m', v)}
          scene={scene}
          sceneError={sceneError}
          calibration={calibration}
          previewPose={previewPose}
        />
        )}
      />
    </div>
  )

  return (
    <>
      <DetailToolbar
        iconOnly
        title={location.name}
        onSave={() => { void save().then((ok) => { if (ok) void onChanged() }) }}
        onDiscard={discard}
        saving={saving}
        dirty={dirty}
        onDelete={remove}
        extra={
          <>
            <ExportButton
              iconOnly
              endpoint={`/world/locations/${encodeURIComponent(location.id)}/export`}
              filename={`location_${location.id}.zip`}
            />
            <PublishButton
              iconOnly
              packType="location"
              entityId={location.id}
              defaultName={location.name || location.id}
            />
          </>
        }
        tabs={([
          { id: 'general', label: 'General' },
          { id: '2d', label: '2D world' },
          { id: '3d', label: '3D world' },
          { id: 'floor', label: 'Floor plan' },
        ] as Array<{ id: LocTab; label: string }>).map((tb) => (
          <button
            key={tb.id}
            type="button"
            className={`ga-btn ga-btn-sm${tab === tb.id ? ' ga-btn-primary' : ''}`}
            onClick={() => { if (tb.id !== tab) guardTab(() => setTab(tb.id)) }}
          >
            {t(tb.label)}
          </button>
        ))}
      />
      <StalePlaceNotice stale={revision.stale} onReload={reloadPlace} />
      <PromptChangedBadge
        locationId={location.id}
        changed={location.prompt_changed}
        onCleared={onChanged}
      />
      <UnsavedScopeProvider scope={tabScope}>
        {tab === 'general' ? generalTab
          : tab === '2d' ? tab2d
          : tab === '3d' ? tab3d
          : tabFloor}
      </UnsavedScopeProvider>
      {tabDialog}

      <ConfirmDialog
        open={confirmRemove}
        title={t('Delete location')}
        message={t('Location "{name}" is deleted with all its rooms; characters standing there lose their place.')
          .replace('{name}', location.name)}
        confirmLabel={t('Delete')}
        danger
        onConfirm={() => { void doRemove() }}
        onClose={() => setConfirmRemove(false)}
      />
    </>
  )
}
