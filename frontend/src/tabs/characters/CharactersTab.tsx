import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet, apiPost, apiPut, apiDelete } from '../../lib/api'
import { setUnsavedGuard } from '../../lib/unsavedGuard'
import { useToast } from '../../lib/Toast'
import { DetailToolbar } from '../../components/DetailToolbar'
import { ExportButton, PublishButton } from '../../components/ImportExport'
import {
  loadCharacters,
  loadLocations,
  type CharacterRef,
  type LocationRef,
  type RoomRef,
} from '../../lib/refs'
import { SoulEditor } from '@anima/player-ui'
import { ImagegenOverrideFields } from './ImagegenOverrideFields'
import { GalleryTab } from './GalleryTab'
import { ExpressionsTab } from './ExpressionsTab'
import { type TmplSection } from '@anima/player-ui'
import { TemplateTab, useExpressionSets } from '@anima/player-ui'
import { BodyEditor } from '@anima/player-ui'
import { StatsPanel } from './StatsPanel'
import { TtsConfigPanel } from './TtsConfigPanel'
import { FieldModel3D } from './FieldModel3D'
import { Model3DDetails } from './Model3DSidePanels'
import { FieldModelRefs } from './FieldModelRefs'
import { FieldFigure } from './FieldFigure'
import { FieldBaseBody } from './FieldBaseBody'
import { FieldHairstyles } from './FieldHairstyles'
import { TemplateSelector } from './TemplateSelector'
import { tmplText, type DynamicData } from '@anima/player-ui'
import { SecretsEditor } from './SecretsEditor'
import { SkillsTab, type PanelTabInfo } from './SkillsTab'
import { WardrobeTab } from './WardrobeTab'
import { KnownLocationsEditor } from './KnownLocationsEditor'
import { RelationshipAddresses } from './RelationshipAddresses'
import { PackagePanel } from './PackagePanel'
import { NewCharacterDialog } from './NewCharacterDialog'
import { NewNpcDialog } from './NewNpcDialog'
import { FieldSet } from './FieldSet'
import { PlacementEditor } from './PlacementEditor'
import { ActivityHomeTab } from './ActivityHomeTab'
import { CharacterListPanel } from './CharacterListPanel'
import {
  CONFIG_TARGET,
  IMAGEGEN_TARGET,
  PROFILE_TARGET,
  bodyTarget,
  emptyFields,
  pendingFieldCount,
  queueFields,
  targetPatch,
  toSaveBody,
  type PendingFields,
} from './pendingFields'

/**
 * Game-Admin "Characters" tab — list-detail like Activities / Rules /
 * States / Items. Per-character live state (location, room, activity,
 * feeling) lives here. Template-switch and full profile editing stay
 * in their existing flows; this tab is for the lightweight overrides
 * an admin needs day-to-day.
 */

export interface CurrentLocation {
  character: string
  current_location: string
  current_location_id: string
  current_activity: string
  current_room: string
  current_room_name: string
  /** A dormant linked member shows its family's ONE place — the place of the
   *  member standing in the world, named here ("" otherwise). */
  synced_with?: string
}

export interface DraftPlacement {
  locationId: string
  roomId: string
  activity: string
  feeling: string
}

export interface ScheduleSlot {
  hour: number
  location: string
  role: string
  sleep: boolean
}

// Special tabs with a dedicated UI (not plain template field sections). The
// field tabs (General/Appearance/Config/…) come generically from `template.tabs`
// (column layout) and are hooked in before these — see fieldTabs.
// The "Image" field tab (template `image_settings`) is placed directly behind
// the "Appearance" field tab in the subTabs build. "Current state"/"Preferences" are no longer tabs of their
// own: the placement lives in General col3, the dressing preference in "Properties".
const SPECIAL_TABS: Array<{ id: string; label: string }> = [
  { id: 'soul', label: 'Soul' },
  { id: 'gallery', label: 'Gallery' },
  { id: 'expressions', label: 'Expressions' },
  { id: 'home', label: 'Activity & Home' },
  { id: 'locations', label: 'Locations' },
  { id: 'relationships', label: 'Relationships' },
  { id: 'skills', label: 'Skills' },
  { id: 'wardrobe', label: 'Wardrobe' },
  // The hairstyles (plan 2026-11-12-unified-worn-pieces Task 14, Ruling P2): directly after the Wardrobe.
  { id: 'hairstyles', label: 'Hairstyles' },
  { id: 'secrets', label: 'Secrets' },
]

/** Sub-tab id prefix of a package panel that is a character tab of its own
 *  (GET /characters/{c}/panel-tabs; docs/plugins.md → "Character panels"). */
const PANEL_TAB = 'pkg:'

interface TmplSectionRaw extends TmplSection {
  special?: unknown
  column?: number
  row?: number
}
interface TmplTabRaw {
  [k: string]: unknown
  id: string
  label?: string
  label_de?: string
  columns?: number[]
  special?: unknown
}

// A section is generically renderable when it is NOT a special panel and has
// at least one editable field (no soul `source_file`, not readonly-only like
// the "Current state" section).
function sectionIsGeneric(s: TmplSectionRaw): boolean {
  if (s.special) return false
  const fs = (s.fields || []).filter((f) => f.editor_visible !== false && !f.source_file)
  return fs.some((f) => !f.readonly)
}

// Special sections this editor can render (keys of `specialSlots` below).
// A tab made up ONLY of special sections — like the 3D tab — is visible
// exactly when its sections have a slot here; without this it would be
// filtered out as "no generic fields".
const SPECIAL_SLOTS = new Set([
  'placement', 'body_editor', 'pose_ref', 'model3d_gen', 'figure', 'base_body',
  'stats', 'tts_config', 'model3d_animations', 'model3d_extensions', 'model3d_generation',
  'imagegen_override',
])

function sectionIsRenderable(s: TmplSectionRaw): boolean {
  if (s.special) return SPECIAL_SLOTS.has(String(s.special))
  return sectionIsGeneric(s)
}

export function CharactersTab() {
  const { t, lang } = useI18n()
  const { toast } = useToast()
  const [characters, setCharacters] = useState<CharacterRef[]>([])
  const [locations, setLocations] = useState<LocationRef[]>([])
  const [selected, setSelected] = useState<string>('')
  const [current, setCurrent] = useState<CurrentLocation | null>(null)
  const [currentFeeling, setCurrentFeeling] = useState<string>('')
  const [draft, setDraft] = useState<DraftPlacement | null>(null)
  const [saving, setSaving] = useState(false)
  // ── THE DRAFT (2026-08-30) ───────────────────────────────────────────────
  // Every template-field edit of this character, waiting for one explicit
  // Save. Keyed by STORE ("profile" / "config" / "imagegen" / "body:<slot>")
  // and merged field by field — see `pendingFields` for the rules. The
  // placement below (`draft`) is the same idea, older and shaped by its three
  // routes; both feed the one Save and the one dirty count.
  const [buf, setBuf] = useState<PendingFields>(emptyFields)
  /** The Discard button's second click (no `window.confirm` in this UI). */
  const [discardArmed, setDiscardArmed] = useState(false)
  /** Bumped by a Discard. The field tab remounts on it, so text a user typed
   *  but never blurred — it never reached the buffer — goes back to the
   *  server's value as well. */
  const [discardSignal, setDiscardSignal] = useState(0)
  /** Bumped by a SUCCESSFUL Save. Panels that show STORED server values —
   *  the image-override record behind the backend globs — read them again
   *  on it, because the buffer they showed over them is gone. */
  const [savedSignal, setSavedSignal] = useState(0)
  /** The character the selection wants to move to while the draft is full.
   *  Answered with real UI, never with window.confirm. */
  const [leaveTo, setLeaveTo] = useState<string | null>(null)
  /** How much is unsaved, readable from an event handler without making every
   *  handler depend on the count (the guards below are registered once). */
  const dirtyRef = useRef(0)
  /** A package panel's card draft (PackagePanel `onDirty`): saved by the
   *  panel's own button, not by this sheet's Save — so it is not part of
   *  `dirtyCount`, but every guard below counts it. */
  const [panelDirty, setPanelDirty] = useState(false)
  /** `panelDirty` for handlers that run after an await (a panel action's
   *  `open_character` result). */
  const panelDirtyRef = useRef(false)
  panelDirtyRef.current = panelDirty
  /** The sub-tab a switch wants to open while a package card draft is open —
   *  the sheet's own buffer survives a sub-tab switch, the card draft does not
   *  (the panel unmounts). Answered in the same dialog as `leaveTo`. */
  const [leaveSubTab, setLeaveSubTab] = useState<string | null>(null)
  /** The sub-tab a panel's `open_character` opens once the character switch
   *  it started goes through (`goTo`); cleared by "Stay". */
  const leaveToSubTab = useRef<string | null>(null)
  // Per-character config (chat_mode, behavior toggles, …).
  const [cfg, setCfg] = useState<Record<string, unknown>>({})
  const [savingField, setSavingField] = useState<string>('')
  const [subTab, setSubTab] = useState<string>('general')
  // Resolved template of the selected character — the source of the generic
  // field sections (Identity/Appearance/Behavior/…).
  const [template, setTemplate] = useState<{ sections?: TmplSectionRaw[]; tabs?: TmplTabRaw[]; features?: Record<string, boolean> } | null>(null)
  const [templateId, setTemplateId] = useState<string>('')
  // Dynamic TTS option lists (Others tab) — loaded once on mount.
  const [ttsVoices, setTtsVoices] = useState<Array<{ value: string; label: string }>>([])
  const [ttsSpeakers, setTtsSpeakers] = useState<Array<{ value: string; label: string }>>([])
  // Seasons of the world calendar — the option source of `season_day` fields.
  const [seasons, setSeasons] = useState<Array<{ value: string; label: string; days: number }>>([])
  // Activity & Home: home/sleep location + daily rhythm (grid is self-managed).
  const [homeLoc, setHomeLoc] = useState<{ home_location: string; home_room: string }>({
    home_location: '',
    home_room: '',
  })
  const [schedule, setSchedule] = useState<{ enabled: boolean; slots: ScheduleSlot[] }>({
    enabled: false,
    slots: [],
  })
  const [homeLoading, setHomeLoading] = useState(false)
  // "New character" dialog — open state only; the dialog manages its own form.
  const [creating, setCreating] = useState(false)
  // "New NPC" dialog — same deal; it runs the temporary-NPC pipeline itself.
  const [creatingNpc, setCreatingNpc] = useState(false)
  const [confirmDel, setConfirmDel] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [confirmWipe, setConfirmWipe] = useState(false)
  const [wiping, setWiping] = useState(false)
  // "Fresh start" dialog: open state, the intro text, and the running flag.
  const [freshOpen, setFreshOpen] = useState(false)
  const [freshIntro, setFreshIntro] = useState('')
  const [freshing, setFreshing] = useState(false)
  // Leader whose MIND a linked body shares ('' = not linked). Fetched when a
  // wipe/fresh-start confirmation opens: memories, thoughts, secrets and the
  // diary are the leader's and stay (ruling R3 of the linked characters).
  const [mindOwner, setMindOwner] = useState('')
  useEffect(() => {
    setMindOwner('')
    if (!selected || !(confirmWipe || freshOpen)) return
    let alive = true
    apiGet<{ leader?: string }>(`/characters/${encodeURIComponent(selected)}/link`)
      .then(s => { if (alive) setMindOwner(s?.leader || '') })
      .catch(() => { /* no link info: the plain confirmation stays */ })
    return () => { alive = false }
  }, [selected, confirmWipe, freshOpen])
  const [consolidating, setConsolidating] = useState(false)
  // Package panels that are a sub-tab of their own (hidden ones included —
  // the Skills tab points at them). The previous list stays until the next
  // one arrives, so a character switch keeps an open panel tab.
  const [panelTabs, setPanelTabs] = useState<PanelTabInfo[]>([])
  const [panelTabsRev, setPanelTabsRev] = useState(0)
  useEffect(() => {
    if (!selected) return
    let alive = true
    apiGet<{ tabs?: PanelTabInfo[] }>(
      `/characters/${encodeURIComponent(selected)}/panel-tabs?lang=${encodeURIComponent(lang)}`)
      .then((d) => { if (alive) setPanelTabs(d.tabs || []) })
      .catch(() => { if (alive) setPanelTabs([]) })
    return () => { alive = false }
  }, [selected, lang, panelTabsRev])

  useEffect(() => {
    loadCharacters().then(setCharacters).catch(() => setCharacters([]))
    loadLocations().then(setLocations).catch(() => setLocations([]))
    apiGet<{ voices?: Array<{ value: string; label: string }> }>('/tts/voices')
      .then((d) => setTtsVoices(d.voices || []))
      .catch(() => setTtsVoices([]))
    apiGet<{ speakers?: Array<{ value: string; label: string }> }>('/tts/speakers')
      .then((d) => setTtsSpeakers(d.speakers || []))
      .catch(() => setTtsSpeakers([]))
  }, [])

  // The world calendar — no own endpoint, the game clock already ships it, and
  // it carries the season NAMES localized for `lang`. A world without a
  // calendar simply offers no seasons.
  useEffect(() => {
    let cancelled = false
    apiGet<{ calendar?: { seasons?: Array<{ key: string; name: string; days: number }> } }>(
      `/world/game-time?lang=${encodeURIComponent(lang)}`,
    )
      .then((d) => {
        if (cancelled) return
        setSeasons(
          (d.calendar?.seasons || []).map((s) => ({
            value: s.key,
            label: s.name || s.key,
            days: s.days,
          })),
        )
      })
      .catch(() => {
        if (!cancelled) setSeasons([])
      })
    return () => {
      cancelled = true
    }
  }, [lang])

  // A template can switch the whole activity/home subject off — the same
  // truth the sub-tab gate below uses. Kept here as well because `subTab`
  // survives a character switch: selecting a temporary NPC while the tab was
  // open would otherwise fetch its home/schedule for one commit, before the
  // reset effect moves the selection to an existing tab.
  const homeGateOk = (template?.features || {}).activity_home_enabled !== false

  // Load home location + daily rhythm when the Activity & Home tab opens.
  useEffect(() => {
    if (subTab !== 'home' || !selected || !homeGateOk) return
    let cancelled = false
    setHomeLoading(true)
    ;(async () => {
      try {
        const [home, sched] = await Promise.all([
          apiGet<{ home_location?: string; home_room?: string }>(
            `/characters/${encodeURIComponent(selected)}/home-location`,
          ),
          apiGet<{ schedule?: { enabled?: boolean; slots?: ScheduleSlot[] } }>(
            `/scheduler/daily-schedule?character=${encodeURIComponent(selected)}`,
          ),
        ])
        if (cancelled) return
        setHomeLoc({
          home_location: home.home_location || '',
          home_room: home.home_room || '',
        })
        setSchedule({
          enabled: !!sched.schedule?.enabled,
          slots: (sched.schedule?.slots || []).map((s) => ({
            hour: Number(s.hour) || 0,
            location: s.location || '',
            role: s.role || '',
            sleep: !!s.sleep,
          })),
        })
      } catch (e) {
        if (!cancelled) toast(t('Failed to load') + ': ' + (e as Error).message, 'error')
      } finally {
        if (!cancelled) setHomeLoading(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [selected, subTab, homeGateOk, t, toast])

  const reloadAbortRef = useRef<AbortController | null>(null)
  const reloadSeqRef = useRef(0)

  useEffect(() => {
    return () => {
      reloadAbortRef.current?.abort()
    }
  }, [])

  const reloadCurrent = useCallback(
    async (name: string) => {
      reloadAbortRef.current?.abort()
      reloadAbortRef.current = null
      const seq = ++reloadSeqRef.current
      setCurrent(null)
      setCurrentFeeling('')
      setDraft(null)
      setTemplate(null)
      setTemplateId('')
      if (!name) return
      const ctrl = new AbortController()
      reloadAbortRef.current = ctrl
      try {
        const [loc, feel, cfgResp, profResp] = await Promise.all([
          apiGet<CurrentLocation>(`/characters/${encodeURIComponent(name)}/current-location`, { signal: ctrl.signal }),
          apiGet<{ current_feeling?: string }>(`/characters/${encodeURIComponent(name)}/current-feeling`, { signal: ctrl.signal }),
          apiGet<{ config?: Record<string, unknown> }>(`/characters/${encodeURIComponent(name)}/config`, { signal: ctrl.signal }),
          apiGet<{ profile?: Record<string, unknown> }>(`/characters/${encodeURIComponent(name)}/profile`, { signal: ctrl.signal }),
        ])
        if (seq !== reloadSeqRef.current || ctrl.signal.aborted) return
        setCurrent(loc)
        setCurrentFeeling(feel.current_feeling || '')
        const config = cfgResp.config || {}
        setCfg(config)
        // Load the template (generic field sections)
        const tmplId = String(profResp.profile?.template || '')
        setTemplateId(tmplId)
        if (tmplId) {
          apiGet<{ sections?: TmplSectionRaw[]; tabs?: TmplTabRaw[]; features?: Record<string, boolean> }>(
            `/templates/${encodeURIComponent(tmplId)}`,
            { signal: ctrl.signal },
          )
            .then((tmpl) => {
              if (seq === reloadSeqRef.current && !ctrl.signal.aborted) setTemplate(tmpl)
            })
            .catch(() => {
              if (seq === reloadSeqRef.current && !ctrl.signal.aborted) setTemplate(null)
            })
        }
        setDraft({
          locationId: loc.current_location_id || '',
          roomId: loc.current_room || '',
          activity: loc.current_activity || '',
          feeling: feel.current_feeling || '',
        })
      } catch (e) {
        if ((e as Error)?.name === 'AbortError' || ctrl.signal.aborted || seq !== reloadSeqRef.current) return
        toast(t('Failed to load') + ': ' + (e as Error).message, 'error')
      }
    },
    [t, toast],
  )

  const goTo = useCallback(
    (name: string) => {
      setLeaveTo(null)
      setConfirmDel(false)
      setSelected(name)
      reloadCurrent(name)
      if (leaveToSubTab.current) setSubTab(leaveToSubTab.current)
      leaveToSubTab.current = null
    },
    [reloadCurrent],
  )

  /** Open another character — asking first when the sheet still holds a draft.
   *  A character switch never leaves this tab, so the shell's guard
   *  (`lib/unsavedGuard`) never sees it: that question has to be ours.
   *  Selecting the character that is already open is not a navigation. */
  const onSelect = useCallback(
    (name: string) => {
      if (dirtyRef.current > 0 && name !== selected) {
        setLeaveTo(name)
        return
      }
      goTo(name)
    },
    [goTo, selected],
  )

  // Delete the character completely (DELETE /characters/{name}). In-app confirmation.
  // Run the full memory consolidation for this character right now (test the
  // per-NPC amount caps without waiting for the 6h background cycle).
  const consolidateNow = useCallback(async () => {
    if (!selected || consolidating) return
    setConsolidating(true)
    try {
      const r = await apiPost<{ removed?: number }>(
        `/characters/${encodeURIComponent(selected)}/memory/consolidate`, {})
      toast(t('Consolidation done: {n} entries removed')
        .replace('{n}', String(r.removed ?? 0)))
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setConsolidating(false)
    }
  }, [selected, consolidating, t, toast])

  // Fresh start: re-initialize the character in place (same re-init as the
  // import's fresh mode). Everything it lived through in this world goes —
  // memories, day timeline, chats, knowledge, relationships, intents, the room
  // record of its conversations — and the intro text becomes its one memory.
  const freshStart = useCallback(async () => {
    if (!selected || freshing) return
    setFreshing(true)
    try {
      const r = await apiPost<{ errors?: { store: string; error: string }[]; mind_owner?: string }>(
        `/characters/${encodeURIComponent(selected)}/fresh-start`, { intro: freshIntro.trim() })
      if (r.errors?.length) {
        toast(t('Fresh start incomplete: {n} reset errors')
          .replace('{n}', String(r.errors.length)) + ': ' +
          r.errors.map(e => `${e.store}: ${e.error}`).join('; '), 'error')
      } else if (r.mind_owner) {
        toast(t("{name} starts fresh — memories, thoughts, secrets and diary stay with {leader}'s mind")
          .replace('{name}', selected).replace('{leader}', r.mind_owner))
      } else {
        toast(t('{name} starts fresh').replace('{name}', selected))
      }
      setFreshOpen(false)
      setFreshIntro('')
      reloadCurrent(selected)
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setFreshing(false)
    }
  }, [selected, freshing, freshIntro, t, toast, reloadCurrent])

  // Memory wipe (admin test tool for the consolidation pipeline): clears the
  // character's derived memory artifacts — memories, summaries + rollups, the
  // whole day timeline (diary entries, thoughts, mood/state/evolution history,
  // action log), derived beliefs/lessons/goals and the day/Retrospect cursors.
  // Chat history and shared scenes stay.
  const wipeMemory = useCallback(async () => {
    if (!selected || wiping) return
    setWiping(true)
    try {
      const r = await apiPost<{ memories?: number; summaries?: number; mind_owner?: string; errors?: { store: string; error: string }[] }>(
        `/characters/${encodeURIComponent(selected)}/memory/wipe`, {})
      if (r.errors?.length) {
        toast(t('Memory partially wiped: {n} reset errors')
          .replace('{n}', String(r.errors.length)) + ': ' +
          r.errors.map(e => `${e.store}: ${e.error}`).join('; '), 'error')
      } else if (r.mind_owner) {
        toast(t("Body memory of {name} wiped — memories, thoughts, secrets and diary stay with {leader}'s mind")
          .replace('{name}', selected).replace('{leader}', r.mind_owner))
      } else {
        toast(t('Memory wiped: {m} memories, {s} summaries')
          .replace('{m}', String(r.memories ?? 0))
          .replace('{s}', String(r.summaries ?? 0)))
      }
      setConfirmWipe(false)
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setWiping(false)
    }
  }, [selected, wiping, t, toast])

  const deleteCharacter = useCallback(async () => {
    if (!selected || deleting) return
    setDeleting(true)
    try {
      await apiDelete(`/characters/${encodeURIComponent(selected)}`)
      toast(t('Character deleted'))
      setConfirmDel(false)
      setSelected('')
      setCurrent(null)
      setDraft(null)
      setTemplate(null)
      loadCharacters().then(setCharacters).catch(() => {})
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setDeleting(false)
    }
  }, [selected, deleting, t, toast])

  const selectedLocation: LocationRef | undefined = useMemo(
    () => locations.find((l) => l.id === draft?.locationId),
    [locations, draft],
  )

  const rooms: RoomRef[] = selectedLocation?.rooms || []

  // The placement's share of the dirty count, as FIELDS — one per statement
  // the admin made, which is also one per request the Save will send.
  // Location and room count as ONE ("where they are"): they travel in one
  // request, and picking a location always resets the room with it.
  const placementDirty = useMemo(() => {
    if (!current || !draft) return 0
    let n = 0
    if (
      draft.locationId !== (current.current_location_id || '') ||
      (draft.roomId || '') !== (current.current_room || '')
    ) n += 1
    if ((draft.activity || '') !== (current.current_activity || '')) n += 1
    if ((draft.feeling || '') !== (currentFeeling || '')) n += 1
    return n
  }, [current, currentFeeling, draft])

  /** Everything unsaved on this sheet — the number in the Save button. */
  const dirtyCount = pendingFieldCount(buf) + placementDirty
  /** What a character or tab switch would throw away: the sheet's fields plus
   *  an open package card draft (counted as one). */
  const unsavedCount = dirtyCount + (panelDirty ? 1 : 0)
  dirtyRef.current = unsavedCount
  // A Discard that is armed while nothing is left to throw away would fire on
  // the next unrelated click.
  useEffect(() => { if (!dirtyCount) setDiscardArmed(false) }, [dirtyCount])

  const save = useCallback(async () => {
    if (!selected || !draft || !current) return
    setSaving(true)
    try {
      const tasks: Promise<unknown>[] = []
      // Only POST what actually changed — fewer side-effects (e.g. the
      // location POST also runs the avatar-room-entry hook). Compare
      // against `current`, not against the pre-edit baseline that lives
      // in `draft` itself.
      const curLoc = current.current_location_id || ''
      const curRoom = current.current_room || ''
      const curAct = current.current_activity || ''
      if (draft.locationId !== curLoc || (draft.roomId || '') !== curRoom) {
        tasks.push(
          apiPost(`/characters/${encodeURIComponent(selected)}/current-location`, {
            current_location: draft.locationId,
            current_room: draft.roomId,
          }),
        )
      }
      if ((draft.activity || '') !== curAct) {
        tasks.push(
          apiPost(`/characters/${encodeURIComponent(selected)}/current-activity`, {
            current_activity: draft.activity,
          }),
        )
      }
      if ((draft.feeling || '') !== (currentFeeling || '')) {
        tasks.push(
          apiPost(`/characters/${encodeURIComponent(selected)}/current-feeling`, {
            current_feeling: draft.feeling,
          }),
        )
      }
      await Promise.all(tasks)

      // The template fields, one request per STORE — not per field. Both
      // stores take many fields at once, which is exactly what a sheet full
      // of edits is; a store nobody touched is not addressed at all.
      const enc = encodeURIComponent(selected)
      const body = toSaveBody(buf)
      const fieldTasks: Promise<unknown>[] = []
      if (body.profile) fieldTasks.push(apiPost(`/characters/${enc}/profile`, { fields: body.profile }))
      if (body.config) fieldTasks.push(apiPost(`/characters/${enc}/config`, { fields: body.config }))
      // The image override takes the edited keys (a partial record — keys
      // left out keep their stored value). The body slots are one request each.
      if (body.imagegen) fieldTasks.push(apiPut(`/characters/${enc}/outfit-imagegen`, body.imagegen))
      for (const [slotId, values] of Object.entries(body.body || {})) {
        fieldTasks.push(
          apiPost(`/characters/${enc}/body-slots/${encodeURIComponent(slotId)}`, { values }),
        )
      }
      await Promise.all(fieldTasks)

      setBuf(emptyFields())
      setSavedSignal((n) => n + 1)
      toast(t('Saved'))
      // Re-reading is not politeness here: fields flagged `reload_after_save`
      // make the server derive SIBLING keys the form never sent (the
      // temporary-NPC lifetime recomputes `expires_at`). `reloadCurrent`
      // drops the template, so the field tab remounts and refetches
      // profile/config — one reload covers those, the placement view and the
      // now-empty draft alike.
      await reloadCurrent(selected)
    } catch (e) {
      // Nothing here writes partially per field, so the draft stays exactly
      // as it is and Save can simply be pressed again.
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setSaving(false)
    }
  }, [buf, current, currentFeeling, draft, reloadCurrent, selected, t, toast])

  /** Throw the whole draft away — the buffered fields AND the placement — and
   *  take what the server has. Two clicks, no window.confirm. */
  const discard = useCallback(() => {
    setBuf(emptyFields())
    setDiscardArmed(false)
    setDiscardSignal((n) => n + 1)
    if (current) {
      setDraft({
        locationId: current.current_location_id || '',
        roomId: current.current_room || '',
        activity: current.current_activity || '',
        feeling: currentFeeling || '',
      })
    }
  }, [current, currentFeeling])

  // Leaving with a full buffer must not happen silently: the browser's own
  // question for a reload or a closed tab, the shell's for a tab switch (the
  // tab is unmounted then, and the draft would die with it), ours for a
  // switch to another character (see `onSelect`).
  useEffect(() => {
    if (!unsavedCount) return
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault()
      // The browser shows its own generic wording; the value only needs to be
      // non-null for legacy engines.
      e.returnValue = ''
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [unsavedCount])
  useEffect(() => {
    setUnsavedGuard(() => dirtyRef.current > 0)
    return () => setUnsavedGuard(null)
  }, [])

  // A character switch (and a deletion) starts a fresh sheet — a draft of the
  // previous one would write its fields onto this character.
  useEffect(() => {
    setBuf(emptyFields())
    setDiscardArmed(false)
  }, [selected])

  /** Remember one template field's new value instead of POSTing it.
   *  `TemplateTab` calls this in place of its immediate save; the fourth
   *  argument (`reload_after_save`) needs no handling here, because `save`
   *  reloads the stores in every case. */
  const queueField = useCallback(
    (scope: 'profile' | 'config', key: string, value: unknown) => {
      setBuf((b) => queueFields(b, scope === 'config' ? CONFIG_TARGET : PROFILE_TARGET, { [key]: value }))
    },
    [],
  )

  /** The draft as the field tab reads it — laid OVER the server's values so a
   *  refetch beside it cannot eat unsaved work. */
  const templateDraft = useMemo(
    () => ({ profile: targetPatch(buf, PROFILE_TARGET), config: targetPatch(buf, CONFIG_TARGET) }),
    [buf],
  )

  /** Remember edited keys of the image-override record instead of PUTting
   *  them. The sections showing them sit on several tabs (Image, Base body,
   *  Hair, 3D) and each queues only its own key; the route takes a
   *  partial record, so the Save sends just what was edited. */
  const queueImagegen = useCallback((patch: Record<string, unknown>) => {
    setBuf((b) => queueFields(b, IMAGEGEN_TARGET, patch))
  }, [])

  /** Remember one body slot's attributes instead of POSTing them. Each slot
   *  is its own request at Save time, hence its own target. */
  const queueBody = useCallback((slotId: string, patch: Record<string, unknown>) => {
    setBuf((b) => queueFields(b, bodyTarget(slotId), patch))
  }, [])

  /** The image-override draft as its sections read it — laid OVER what the
   *  GET returned, so re-opening a tab shows the unsaved edits. */
  const imagegenDraft = useMemo(() => targetPatch(buf, IMAGEGEN_TARGET), [buf])

  /** The keys of the image-override record a template section names
   *  (`slot_keys`; all of them are groups of the Image tab). An entry is a
   *  key, or `{key, visible_when: {feature}}` for a key only some character
   *  kinds have (the HairDeck glob: humanoids) — the same feature gate as a
   *  section's. Nothing when the section names no visible key. */
  const imagegenSlot = (s: { [k: string]: unknown }) => {
    const features = (template?.features || {}) as Record<string, boolean>
    const keys = (Array.isArray(s.slot_keys) ? s.slot_keys : []).flatMap((e: unknown) => {
      if (typeof e === 'string') return [e]
      const o = (e && typeof e === 'object' ? e : {}) as { key?: unknown; visible_when?: { feature?: string } }
      const f = o.visible_when?.feature
      return typeof o.key === 'string' && (!f || features[f] !== false) ? [o.key] : []
    })
    return keys.length ? (
      <ImagegenOverrideFields
        character={selected}
        keys={keys}
        draft={imagegenDraft}
        queue={queueImagegen}
        savedSignal={savedSignal}
      />
    ) : null
  }

  /** The same for one body slot. A function rather than a map, because only
   *  the slot editor knows which slots the species package declares. */
  const bodyDraftFor = useCallback(
    (slotId: string) => targetPatch(buf, bodyTarget(slotId)),
    [buf],
  )

  // Home/sleep location — saved immediately via /home-location.
  const saveHome = useCallback(
    async (next: { home_location: string; home_room: string }) => {
      if (!selected) return
      setHomeLoc(next)
      setSavingField('home_location')
      try {
        await apiPost(`/characters/${encodeURIComponent(selected)}/home-location`, next)
        toast(t('Saved'))
      } catch (e) {
        toast(t('Error') + ': ' + (e as Error).message, 'error')
      } finally {
        setSavingField('')
      }
    },
    [selected, t, toast],
  )

  const sortedCharacters = useMemo(
    () => [...characters].sort((a, b) => a.name.localeCompare(b.name)),
    [characters],
  )

  // Field tabs from the template: every tab owns a column range (`columns`);
  // a tab appears when it is NOT a special tab and at least one generically
  // renderable section lies in its columns. Order = tab order in the template.
  // Template features are the truth about what a character KIND has —
  // npc-temporary switches memory/thoughts/… off. A section whose
  // `visible_when.feature` names a disabled feature is dropped here, ONCE,
  // before tabs and forms ever see it; a tab left without sections vanishes.
  // A temporary NPC is a different KIND of character sheet, not a stripped
  // one — its template selector is locked, and its wardrobe is the template
  // tab `garderobe` (outfit text + dressed switch + full-body outfit image)
  // in place of the paper-doll Wardrobe it structurally lacks.
  const isTempNpc = ((template?.features || {}) as Record<string, boolean>).temporary_npc === true

  const visibleSections = useMemo(() => {
    const features = (template?.features || {}) as Record<string, boolean>
    return (template?.sections || []).filter((s) => {
      const f = (s.visible_when as { feature?: string } | undefined)?.feature
      return !f || features[f] !== false
    })
  }, [template])

  const fieldTabs = useMemo(() => {
    const tabs = template?.tabs || []
    return tabs
      .filter((tb) => !tb.special && Array.isArray(tb.columns) && tb.columns.length > 0)
      .filter((tb) =>
        visibleSections.some((s) => sectionIsRenderable(s) && (tb.columns || []).includes(s.column || 1)),
      )
      .map((tb) => ({ id: `tab:${tb.id}`, label: tmplText(tb, 'label', lang) || tb.id, tab: tb }))
  }, [template, visibleSections, lang])

  // Order: field tabs (General/Appearance), then directly Image · Wardrobe ·
  // Secrets, then the remaining field tabs (Configuration) and special tabs.
  // Requested: Image behind Appearance, Wardrobe+Secrets between Image and Config.
  const subTabs = useMemo((): Array<{ id: string; label: string; translated?: boolean }> => {
    // Special tabs whose whole subject a template can switch off — same
    // truth as the section gates above. No entry = always visible.
    const specialGate: Record<string, string> = {
      soul: 'soul_enabled',
      wardrobe: 'outfit_system_enabled',
      secrets: 'secrets_enabled',
      expressions: 'expression_variants_enabled',
      home: 'activity_home_enabled',
      // Hairstyles are a humanoid's (garment_hair: "Hairstyles are for humanoid characters only").
      hairstyles: 'humanoid',
    }
    const features = (template?.features || {}) as Record<string, boolean>
    const gateOk = (id: string) => {
      // Expressions is a cache VIEWER, not a generator: it lists the rendered
      // files, deletes single ones and clears the cache. A temporary NPC makes
      // no variants (`expression_variants_enabled` is off) but it HAS
      // expression pictures — the finishing job renders its one default
      // variant (`npc_assets._render_default_expression`), and every outfit
      // edit leaves the previous ones behind. For that sheet the tab hangs on
      // HAVING pictures, not on being allowed to make new ones.
      if (id === 'expressions' && isTempNpc) return true
      // Ruling A13b: a temporary NPC's hair is part of its body (from the Appearance) — no hairstyles to manage.
      if (id === 'hairstyles' && isTempNpc) return false
      const f = specialGate[id]
      return !f || features[f] !== false
    }
    // A template without the paper-doll wardrobe brings its own field tab
    // `garderobe`; it sits exactly where the Wardrobe tab would, so both
    // sheets keep one tab order.
    const wardrobeField = fieldTabs.find((ft) => ft.tab.id === 'garderobe')
    // The Image field tab (template `image_settings`: render/portrait globs,
    // character LoRAs) sits directly behind Appearance, wherever the
    // template lists it.
    const imageField = fieldTabs.find((ft) => ft.tab.id === 'image_settings')
    const afterAussehen: Array<{ id: string; label: string; translated?: boolean }> = [
      ...(imageField ? [{ id: imageField.id, label: imageField.label, translated: true }] : []),
      ...(wardrobeField
        ? [{ id: wardrobeField.id, label: wardrobeField.label, translated: true }]
        : [{ id: 'wardrobe', label: 'Wardrobe' }]),
      { id: 'hairstyles', label: 'Hairstyles' },
      { id: 'secrets', label: 'Secrets' },
    ].filter((s) => s.id === wardrobeField?.id || s.id === imageField?.id || gateOk(s.id))
    const placed = new Set(['wardrobe', 'hairstyles', 'secrets'])
    const out: Array<{ id: string; label: string; translated?: boolean }> = []
    let inserted = false
    for (const ft of fieldTabs) {
      if (ft === wardrobeField || ft === imageField) continue
      out.push({ id: ft.id, label: ft.label })
      if (ft.tab.id === 'aussehen') {
        out.push(...afterAussehen)
        inserted = true
      }
    }
    if (!inserted) out.push(...afterAussehen)
    out.push(...SPECIAL_TABS.filter((s) => !placed.has(s.id) && gateOk(s.id)))
    // Package panels with a tab of their own; the label comes translated.
    out.push(...panelTabs.filter((p) => p.visible)
      .map((p) => ({ id: PANEL_TAB + p.package, label: p.label, translated: true })))
    return out
  }, [fieldTabs, template, isTempNpc, panelTabs])

  // KEEP the selected tab across a character switch. Jump to the first field
  // tab only when the current tab does not exist for this character at all
  // (e.g. first load with the default 'general', or the new template lacks
  // this tab).
  useEffect(() => {
    if (fieldTabs.length && !subTabs.some((s) => s.id === subTab)) {
      setSubTab(fieldTabs[0].id)
    }
  }, [subTabs, subTab, fieldTabs])

  /** Open another sub-tab — asking first while a package card holds a draft:
   *  leaving a package panel (its own sub-tab or the Skills tab hosting it)
   *  unmounts it, and the draft with it. The sheet's field buffer lives here
   *  and survives the switch, so only the card draft asks. */
  const selectSubTab = useCallback((id: string) => {
    if (id === subTab) return
    if (panelDirtyRef.current) { setLeaveSubTab(id); return }
    setSubTab(id)
  }, [subTab])

  /** A package panel action created/named a character (`open_character`):
   *  refresh the list and open it on its first field tab for editing. */
  const openFromPanel = useCallback((name: string) => {
    const open = () => {
      const first = fieldTabs.length ? fieldTabs[0].id : null
      if (name !== selected) {
        // The sub-tab follows the character switch: switched now, it would
        // unmount the panel — and its card draft — while `onSelect` still
        // asks whether to leave.
        leaveToSubTab.current = first
        onSelect(name)
      } else if (first) {
        selectSubTab(first)
      }
    }
    loadCharacters()
      .then((list) => { setCharacters(list); open() })
      .catch(open)
  }, [onSelect, fieldTabs, selected, selectSubTab])

  // Animation sets: the base sets (female/male/animal — they follow from
  // gender + the humanoid feature) plus every set found in the clips. The
  // endpoint returns both merged, so the vocabulary stays open.
  const [animationSets, setAnimationSets] = useState<Array<{ value: string; label: string }>>([])
  useEffect(() => {
    apiGet<{ sets?: string[] }>('/assets/animation-clips')
      .then((d) => setAnimationSets((d.sets || []).map((s) => ({ value: s, label: s }))))
      .catch(() => setAnimationSets([]))
  }, [])

  // "Not set" is not "no set": the character still DERIVES one from its gender
  // and the humanoid feature. Show which — a blank field otherwise looks like
  // the figure animates neutrally when it does not.
  const [derivedSet, setDerivedSet] = useState('')
  useEffect(() => {
    if (!selected) {
      setDerivedSet('')
      return
    }
    let cancelled = false
    apiGet<{ animation_set_derived?: string }>(
      `/characters/${encodeURIComponent(selected)}/model3d`)
      .then((d) => { if (!cancelled) setDerivedSet(d.animation_set_derived || '') })
      .catch(() => { if (!cancelled) setDerivedSet('') })
    return () => { cancelled = true }
  }, [selected])

  // The empty option carries the derivation, so it belongs to the options, not
  // to the generic select's built-in placeholder.
  const animationSetOptions = useMemo(
    () => [
      { value: '', label: `${t('Automatic')} (${derivedSet || t('neutral')})` },
      ...animationSets,
    ],
    [animationSets, derivedSet, t],
  )

  const expressionSets = useExpressionSets(selected, savedSignal)

  // Dynamic option sources for the template selects.
  const dynamicData: DynamicData = useMemo(
    () => ({
      tts_voices: ttsVoices,
      tts_speakers: ttsSpeakers,
      characters: sortedCharacters.map((c) => ({ value: c.name, label: c.display_name || c.name })),
      animation_sets: animationSetOptions,
      expression_sets: expressionSets.options,
      seasons,
    }),
    [ttsVoices, ttsSpeakers, sortedCharacters, animationSetOptions, seasons, expressionSets.options],
  )

  // Editable "current state" placement — rendered as a special slot
  // (section.special === "placement") in column 3 of the General tab.
  const placementUI =
    current && draft ? (
      <PlacementEditor
        character={selected}
        current={current}
        draft={draft}
        setDraft={setDraft}
        currentFeeling={currentFeeling}
        locations={locations}
        rooms={rooms}
        onPlaced={() => { void reloadCurrent(selected) }}
      />
    ) : null

  return (
    <div className="ga-twocol">
      <CharacterListPanel
        characters={sortedCharacters}
        selected={selected}
        onSelect={onSelect}
        onNew={() => setCreating(true)}
        onNewNpc={() => setCreatingNpc(true)}
        onImported={() => {
          loadCharacters().then(setCharacters).catch(() => {})
        }}
      />
      <section className="ga-twocol-right">
        {expressionSets.error && <div role="alert" className="ga-form">
          {expressionSets.error}
          <button type="button" className="ga-btn ga-btn-sm" onClick={expressionSets.refresh}>{t('Refresh expression sets')}</button>
        </div>}
        {!selected ? (
          <div className="ga-placeholder">{t('Pick a character to edit their settings.')}</div>
        ) : !current || !draft ? (
          <div className="ga-loading">{t('Loading…')}</div>
        ) : (
          <>
            {/* Toolbar + sub-tab bar stay pinned while the detail pane scrolls. */}
            <div className="ga-detail-sticky">
            <DetailToolbar
              title={
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                  <TemplateSelector
                    character={selected}
                    templateId={templateId}
                    onSwitched={() => reloadCurrent(selected)}
                    locked={isTempNpc}
                  />
                  <span aria-hidden="true" style={{ opacity: 0.4 }}>|</span>
                  <span>{selected}</span>
                </span>
              }
              // THE DRAFT. Save exists only while there IS one — a permanently
              // greyed-out button teaches nothing about when it would do
              // something — and its number is the only place the size of the
              // unsaved work is visible. `disabled` gates the bar while the
              // requests are in flight.
              onSave={dirtyCount > 0 ? () => { void save() } : undefined}
              saveLabel={saving
                ? t('Saving…')
                : t('Save ({n})').replace('{n}', String(dirtyCount))}
              disabled={saving}
              dirty={dirtyCount > 0}
              extra={
                <>
                  {dirtyCount > 0 ? (
                    <>
                      <button type="button"
                        className={'ga-btn ga-btn-sm' + (discardArmed ? ' ga-btn-danger' : '')}
                        disabled={saving}
                        title={t('Throw the unsaved field changes away and take what the server has')}
                        onClick={() => {
                          if (discardArmed) discard()
                          else setDiscardArmed(true)
                        }}>
                        {discardArmed
                          ? t('Really discard {n}').replace('{n}', String(dirtyCount))
                          : t('Discard')}
                      </button>
                      {discardArmed ? (
                        <button type="button" className="ga-btn ga-btn-sm"
                          onClick={() => setDiscardArmed(false)}>
                          {t('Cancel')}
                        </button>
                      ) : null}
                    </>
                  ) : null}
                  <ExportButton
                    endpoint={`/characters/${encodeURIComponent(selected)}/export`}
                    filename={`${selected}_export.zip`}
                    options={[
                      { key: 'include_chats', label: t('Include chat history') },
                      { key: 'include_stories', label: t('Include story progress') },
                    ]}
                  />
                  <PublishButton
                    packType="character"
                    entityId={selected}
                    defaultName={selected}
                  />
                  <button
                    className="ga-btn ga-btn-sm"
                    disabled={consolidating}
                    title={t('Run the 5-phase memory consolidation for this character now (cleanup, caps, daily/weekly/monthly rollup) — normally runs every 6h in the background.')}
                    onClick={() => { void consolidateNow() }}
                  >
                    {consolidating ? t('Consolidating…') : `♻ ${t('Consolidate now')}`}
                  </button>
                  {confirmWipe ? (
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                      <span style={{ fontSize: '0.82em', color: '#e0a356' }}>
                        {t('Wipe ALL memory of {name}? Memories, summaries, rollups and the whole day timeline (diary, thoughts, mood/state history) — chat history stays. Irreversible.').replace('{name}', selected)}
                        {mindOwner ? ' ' + t("Memories, thoughts, secrets and diary belong to {leader}'s mind and stay.").replace('{leader}', mindOwner) : null}
                      </span>
                      <button className="ga-btn ga-btn-sm ga-btn-danger" disabled={wiping} onClick={() => { void wipeMemory() }}>
                        {wiping ? t('Wiping…') : t('Wipe')}
                      </button>
                      <button className="ga-btn ga-btn-sm" disabled={wiping} onClick={() => setConfirmWipe(false)}>
                        {t('Cancel')}
                      </button>
                    </span>
                  ) : (
                    <button
                      className="ga-btn ga-btn-sm"
                      title={t('Delete all derived memory: memories, summaries + weekly/season rollups, and the entire day timeline — diary entries, thoughts, mood/state/evolution history, action log, day cursor. Chat history and shared scenes stay. Test tool for the consolidation pipeline.')}
                      onClick={() => setConfirmWipe(true)}
                    >
                      🧹 {t('Wipe memory')}
                    </button>
                  )}
                  <button
                    className="ga-btn ga-btn-sm"
                    title={t('Re-initialize this character in place: it keeps its identity but forgets everything it lived through in this world. You give it one starting memory.')}
                    onClick={() => { setFreshIntro(''); setFreshOpen(true) }}
                  >
                    🌱 {t('Fresh start')}
                  </button>
                  {freshOpen ? createPortal(
                    <div className="ga-modal-backdrop" role="presentation">
                      <div className="ga-modal" role="dialog" aria-modal="true"
                        aria-label={t('Fresh start')} style={{ maxWidth: 560 }}>
                        <div className="ga-modal-header">
                          <h3>{t('Fresh start for {name}').replace('{name}', selected)}</h3>
                        </div>
                        <div className="ga-modal-body">
                          <p style={{ marginTop: 0 }}>
                            {t('Deleted: memories, summaries and the whole day timeline, chat history, knowledge, relationships in both directions, intents, schedules, party/group/story membership, the explored map, notifications, derived beliefs/lessons/goals, and the room record of its conversations (lines it spoke or that were addressed to it, and the scenes it took part in). Its position falls back to the profile.')}
                          </p>
                          <p>
                            {t('Kept: profile, authored soul files, outfits, inventory, manual secrets, daily routine, gallery. Other characters keep their own memories of it.')}
                          </p>
                          {mindOwner ? (
                            <p style={{ color: '#e0a356' }}>
                              {t("Memories, thoughts, secrets and diary belong to {leader}'s mind and stay.").replace('{leader}', mindOwner)}
                            </p>
                          ) : null}
                          <label style={{ display: 'block', fontSize: '0.85em', opacity: 0.8, marginBottom: 4 }}>
                            {t('Starting memory')}
                          </label>
                          <textarea className="ga-input" rows={4} style={{ width: '100%' }}
                            value={freshIntro} disabled={freshing}
                            onChange={(e) => setFreshIntro(e.target.value)}
                            placeholder={t('What does the character know and intend at the start? Becomes its only memory.')} />
                        </div>
                        <div className="ga-modal-footer">
                          <button className="ga-btn" disabled={freshing} onClick={() => setFreshOpen(false)}>
                            {t('Cancel')}
                          </button>
                          <button className="ga-btn ga-btn-danger" disabled={freshing}
                            onClick={() => { void freshStart() }}>
                            {freshing ? t('Resetting…') : t('Fresh start — irreversible')}
                          </button>
                        </div>
                      </div>
                    </div>,
                    document.body,
                  ) : null}
                  {confirmDel ? (
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                      <span style={{ fontSize: '0.82em', color: '#e0a356' }}>
                        {t('Delete {name}? DB, images, memories — irreversible.').replace('{name}', selected)}
                      </span>
                      <button className="ga-btn ga-btn-sm ga-btn-danger" disabled={deleting} onClick={deleteCharacter}>
                        {deleting ? t('Deleting…') : t('Delete')}
                      </button>
                      <button className="ga-btn ga-btn-sm" disabled={deleting} onClick={() => setConfirmDel(false)}>
                        {t('Cancel')}
                      </button>
                    </span>
                  ) : (
                    <button className="ga-btn ga-btn-sm ga-btn-danger" onClick={() => setConfirmDel(true)}>
                      {t('Delete character')}
                    </button>
                  )}
                </>
              }
            />
            <nav className="ga-subtabs">
              {subTabs.map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  className={`ga-btn ga-btn-sm${subTab === tab.id ? ' ga-btn-primary' : ''}`}
                  onClick={() => selectSubTab(tab.id)}
                >
                  {tab.translated ? tab.label : t(tab.label)}
                </button>
              ))}
            </nav>
            </div>

            {subTab.startsWith('tab:') ? (
              (() => {
                const ft = fieldTabs.find((g) => g.id === subTab)
                return ft ? (
                  <TemplateTab
                    character={selected}
                    tab={ft.tab}
                    sections={visibleSections}
                    dynamicData={dynamicData}
                    // With these three the field tab stops writing through on
                    // blur and collects into the toolbar's draft instead.
                    queueField={queueField}
                    draft={templateDraft}
                    discardSignal={discardSignal}
                    // Ruling A90: no "BASE BODY" / "FIGURE" heading repeating the tab over its 3D preview.
                    hideLoneSectionTitle={ft.tab.id === 'base_body_tab' || ft.tab.id === 'figure_tab'}
                    specialSlots={{
                      placement: placementUI,
                      body_editor: (
                        <BodyEditor
                          character={selected}
                          queueBody={queueBody}
                          draftFor={bodyDraftFor}
                          discardSignal={discardSignal}
                        />
                      ),
                      // Full-body default-pose render of the worn outfit; its
                      // cache key follows the outfit text and the dressed
                      // switch, so a save shows the matching picture.
                      pose_ref: <FieldModelRefs character={selected} kinds={['pose']}
                        refreshKey={String(savedSignal)} />,
                      stats: (
                        <StatsPanel
                          character={selected}
                          queueField={queueField}
                          draftStatus={
                            templateDraft.profile.status_effects as
                              | Record<string, unknown>
                              | undefined
                          }
                          discardSignal={discardSignal}
                          savedSignal={savedSignal}
                        />
                      ),
                      tts_config: (
                        <TtsConfigPanel
                          character={selected}
                          queueField={queueField}
                          draftConfig={templateDraft.config}
                          discardSignal={discardSignal}
                          savedSignal={savedSignal}
                        />
                      ),
                      // The Figure tab: one preview, one Build, the worn pieces, the
                      // body, the dressed views and the outfit model (Ruling A70: the
                      // Pose tab's views and model live here); the modes are edited
                      // in the Wardrobe.
                      figure: (
                        <FieldFigure key={selected} character={selected}
                          onOpenWardrobe={subTabs.some((s) => s.id === 'wardrobe')
                            ? () => setSubTab('wardrobe')
                            // a template without the paper-doll wardrobe (a temporary NPC): its own field tab
                            : subTabs.some((s) => s.id === 'tab:garderobe') ? () => setSubTab('tab:garderobe')
                              : undefined}
                          onOpenHairstyles={subTabs.some((s) => s.id === 'hairstyles')
                            ? () => setSubTab('hairstyles') : undefined}
                          onOpenBaseBody={fieldTabs.some((g) => g.id === 'tab:base_body_tab')
                            ? () => setSubTab('tab:base_body_tab') : undefined} />
                      ),
                      // The Base body tab (Task UI1): the plain body's views, model, face and rig steps, its
                      // "Run all" and its settings.
                      base_body: (
                        <FieldBaseBody key={selected} character={selected}
                          onOpenFigure={fieldTabs.some((g) => g.id === 'tab:figure_tab')
                            ? () => setSubTab('tab:figure_tab') : undefined}
                          onOpenGallery={subTabs.some((s) => s.id === 'gallery')
                            ? () => setSubTab('gallery') : undefined} />
                      ),
                      model3d_gen: (
                        <FieldModel3D key={selected} character={selected}
                          onOpenBaseBody={fieldTabs.some((g) => g.id === 'tab:base_body_tab')
                            ? () => setSubTab('tab:base_body_tab') : undefined} />
                      ),
                      // The 3D tab's right-hand panel: Steps · Model · Situations · (off the pipeline) Extension
                      // bones · Advanced (Task UI5, Ruling A66).
                      model3d_details: <Model3DDetails character={selected} />,
                      // Backend globs / LoRA lists of the image-override
                      // record, all on the Image tab: one section per
                      // pipeline stage, each naming its keys (`slot_keys`).
                      imagegen_override: imagegenSlot,
                    }}
                  />
                ) : null
              })()
            ) : subTab === 'soul' ? (
              <div className="ga-form">
                <FieldSet title={t('Soul texts')}>
                <SoulEditor character={selected} />
                </FieldSet>
              </div>
            ) : subTab === 'home' ? (
              <ActivityHomeTab
                selected={selected}
                locations={locations}
                homeLoc={homeLoc}
                savingField={savingField}
                saveHome={saveHome}
                schedule={schedule}
                cfg={cfg}
                homeLoading={homeLoading}
              />
            ) : subTab === 'locations' ? (
              <KnownLocationsEditor character={selected} />
            ) : subTab === 'relationships' ? (
              <RelationshipAddresses character={selected} />
            ) : subTab === 'gallery' ? (
              <GalleryTab character={selected} />
            ) : subTab === 'expressions' ? (
              // The template's own fields of this tab (the expression set
              // picker) lead the image list's header row, beside its action
              // buttons; saved like any field tab.
              <ExpressionsTab
                character={selected}
                settings={(() => {
                  const tb = (template?.tabs || []).find((g) => g.special === 'expressions')
                  return tb && visibleSections.some((s) => sectionIsRenderable(s)
                    && (tb.columns || []).includes(s.column || 1)) ? (
                    <TemplateTab
                      character={selected}
                      tab={tb}
                      sections={visibleSections}
                      dynamicData={dynamicData}
                      queueField={queueField}
                      draft={templateDraft}
                      discardSignal={discardSignal}
                    />
                  ) : null
                })()}
              />
            ) : subTab === 'skills' ? (
              <SkillsTab
                character={selected}
                onOpenCharacter={openFromPanel}
                panelTabs={panelTabs}
                onSkillsChanged={() => setPanelTabsRev((n) => n + 1)}
                onPanelDirty={setPanelDirty}
              />
            ) : subTab.startsWith(PANEL_TAB) ? (
              <PackagePanel
                character={selected}
                packageId={subTab.slice(PANEL_TAB.length)}
                onOpenCharacter={openFromPanel}
                onShowCharacter={onSelect}
                onDirty={setPanelDirty}
                onRosterChanged={() => {
                  loadCharacters().then(setCharacters).catch(() => undefined)
                  setPanelTabsRev((n) => n + 1)
                }}
              />
            ) : subTab === 'wardrobe' ? (
              <WardrobeTab key={selected} character={selected}
                onOpenFigure={fieldTabs.some((g) => g.id === 'tab:figure_tab')
                  ? () => setSubTab('tab:figure_tab') : undefined} />
            ) : subTab === 'hairstyles' ? (
              <FieldHairstyles key={selected} character={selected}
                onOpenFigure={fieldTabs.some((g) => g.id === 'tab:figure_tab')
                  ? () => setSubTab('tab:figure_tab') : undefined} />
            ) : subTab === 'secrets' ? (
              <SecretsEditor character={selected} />
            ) : (
              <div className="ga-form">
                <div className="ga-placeholder">
                  {t('“{tab}” settings move here next.').replace(
                    '{tab}',
                    t(subTabs.find((s) => s.id === subTab)?.label || ''),
                  )}
                </div>
              </div>
            )}
          </>
        )}
        {/* The character-switch and sub-tab-switch guard. The same question
            the shell asks before a tab switch, asked here because both stay
            inside the tab — and asked as UI, never as window.confirm. */}
        {leaveTo !== null || leaveSubTab !== null ? (
          <div className="ga-modal-backdrop" role="presentation">
            <div className="ga-modal" role="dialog" aria-modal="true"
              aria-label={t('Unsaved changes')} style={{ maxWidth: 460 }}>
              <div className="ga-modal-header">
                <h3>{t('Unsaved changes')}</h3>
              </div>
              <div className="ga-modal-body">
                {leaveSubTab !== null ? (
                  // A sub-tab switch loses only the card draft: the field
                  // buffer stays with this character.
                  <p style={{ margin: 0 }}>
                    {t('A package card holds edits that were never saved. Opening another tab discards them.')}
                  </p>
                ) : (
                  <>
                    {dirtyCount > 0 ? (
                      <p style={{ margin: 0 }}>
                        {t('This character holds {n} field changes that were never saved. Opening another character discards them.')
                          .replace('{n}', String(dirtyCount))}
                      </p>
                    ) : null}
                    {panelDirty ? (
                      <p style={{ margin: dirtyCount > 0 ? '8px 0 0' : 0 }}>
                        {t('A package card holds edits that were never saved. Opening another character discards them.')}
                      </p>
                    ) : null}
                  </>
                )}
              </div>
              <div className="ga-modal-footer">
                <button className="ga-btn" onClick={() => {
                  setLeaveTo(null)
                  setLeaveSubTab(null)
                  leaveToSubTab.current = null
                }}>
                  {t('Stay')}
                </button>
                <button className="ga-btn ga-btn-danger"
                  onClick={() => {
                    if (leaveSubTab !== null) {
                      setLeaveSubTab(null)
                      setSubTab(leaveSubTab)
                    } else if (leaveTo !== null) {
                      goTo(leaveTo)
                    }
                  }}>
                  {t('Leave and discard')}
                </button>
              </div>
            </div>
          </div>
        ) : null}
      </section>
      {creating && (
        <NewCharacterDialog
          existing={characters.map((c) => c.name)}
          onClose={() => setCreating(false)}
          onCreated={(name) => {
            setCreating(false)
            loadCharacters()
              .then((list) => {
                setCharacters(list)
                onSelect(name)
              })
              .catch(() => onSelect(name))
          }}
        />
      )}
      {creatingNpc && (
        <NewNpcDialog
          locations={locations}
          defaultLocationId={draft?.locationId || ''}
          onClose={() => setCreatingNpc(false)}
          onCreated={(name) => {
            setCreatingNpc(false)
            loadCharacters()
              .then((list) => {
                setCharacters(list)
                onSelect(name)
              })
              .catch(() => onSelect(name))
          }}
        />
      )}
    </div>
  )
}
