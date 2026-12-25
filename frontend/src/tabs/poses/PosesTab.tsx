/**
 * PosesTab — the editor for the two finite render-key axes.
 *
 * `pose` and `expression` are the ONLY keys under which image variants are
 * cached and animation clips are resolved. Free text never creates an entry:
 * text the resolver could not absorb lands in the CANDIDATES list below, and
 * grows the catalog only when an admin approves it — as a new entry or as a
 * synonym of an existing one.
 *
 * The animation vocabulary (pose axis only) is NOT hardcoded: the dropdown is
 * filled from the clips that actually exist (/assets/animation-clips).
 *
 * Catalog:    GET/POST /poses · PUT/DELETE /poses/{key}   (?axis=…)
 *             POST /poses/{key}/rename   (pose axis — every stored reference follows)
 * Candidates: GET /poses/candidates · POST /poses/candidates/approve|dismiss|dismiss_all
 * Images:     POST /poses/expression-images/clear
 *
 * Expressions use outfit-bound sets and a fixed image pose. Editing their
 * render prompts changes the contract; old images remain historical until
 * explicitly previewed cleanup. Pose/animation editing is independent.
 */
import { ConfirmDialog, SubTabs } from '@anima/player-ui'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { registerUnsavedGuard } from '../../lib/unsavedGuard'
import { PoseAnimationDialog } from './PoseAnimationDialog'
import { ExpressionSetsEditor } from './ExpressionSetsEditor'
import type { PoseAnimationRequest } from './PoseAnimationDialog'
import { PoseAnimationChoice } from './PoseAnimationChoice'
import type { AnimationCandidate } from './PoseAnimationChoice'
import { ClipCatalog } from './ClipCatalog'
import { ClipInbox } from './ClipInbox'
import { ClipLibrary } from './ClipLibrary'
import { ClipTransitions } from './ClipTransitions'
import { PoseTransitionDialog, type TransitionRequest } from './PoseTransitionDialog'
import { TransitionMisses } from './TransitionMisses'
import { PoseTransitionChoice, type TransitionJob } from './PoseTransitionChoice'
import { setLabel } from './clipSets'
import { poseLamp, posesToAnimate, type PoseLamp } from './clipStatus'
import { LampDot } from './StatusLamp'
import type { ClipListing } from './clipSets'
import { ClipPreview } from './ClipPreview'
import { useI18n } from '../../i18n/I18nProvider'
import { SettingsLink } from '../../components/SettingsLink'
import { ROUTING_SECTION } from '../../lib/serverPages'
import { apiDelete, apiGet, apiPost, apiPut } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { UnsavedScopeProvider } from '../../lib/UnsavedScopeProvider'
import { useRecordDraft, useUnsavedScope } from '../../lib/useDraft'
import { Field } from '@anima/player-ui'
import { DetailToolbar } from '../../components/DetailToolbar'
import { ListHeader } from '../../components/ListHeader'
import { ListPane } from '../../components/ListPane'
import { CommaListInput } from '../../components/CommaListInput'
import { PromptDialog } from '../../components/PromptDialog'
import { useConfirm } from '../../lib/useConfirm'

type Axis = 'pose' | 'expression'
interface AnimationJob {
  task_id: string
  status: 'pending' | 'running' | 'completed' | 'failed' | 'cancelled'
  mode: PoseAnimationRequest['mode']
  key?: string | null
  phase?: string | null
  kind?: string | null
  error?: string | null
  /** awaiting_choice → published | discarded | expired (plan v3: variant choice) */
  state?: string | null
  candidates?: AnimationCandidate[] | null
  backend?: string | null
  generator?: string | null
  /** what was asked for — a retry reopens the dialog with it */
  request?: {
    mode: PoseAnimationRequest['mode']
    key: string
    text: string
    raw_text: string
    hint: string
    backend: string
    variants: number
  } | null
}

function activeJob(job: AnimationJob) {
  return job.status === 'pending' || job.status === 'running'
}

/** A job that ended without variants to pick — it can be retried or removed. */
function failedJob(job: AnimationJob) {
  return job.status === 'failed' || job.status === 'cancelled'
}

/** A finished job whose variants wait for the admin's pick. */
function awaitingChoice(job: AnimationJob) {
  return job.status === 'completed'
    && (job.state === 'awaiting_choice' || job.state === 'publishing')
}
/** The tab has five surfaces: the catalog entries, the installed clip library
 *  behind their animation kinds, the CMU clip pool those kinds come from, the
 *  inbox of foreign files waiting to be imported, and the bridge clips that
 *  have to play between two clips. */
type View = 'entries' | 'library' | 'catalog' | 'inbox' | 'transitions'

/** The label of each surface — the button row reads it, and a nested ternary
 *  over five cases reads like nothing at all. */
const VIEW_LABELS: Record<View, string> = {
  entries: 'Entries',
  library: 'Library',
  catalog: 'CMU clip catalog',
  inbox: 'Import files',
  transitions: 'Transitions',
}

/** One place type: the vocabulary a marker speaks. `root_drop` is a FRACTION
 *  of the figure height, so it reads back as metres against a 1.70 m figure.
 *  `needs_place` false means the poses of this type need no marker at all —
 *  they are offered "anywhere here", get no place assigned and their spot is
 *  never named (standing and ground-level poses). */
interface PlaceType {
  label: string
  root_drop: number
  default: string
  needs_place: boolean
  /** the solo pose a pose of this type goes into when it ends normally, unless
   *  the pose names its own (`follow_pose`); "" = none */
  follow?: string
  /** which layer the effective group comes from (server: `_store`) and, in
   *  the editable copy, which layer it is saved to (`store`) */
  _store?: Store
  store?: Store
}

interface Entry {
  key: string
  prompt: string
  label?: string
  label_de?: string
  label_de_missing?: boolean
  synonyms: string[]
  animation: string
  /** how many people the pose takes: 1 = solo, 2 = a pair, 3..5 a group */
  participants: number
  is_default?: boolean
  axis?: Axis
  /** place fields — pose axis only, an expression has no place */
  group?: string
  /** slots of the anchor marker a multi-person pose consumes, 1..participants
   *  (solo poses: always 1) */
  places?: number
  /** degrees the group clip's frame turns against the marker facing */
  yaw_offset?: number
  /** closing clip one participant plays once inside the running action
   *  (`finale` of the worldmap row) — a clip with one role per participant */
  finale_animation?: string
  /** the finale a package derives when the field is empty (read-only) */
  finale_auto?: string
  /** the solo pose the pose goes into when it ends normally — per clip role
   *  for a multi-person pose; "" = what applies without it (`follow_auto`) */
  follow_pose?: string | RoleFollow
  /** what applies with the field empty: a package's answer, else the place
   *  type's `follow` (read-only) */
  follow_auto?: string | RoleFollow
  /** the clip role that leads a multi-person scene; "" = role a */
  lead_role?: string
  /** id of the package the pose belongs to: while it is not active the game
   *  offers the pose nowhere; "" = none */
  requires_package?: string
  /** which layer the entry lives in: the tracked catalog file, or this
   *  world's own layer in its world.db for entries that must never be
   *  committed */
  store?: Store
  movement?: boolean
  deletable?: boolean
  resettable?: boolean
  /** false for the keys the server code names literally (pose axis) */
  renamable?: boolean
}

type Store = 'shared' | 'world'

/** Clip roles in order — role `a` is the first participant's. */
const ROLES = ['a', 'b', 'c', 'd', 'e'] as const
type Role = typeof ROLES[number]
/** The most people one pose takes (one clip role each). */
const MAX_PARTICIPANTS = ROLES.length

/** A follow pose per clip role of a multi-person pose. */
type RoleFollow = Partial<Record<Role, string>>

/** The follow of one role ("" for a solo pose) out of either field shape. */
function followOf(value: string | RoleFollow | undefined, role: '' | Role): string {
  if (!value) return ''
  if (typeof value === 'string') return role ? '' : value
  return role ? value[role] || '' : ''
}

/** The roles a pose of `participants` people has ([''] for a solo pose). */
function rolesFor(participants: number): ('' | Role)[] {
  return participants > 1 ? [...ROLES.slice(0, participants)] : ['']
}

interface CatalogData {
  entries: Entry[]
  kinds: string[]
  /** kinds that exist as a PAIR clip (two halves) — two-person poses */
  pair_kinds?: string[]
  /** every multi-person kind with its role count: a pose on it takes that
   *  many participants */
  role_counts?: Record<string, number>
  /** Per pair kind: how far apart the two figures stand at the anchor moment,
   *  in metres, measured by the clip importer. A MARKER SLOT is 0.6 m wide,
   *  so this says how many slots the two bodies span — but not how much floor
   *  the pose sweeps, which is why it suggests and never decides. */
  pair_spans?: Record<string, number>
  /** place types, keyed by group id (pose axis only) */
  groups?: Record<string, PlaceType>
  problems: string[]
}

interface Candidate {
  raw_text: string
  nearest_key: string
  distance: number | null
  count: number
  first_seen: string
  last_seen: string
}

/** A marker slot, in metres — the default `spacing_m` of a place marker. */
const SLOT_WIDTH_M = 0.6

/** The slot count the clip's own measurement SUGGESTS: two bodies closer
 *  together than one slot fit on one. Only a suggestion — a dance sweeps far
 *  more floor than the distance between its dancers (salsa measures 0.39 m
 *  and still wants two slots), so the author has the last word. */
function suggestedPlaces(span: number | undefined): number | undefined {
  if (typeof span !== 'number') return undefined
  return span <= SLOT_WIDTH_M ? 1 : 2
}

const EMPTY: Entry = { key: '', prompt: '', synonyms: [], animation: '', participants: 1,
  group: '', store: 'shared', label: '', label_de: '' }

/** Figure height the root drop is read back against — the reference figure of
 *  every metre readout in the admin UI. */
const REFERENCE_HEIGHT_M = 1.7

export function PosesTab() {
  const { t } = useI18n()
  const { toast } = useToast()
  const [axis, setAxis] = useState<Axis>('pose')
  const [expressionSet, setExpressionSet] = useState('humanoid')
  const [pendingSet, setPendingSet] = useState<string | null>(null)
  const [view, setView] = useState<View>('entries')
  /** the kind the Library opens with, when a pose sent us there */
  const [libraryFocus, setLibraryFocus] = useState<{ kind: string; seq: number; pose: string } | null>(null)
  const openInLibrary = useCallback((kind: string, pose: string) => {
    setAxis('pose')
    setLibraryFocus((prev) => ({ kind, pose, seq: (prev?.seq || 0) + 1 }))
    setView('library')
  }, [])
  /** The Clip Library's unsaved edits (ClipLibrary `onUnsaved`): the shell's tab-switch guard asks it, and so does
   *  every view switch away from the Library — both unmount it, and its drafts with it. */
  const libraryUnsavedRef = useRef(false)
  const onLibraryUnsaved = useCallback((unsaved: boolean) => { libraryUnsavedRef.current = unsaved }, [])
  /** The open catalog entry's draft differs from the entry as opened or last saved (`entryDirty`, below).
   *  The draft survives a view switch on the pose axis, but not a tab switch, another entry, a new one or
   *  an axis switch — those ask through `guardEntry`, the tab switch through the shell's guard. */
  const entryDirtyRef = useRef(false)
  useEffect(() => registerUnsavedGuard(() => libraryUnsavedRef.current || entryDirtyRef.current), [])
  /** A view switch waiting for "discard the Library's unsaved edits?" (in-app, never window.confirm). */
  const [leaveLibrary, setLeaveLibrary] = useState<(() => void) | null>(null)
  /** That question names the open entry's draft too (the Library's open-pose link replaces both at once). */
  const [leaveBoth, setLeaveBoth] = useState(false)
  const guardLeaveLibrary = useCallback((fn: () => void) => {
    if (libraryUnsavedRef.current) setLeaveLibrary(() => fn)
    else fn()
  }, [])
  const [data, setData] = useState<CatalogData>({ entries: [], kinds: [], problems: [] })
  const loadCounter = useRef(0)
  // The installed clips — the Library view lives off this, and the entry
  // editor reads the set coverage of the selected kind from it.
  const [clipList, setClipList] = useState<ClipListing>({ clips: [], kinds: [] })
  const [candidates, setCandidates] = useState<Candidate[]>([])
  const [selected, setSelected] = useState<string>('')
  const [draft, setDraft] = useState<Entry | null>(null)
  /** The open entry as it was opened or last saved, as JSON — the draft is unsaved while it differs. */
  const [draftBase, setDraftBase] = useState('null')
  /** Open `next` as the draft AND as its baseline: an entry just opened holds no unsaved edit. */
  const openDraft = useCallback((next: Entry | null) => {
    setDraft(next)
    setDraftBase(JSON.stringify(next))
  }, [])
  /** A change the SERVER already holds (a published clip, a renamed key) is no unsaved edit: it goes into
   *  the baseline the same way it goes into the draft. */
  const patchDraftBase = useCallback((fn: (entry: Entry) => Entry) => {
    setDraftBase((base) => {
      const entry = JSON.parse(base) as Entry | null
      return entry ? JSON.stringify(fn(entry)) : base
    })
  }, [])
  const entryDirty = draft !== null && JSON.stringify(draft) !== draftBase
  entryDirtyRef.current = entryDirty
  /** A switch waiting for "discard the open entry's unsaved changes?" (in-app, never window.confirm). */
  const [leaveEntry, setLeaveEntry] = useState<(() => void) | null>(null)
  /** Runs `fn` — something that replaces or drops the open entry draft — at once while it is clean,
   *  otherwise after the user confirmed. */
  const guardEntry = useCallback((fn: () => void) => {
    if (entryDirtyRef.current) setLeaveEntry(() => fn)
    else fn()
  }, [])
  /** The transition rules and the open expression set keep drafts of their own; every switch that unmounts them asks. */
  const { scope: editors, guard: guardEditors, dialog: leaveEditorsDialog } = useUnsavedScope()
  const [isNew, setIsNew] = useState(false)
  // raw_text of the candidate the open draft was started from ('' = plain new entry)
  const [approveOf, setApproveOf] = useState('')
  const [search, setSearch] = useState('')
  const [onlyMissing, setOnlyMissing] = useState(false)
  // '' = no place-type filter on the list
  const [groupFilter, setGroupFilter] = useState('')
  // The whole `groups` block is ONE record — PUT /poses/groups replaces it as a whole.
  // The server says where each effective group COMES FROM (`_store`); the
  // draft carries where it GOES (`store`), which starts out the same.
  const storedGroups = useMemo((): { groups: Record<string, PlaceType> } => ({ groups: Object.fromEntries(
    Object.entries(data.groups || {}).map(([k, g]) => [k, { ...g, store: g._store || 'shared' }]),
  ) }), [data.groups])
  const groupsRecord = useRecordDraft({
    id: 'place-types', stored: storedGroups,
    save: async (_, next) => { await apiPut('/poses/groups', next); return {} },
  })
  const groupsDraft = groupsRecord.draft.groups
  const setGroups = groupsRecord.set
  const setGroupsDraft = useCallback((change: (groups: Record<string, PlaceType>) => Record<string, PlaceType>) =>
    setGroups((record) => ({ groups: change(record.groups) })), [setGroups])
  const [newGroupKey, setNewGroupKey] = useState('')
  // The place-type editor is collapsed by default: it lives above the catalog
  // list in the narrow left column and would otherwise squeeze the list.
  const [showGroups, setShowGroups] = useState(false)
  const { ask, dialog: confirmDialog } = useConfirm()
  const [confirmClear, setConfirmClear] = useState(false)
  const [busy, setBusy] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [renameOpen, setRenameOpen] = useState(false)
  const [animationDialog, setAnimationDialog] = useState<PoseAnimationRequest | null>(null)
  const [transitionOpen, setTransitionOpen] = useState(false)
  /** The suggested transition the dialog opens with (null = the defaults). */
  const [transitionPrefill, setTransitionPrefill] = useState<Partial<TransitionRequest> | null>(null)
  const [transitionJobs, setTransitionJobs] = useState<TransitionJob[]>([])
  const [transitionChoice, setTransitionChoice] = useState<TransitionJob | null>(null)
  const [transitionRefresh, setTransitionRefresh] = useState(0)
  const [transitionError, setTransitionError] = useState('')
  const [animationJobs, setAnimationJobs] = useState<AnimationJob[]>([])
  const [jobsRefresh, setJobsRefresh] = useState(0)
  const jobStatuses = useRef(new Map<string, AnimationJob['status']>())
  const notifiedJobs = useRef(new Set<string>())
  const pendingCompletions = useRef(new Map<string, { job: AnimationJob; reload: Promise<void> }>())
  const [choiceJob, setChoiceJob] = useState<AnimationJob | null>(null)
  /** What one generation costs and where it may run — from the backends endpoint, so every button
   *  that starts pose-animation jobs can name their number before the click. */
  const [animMeta, setAnimMeta] = useState<{ variants: number; groups: string[]; models: number }>(
    { variants: 3, groups: [], models: 0 })
  /** How many rendered expression images "Clear" would delete (null = not counted yet). */
  const [exprImages, setExprImages] = useState<number | null>(null)
  const [entryTab, setEntryTab] = useState<'entry' | 'candidates'>('entry')
  const [runAllOpen, setRunAllOpen] = useState(false)
  const [runAllBusy, setRunAllBusy] = useState(false)
  const [transitionTab, setTransitionTab] = useState<'rules' | 'suggested' | 'jobs'>('rules')
  /** Suggested transitions (the misses) — counted for the inner tab label even while it is closed. */
  const [missCount, setMissCount] = useState<number | null>(null)

  /** Every package folder, for the owner of a pose (null = not loaded). */
  const [packages, setPackages] = useState<{ id: string; label: string; loaded: boolean }[] | null>(null)

  const isPose = axis === 'pose'

  const load = useCallback(async () => {
    const version = ++loadCounter.current
    try {
      const catalog = await apiGet<CatalogData>(`/poses?axis=${axis}&set_id=${axis === 'expression' ? encodeURIComponent(expressionSet) : ''}`)
      if (version !== loadCounter.current) return
      setData(catalog)
    } catch (e) {
      if (version === loadCounter.current) toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
    try {
      const r = await apiGet<{ candidates: Candidate[] }>(`/poses/candidates?axis=${axis}&set_id=${axis === 'expression' ? encodeURIComponent(expressionSet) : ''}`)
      if (version !== loadCounter.current) return
      setCandidates(r.candidates || [])
    } catch {
      if (version === loadCounter.current) setCandidates([])
    }
  }, [axis, expressionSet, t, toast])

  /** The clip listing does not depend on the axis — it is the file state of
   *  the shared libraries, reloaded after every rename/move/delete. */
  const loadClips = useCallback(async () => {
    try {
      setClipList(await apiGet<ClipListing>('/assets/animation-clips'))
    } catch {
      setClipList({ clips: [], kinds: [] })
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  useEffect(() => {
    let live = true
    apiGet<{ backends: unknown[]; default_variants: number; animatable_groups?: string[] }>('/poses/animations/backends')
      .then((r) => { if (live) setAnimMeta({ variants: r.default_variants || 3, groups: r.animatable_groups || [],
        models: (r.backends || []).length }) })
      .catch(() => { /* the buttons then say no model is routed */ })
    return () => { live = false }
  }, [])

  useEffect(() => {
    let live = true
    apiGet<{ packages: { id: string; label: string; loaded: boolean }[] }>('/admin/world-settings/packages')
      .then((r) => { if (live) setPackages(r.packages) })
      .catch(() => { /* the field then shows the stored package by its id alone */ })
    return () => { live = false }
  }, [])

  useEffect(() => {
    if (view !== 'transitions') return
    let live = true
    apiGet<{ misses: unknown[] }>('/poses/transition-misses')
      .then((r) => { if (live) setMissCount(r.misses.length) })
      .catch(() => { if (live) setMissCount(null) })
    return () => { live = false }
  }, [view, transitionRefresh])

  const countExpressionImages = useCallback(async () => {
    try {
      setExprImages((await apiGet<{ images: number }>('/poses/expression-images/count')).images)
    } catch {
      setExprImages(null)
    }
  }, [])
  useEffect(() => {
    if (axis === 'expression') void countExpressionImages()
  }, [axis, countExpressionImages])

  useEffect(() => {
    void loadClips()
  }, [loadClips])

  /** After a write in the Library view: the files AND the catalog (a renamed
   *  kind changes which poses still have a clip). */
  const reloadLibrary = useCallback(async () => {
    await loadClips()
    await load()
  }, [load, loadClips])

  useEffect(() => {
    if (axis !== 'pose') return
    let disposed = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const poll = async () => {
      try {
        const result = await apiGet<{ jobs: TransitionJob[] }>('/poses/transition-jobs')
        if (disposed) return
        setTransitionJobs(result.jobs)
        setTransitionError('')
        if (result.jobs.some((j) => j.status === 'pending' || j.status === 'running' || j.state === 'publishing')) {
          timer = setTimeout(() => { void poll() }, 4000)
        }
      } catch (error) {
        if (!disposed) {
          setTransitionError((error as Error).message)
          timer = setTimeout(() => { void poll() }, 4000)
        }
      }
    }
    void poll()
    return () => { disposed = true; clearTimeout(timer) }
  }, [axis, transitionRefresh])

  useEffect(() => {
    let disposed = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const drainPendingCompletions = async () => {
      const pending = [...pendingCompletions.current.values()]
      if (pending.length) {
        await Promise.all(pending.map(({ reload }) => reload))
        if (disposed) return
        const ready = pending.map(({ job }) => job)
        if (axis === 'pose') {
          const published = (entry: Entry) => {
            const job = ready.find((item) => item.key === entry.key && item.state === 'published')
            return job?.kind ? { ...entry, animation: job.kind } : entry
          }
          setDraft((current) => (current ? published(current) : current))
          patchDraftBase(published)
        }
        for (const job of ready) {
          toast((awaitingChoice(job) ? t('Variants ready — choose one') : t('Animation ready'))
            + (job.key ? `: ${job.key}` : ''))
          notifiedJobs.current.add(job.task_id)
          pendingCompletions.current.delete(job.task_id)
        }
      }
    }
    const poll = async () => {
      try {
        await drainPendingCompletions()
        if (disposed) return
        const result = await apiGet<{ jobs: AnimationJob[] }>('/poses/animations/jobs')
        if (disposed) return
        setAnimationJobs(result.jobs)
        const completed = result.jobs.filter((job) => job.status === 'completed'
          && !notifiedJobs.current.has(job.task_id)
          && !pendingCompletions.current.has(job.task_id)
          && (jobStatuses.current.get(job.task_id) === 'pending'
            || jobStatuses.current.get(job.task_id) === 'running'))
        for (const job of result.jobs) jobStatuses.current.set(job.task_id, job.status)
        if (completed.length) {
          // Share the reload across effect restarts; keep completions pending
          // until a live poll has reconciled the draft and shown every toast.
          const reload = reloadLibrary()
          for (const job of completed) pendingCompletions.current.set(job.task_id, { job, reload })
        }
        await drainPendingCompletions()
        if (disposed) return
        if (result.jobs.some(activeJob) || pendingCompletions.current.size > 0) timer = setTimeout(() => { void poll() }, 4000)
      } catch (error) {
        if (disposed) return
        toast(t('Error') + ': ' + (error as Error).message, 'error')
        // Retry while active jobs or unreconciled completions remain.
        if (pendingCompletions.current.size > 0
          || [...jobStatuses.current.values()].some((status) => status === 'pending' || status === 'running')) {
          timer = setTimeout(() => { void poll() }, 4000)
        }
      }
    }
    void poll()
    return () => { disposed = true; clearTimeout(timer) }
  }, [axis, jobsRefresh, patchDraftBase, reloadLibrary, t, toast])

  const closeAnimationDialog = useCallback(() => setAnimationDialog(null), [])
  const animationStarted = (taskId: string, request: PoseAnimationRequest) => {
    jobStatuses.current.set(taskId, 'pending')
    setAnimationJobs((jobs) => [{ task_id: taskId, status: 'pending', mode: request.mode,
      key: request.entryKey }, ...jobs])
    setAnimationDialog(null)
    setJobsRefresh((value) => value + 1)
    if (request.mode === 'candidate' && request.rawText === approveOf) {
      setDraft(null)
      setSelected('')
      setIsNew(false)
      setApproveOf('')
    }
  }

  /** The dialog request that repeats a failed job, or null when it cannot be
   *  repeated (its catalog entry is gone or is a pair pose). */
  const retryRequest = (job: AnimationJob): PoseAnimationRequest | null => {
    const asked = job.request
    if (!asked) return null
    const preset = { initialHint: asked.hint, initialModel: asked.backend,
      initialVariants: asked.variants }
    if (asked.mode === 'entry') {
      const entry = data.entries.find((item) => item.key === asked.key && item.participants === 1)
      return entry ? { mode: 'entry', entryKey: entry.key, prompt: entry.prompt, ...preset } : null
    }
    if (asked.mode === 'candidate') {
      return asked.raw_text ? { mode: 'candidate', rawText: asked.raw_text, ...preset } : null
    }
    return asked.text ? { mode: 'free', initialText: asked.text, ...preset } : null
  }

  const dismissJob = async (job: AnimationJob) => {
    try {
      await apiPost(`/poses/animations/${job.task_id}/dismiss`, {})
      setAnimationJobs((jobs) => jobs.filter((item) => item.task_id !== job.task_id))
      jobStatuses.current.delete(job.task_id)
    } catch (error) {
      toast(t('Error') + ': ' + (error as Error).message, 'error')
    }
  }

  const phaseLabel = (phase: string | null | undefined) => {
    switch (phase) {
      case 'llm': return t('writing captions')
      case 'hub': return t('animating')
      case 'convert': return t('converting')
      case 'import': return t('importing')
      case 'check': return t('checking')
      case 'publish': return t('publishing')
      case 'choose': return t('waiting for your choice')
      default: return phase || t('pending')
    }
  }

  const jobStatus = (job: AnimationJob) => awaitingChoice(job) ? (
    <div role="status" style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
      <button type="button" className="ga-btn ga-btn-sm ga-btn-primary" onClick={() => setChoiceJob(job)}>
        {t('Choose variant ({n})').replace('{n}',
          String((job.candidates || []).filter((cand) => cand.ok).length))}
      </button>
    </div>
  ) : job.state === 'expired' ? (
    <div role="status"><span className="ga-tag">{t('Variants expired')}</span></div>
  ) : (
    <div role="status" style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
      <span className="ga-tag">
        {activeJob(job)
          ? t('Generating … ({phase})').replace('{phase}', phaseLabel(job.phase))
          : t('Failed: {error}').replace('{error}', job.error || t('Unknown error'))}
      </span>
      {failedJob(job) ? (() => {
        const retry = retryRequest(job)
        return <>
          {retry ? (
            <button type="button" className="ga-btn ga-btn-sm" onClick={() => setAnimationDialog(retry)}>
              {t('Retry')}
            </button>
          ) : null}
          <button type="button" className="ga-btn ga-btn-sm" onClick={() => { void dismissJob(job) }}>
            {t('Remove')}
          </button>
        </>
      })() : null}
    </div>
  )

  /** The base sets every pose should have its own clip in (the instance's `clip_sets`). */
  const baseSets = clipList.clip_sets || []
  const lampReason = (l: PoseLamp) => {
    const sets = l.missing.map((x) => setLabel(x, t)).join(', ')
    if (!l.files) return t('No clip file for this kind — a 3D figure plays nothing.')
    if (l.lamp === 'red') return t('No clip for {sets} and no neutral clip to fall back to.').replace('{sets}', sets)
    if (l.lamp === 'yellow') return t('{sets} figures fall back to the neutral clip.').replace('{sets}', sets)
    return t('A clip in every set.')
  }
  const toAnimate = isPose ? posesToAnimate(data.entries, clipList.clips, animMeta.groups,
    new Set(animationJobs.filter(activeJob).map((job) => job.key || ''))) : []
  /** "Run all": one generation per pose without a clip, Auto model, the default variant count. */
  const runAll = async () => {
    setRunAllOpen(false)
    setRunAllBusy(true)
    let started = 0
    const failed: string[] = []
    for (const key of toAnimate) {
      try {
        const r = await apiPost<{ task_id: string }>('/poses/animations/generate',
          { mode: 'entry', key, hint: '', backend: '', variants: animMeta.variants })
        jobStatuses.current.set(r.task_id, 'pending')
        setAnimationJobs((jobs) => [{ task_id: r.task_id, status: 'pending', mode: 'entry', key }, ...jobs])
        started++
      } catch (e) {
        failed.push(`${key}: ${(e as Error).message}`)
      }
    }
    setRunAllBusy(false)
    setJobsRefresh((value) => value + 1)
    toast(t('Started {n} animations').replace('{n}', String(started)))
    if (failed.length) toast(t('Error') + ': ' + failed.join('; '), 'error')
  }

  const jobsByKey = new Map<string, AnimationJob>()
  for (const job of animationJobs) {
    if (job.key && !jobsByKey.has(job.key)) jobsByKey.set(job.key, job)
  }

  // Switching the axis drops the open draft — the two catalogs share no keys.
  useEffect(() => {
    setDraft(null)
    setSelected('')
    setIsNew(false)
    setApproveOf('')
    setGroupFilter('')
  }, [axis, expressionSet])

  /** The poses a follow pose may name: solo ones only (a follow has no
   *  partner to play the other half). */
  const soloPoseKeys = useMemo(
    () => data.entries.filter((p) => p.participants === 1).map((p) => p.key).sort(),
    [data.entries],
  )

  /** Kinds with at least one clip file — "without clip" means none of these. */
  const clipKinds = useMemo(() => new Set(clipList.clips.map((c) => c.kind)), [clipList.clips])

  const list = useMemo(() => {
    const q = search.trim().toLowerCase()
    return data.entries.filter((p) => {
      if (isPose && onlyMissing && p.animation && clipKinds.has(p.animation)) return false
      if (isPose && groupFilter && (p.group || '') !== groupFilter) return false
      if (!q) return true
      return (
        p.key.includes(q) ||
        p.prompt.toLowerCase().includes(q) ||
        p.synonyms.some((s) => s.includes(q))
      )
    })
  }, [data.entries, search, onlyMissing, groupFilter, isPose, clipKinds])

  const missingCount = useMemo(
    () => data.entries.filter((p) => !p.animation || !clipKinds.has(p.animation)).length,
    [data.entries, clipKinds],
  )

  const select = useCallback(
    (key: string) => {
      const p = data.entries.find((x) => x.key === key)
      if (!p) return
      setSelected(key)
      setIsNew(false)
      setApproveOf('')
      setEntryTab('entry')
      openDraft({ ...p, synonyms: [...p.synonyms] })
    },
    [data.entries, openDraft],
  )

  const addNew = useCallback(() => {
    setEntryTab('entry')
    setSelected('')
    setIsNew(true)
    setApproveOf('')
    openDraft({ ...EMPTY })
  }, [openDraft])

  /** "Create pose entry" out of the catalog browser: back to the entry editor
   *  with a fresh pose draft whose animation is the kind just imported. The
   *  axis is already 'pose' — switching INTO the catalog forces it, so the
   *  axis-change effect below cannot wipe the draft right after it was set. */
  const startFromClip = useCallback(
    // `store` is what the importer knows and this form cannot: a clip that
    // went into the LICENSED library is licensed or adult material, and its
    // catalog entry belongs in this world's layer, not in a committed file.
    async (animation: string, store: Store = 'shared') => {
      setView('entries')
      setSelected('')
      setIsNew(true)
      setApproveOf('')
      openDraft({ ...EMPTY, key: animation, animation, store })
      await load()
    },
    [load, openDraft],
  )

  const startApprove = useCallback((c: Candidate) => {
    setSelected('')
    setIsNew(true)
    setApproveOf(c.raw_text)
    openDraft({ ...EMPTY, key: c.raw_text })
    setEntryTab('entry')
  }, [openDraft])

  const save = useCallback(async () => {
    if (!draft) return
    const key = draft.key.trim().toLowerCase()
    if (!key || !draft.prompt.trim()) {
      toast(t('Key and prompt text are required'), 'error')
      return
    }
    if (isPose && !draft.animation.trim()) {
      toast(t('An animation kind is required for poses'), 'error')
      return
    }
    if (isPose && !draft.group) {
      toast(t('A place type is required for poses'), 'error')
      return
    }
    // A multi-person pose has no sensible default slot count. It used to fall
    // back to 2 silently, which is how every pair pose in the catalog ended up
    // claiming two slots — including the ones whose bodies lie 6 cm apart and
    // fit on any single bed.
    const people = draft.participants || 1
    if (isPose && people > 1 && !(draft.places && draft.places >= 1 && draft.places <= people)) {
      toast(t('Choose how many marker slots this pose uses'), 'error')
      return
    }
    try {
      const body = {
        axis,
        set_id: isPose ? '' : expressionSet,
        key,
        prompt: draft.prompt,
        synonyms: draft.synonyms,
        label: draft.label || key,
        ...(isPose ? { label_de: draft.label_de || '' } : {}),
        store: draft.store || 'shared',
        ...(isPose
          ? {
              animation: draft.animation,
              participants: people,
              group: draft.group,
              finale_animation: draft.finale_animation || '',
              follow_pose: people > 1
                ? Object.fromEntries(ROLES.slice(0, people).map((r) => [r, followOf(draft.follow_pose, r)]))
                : followOf(draft.follow_pose, ''),
              lead_role: people > 1 && ROLES.slice(0, people).includes(draft.lead_role as Role)
                ? draft.lead_role : '',
              requires_package: draft.requires_package || '',
              // Group fields only: a solo pose occupies one place and never
              // turns, and the server drops them for one participant.
              ...(people > 1
                ? { places: draft.places, yaw_offset: draft.yaw_offset ?? 0 }
                : {}),
            }
          : {}),
      }
      if (approveOf) {
        await apiPost('/poses/candidates/approve', { ...body, raw_text: approveOf })
        toast(t('Candidate approved'))
      } else if (isNew) {
        await apiPost('/poses', body)
        toast(t('Saved'))
      } else {
        await apiPut(`/poses/${encodeURIComponent(key)}?axis=${axis}`, body)
        toast(t('Saved'))
      }
      setIsNew(false)
      setApproveOf('')
      setSelected(key)
      setDraftBase(JSON.stringify(draft))
      await load()
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
  }, [approveOf, axis, expressionSet, draft, isNew, isPose, load, t, toast])

  const remove = useCallback(async () => {
    if (!draft || isNew || (draft.deletable === false && !draft.resettable)) return
    try {
      await apiDelete(`/poses/${encodeURIComponent(draft.key)}?axis=${axis}&set_id=${axis === 'expression' ? encodeURIComponent(expressionSet) : ''}`)
      toast(draft.resettable ? t('Override reset') : t('Deleted'))
      setDeleteOpen(false)
      await loadClips()
      setDraft(null)
      setSelected('')
      await load()
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
  }, [axis, expressionSet, draft, isNew, load, loadClips, t, toast])

  /** Renames the selected pose's KEY. The server rewrites every stored
   *  reference of this world (character poses, pair interactions, invites,
   *  candidates, rendered variants); the draft keeps any unsaved edit. */
  const renameKey = useCallback(
    async (value: string) => {
      if (!draft || isNew) return
      const oldKey = draft.key
      const newKey = value.trim().toLowerCase()
      setRenameOpen(false)
      if (!newKey || newKey === oldKey) return
      try {
        const r = await apiPost<{ key: string; references: { failed: string[] } }>(
          `/poses/${encodeURIComponent(oldKey)}/rename?axis=${axis}`,
          { new_key: newKey, set_id: isPose ? '' : expressionSet },
        )
        toast(t('Key renamed') + `: ${oldKey} → ${r.key}`)
        if (r.references?.failed?.length) {
          toast(t('Not updated for') + ': ' + r.references.failed.join(', '), 'error')
        }
        const renamed = (d: Entry) => ({ ...d, key: r.key, synonyms: d.synonyms.filter((s) => s !== r.key) })
        setDraft((d) => (d ? renamed(d) : d))
        patchDraftBase(renamed)
        setSelected(r.key)
        await loadClips()
        await load()
      } catch (e) {
        toast(t('Error') + ': ' + (e as Error).message, 'error')
      }
    },
    [axis, expressionSet, isPose, draft, isNew, load, loadClips, patchDraftBase, t, toast],
  )

  /** The entry chosen for a candidate, by its text; the button beside it adds it. */
  const [synonymOf, setSynonymOf] = useState<Record<string, string>>({})
  const asSynonym = useCallback(
    async (c: Candidate, target: string) => {
      if (!target || busy) return
      setBusy(true)
      try {
        await apiPost('/poses/candidates/approve', {
          axis,
          set_id: isPose ? '' : expressionSet,
          raw_text: c.raw_text,
          as_synonym_of: target,
        })
        toast(t('Added as synonym') + `: ${target}`)
        await load()
      } catch (e) {
        toast(t('Error') + ': ' + (e as Error).message, 'error')
      } finally {
        setBusy(false)
      }
    },
    [axis, expressionSet, isPose, busy, load, t, toast],
  )

  const dismiss = useCallback(
    async (c: Candidate) => {
      if (busy) return
      setBusy(true)
      try {
        await apiPost('/poses/candidates/dismiss', { axis, set_id: isPose ? '' : expressionSet, raw_text: c.raw_text })
        setCandidates((prev) => prev.filter((x) => x.raw_text !== c.raw_text))
      } catch (e) {
        toast(t('Error') + ': ' + (e as Error).message, 'error')
      } finally {
        setBusy(false)
      }
    },
    [axis, expressionSet, isPose, busy, t, toast],
  )

  const dismissAll = useCallback(async () => {
    if (busy) return
    setBusy(true)
    try {
      const r = await apiPost<{ dismissed: number }>('/poses/candidates/dismiss_all', { axis, set_id: isPose ? '' : expressionSet })
      setCandidates([])
      toast(t('Dismissed {n} candidates').replace('{n}', String(r.dismissed)))
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setBusy(false)
    }
  }, [axis, expressionSet, isPose, busy, t, toast])

  const clearExpressionImages = useCallback(async () => {
    if (busy) return
    setBusy(true)
    try {
      const r = await apiPost<{ images_deleted?: number }>(
        '/poses/expression-images/clear',
        {},
      )
      toast(`${t('Rendered expression images cleared')}: ${r?.images_deleted ?? 0}`)
      setConfirmClear(false)
      void countExpressionImages()
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setBusy(false)
    }
  }, [busy, countExpressionImages, t, toast])

  const upd = useCallback(<K extends keyof Entry>(k: K, v: Entry[K]) => {
    setDraft((prev) => (prev ? { ...prev, [k]: v } : prev))
  }, [])

  // ── Place types ────────────────────────────────────────────────────────
  /** How many catalog entries name each place type — a type still in use
   *  cannot be removed, because its poses would become unplaceable. */
  const groupUsage = useMemo(() => {
    const out: Record<string, number> = {}
    for (const p of data.entries) {
      const g = p.group || ''
      if (g) out[g] = (out[g] || 0) + 1
    }
    return out
  }, [data.entries])

  const patchGroup = useCallback((key: string, patch: Partial<PlaceType>) => {
    setGroupsDraft((prev) =>
      prev[key] ? { ...prev, [key]: { ...prev[key], ...patch } } : prev,
    )
  }, [setGroupsDraft])

  const addGroup = useCallback(() => {
    const key = newGroupKey.trim().toLowerCase()
    if (!key) {
      toast(t('A key is required for a place type'), 'error')
      return
    }
    if (groupsDraft[key]) {
      toast(t('This place type already exists'), 'error')
      return
    }
    setGroupsDraft((prev) => ({
      ...prev,
      [key]: { label: key, root_drop: 0, default: '', needs_place: true, store: 'shared' },
    }))
    setNewGroupKey('')
  }, [groupsDraft, newGroupKey, setGroupsDraft, t, toast])

  const removeGroup = useCallback((key: string) => {
    setGroupsDraft((prev) => {
      const next = { ...prev }
      delete next[key]
      return next
    })
  }, [setGroupsDraft])

  /** The `root_drop` of one place type, as a FRACTION of the figure height —
   *  0 for an unknown or empty one. The clip surfaces calibrate their preview
   *  against a place type's body, and the figure has to sit as far under the
   *  marked surface as the server will put it. */
  const rootDropOf = useCallback(
    (group: string) => (data.groups || {})[group]?.root_drop ?? 0,
    [data.groups],
  )

  const transitionCount = isPose && draft
    ? (clipList.transitions || []).filter((rule) => rule.from === draft.key || rule.to === draft.key).length
    : 0

  /** "Create pose entry" from the catalog browser or the inbox replaces the open draft — asks first. */
  const createPoseFromClip = (animation: string, store?: Store) => guardEntry(() => { void startFromClip(animation, store) })

  const entryGuardDialog = (
    <ConfirmDialog open={leaveEntry !== null} title={t('Discard unsaved changes?')}
      message={t('The open entry has changes that were never saved. Continuing discards them.')}
      confirmLabel={t('Discard')} danger
      onConfirm={() => { const fn = leaveEntry; setLeaveEntry(null); fn?.() }}
      onClose={() => setLeaveEntry(null)} />
  )

  const viewSwitch = (
    <>
      <SubTabs value={view} tabs={(['entries', 'library', 'catalog', 'inbox', 'transitions'] as View[]).map((v) => ({ id: v, label: t(VIEW_LABELS[v]) }))}
        onChange={(v) => {
          const go = () => {
            // Every other surface is about POSE animations — pinning the axis
            // here keeps "create pose entry" (and the Library's "Used by")
            // from landing on the expression catalog, and out of reach of the
            // axis-change reset.
            if (v !== 'entries') setAxis('pose')
            setView(v)
          }
          // Pinning the axis drops an expression draft (the axis-change reset); the Library and the
          // other views only ever run on the pose axis, so that question never meets the Library's.
          if (view === 'transitions') guardEditors(go)
          else if (v !== 'entries' && axis !== 'pose') guardEntry(() => guardEditors(go))
          else guardLeaveLibrary(go)
        }} />
      {leaveEditorsDialog}
    </>
  )

  if (view === 'library') {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
        {viewSwitch}
        {libraryFocus?.pose ? (
          <div style={{ marginBottom: 8 }}>
            <button type="button" className="ga-btn ga-btn-sm" onClick={() => guardLeaveLibrary(() => setView('entries'))}>
              ← {t('Back to the pose')} <code>{libraryFocus.pose}</code>
            </button>
          </div>
        ) : null}
        <ClipLibrary listing={clipList} poses={data.entries} onReload={reloadLibrary}
          rootDropOf={rootDropOf} focus={libraryFocus}
          onOpenPose={(key) => {
            const open = () => { setView('entries'); select(key) }
            // Both drafts would go: ONE question naming both, not the Library's and then the entry's.
            if (libraryUnsavedRef.current && entryDirtyRef.current) {
              setLeaveBoth(true)
              setLeaveLibrary(() => open)
            } else guardLeaveLibrary(() => guardEntry(open))
          }}
          onUnsaved={onLibraryUnsaved} />
        <ConfirmDialog open={leaveLibrary !== null} title={t('Discard unsaved changes?')}
          message={leaveBoth
            ? t('The Clip Library holds edits of the open clip, and the open entry has changes — neither was saved. Opening the pose discards both.')
            : t('The Clip Library holds edits of the open clip that were never saved. Leaving it discards them.')}
          confirmLabel={t('Discard')} danger
          onConfirm={() => { const fn = leaveLibrary; setLeaveLibrary(null); setLeaveBoth(false); fn?.() }}
          onClose={() => { setLeaveLibrary(null); setLeaveBoth(false) }} />
        {entryGuardDialog}
      </div>
    )
  }

  if (view === 'transitions') {
    const openJobs = transitionJobs.filter((job) => job.state === 'awaiting_choice' || job.status === 'pending'
      || job.status === 'running').length
    return (
      <div className="ga-poses-sub" style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
        {viewSwitch}
        <div className="ga-poses-inner" style={{ alignItems: 'center' }}>
          <SubTabs<'rules' | 'suggested' | 'jobs'> inline value={transitionTab} onChange={(tab) => guardEditors(() => setTransitionTab(tab))} tabs={[
            { id: 'rules', label: t('Rules') },
            { id: 'suggested', label: `${t('Suggested')} (${missCount ?? '…'})` },
            { id: 'jobs', label: `${t('Jobs')} (${transitionJobs.length}${openJobs ? `, ${openJobs} ${t('open')}` : ''})` },
          ]} />
          <span style={{ flex: 1 }} />
          <button type="button" className="ga-btn ga-btn-sm" onClick={() => guardEditors(() => { setTransitionPrefill(null); setTransitionOpen(true) })}>
            {t('Generate transition…')}</button>
        </div>
        {transitionError ? <p role="alert" className="ga-hint">{t('Error')}: {transitionError}</p> : null}
        {transitionTab === 'suggested' ? (
          <TransitionMisses refresh={transitionRefresh} onCount={setMissCount}
            onStarted={() => { setTransitionRefresh((n) => n + 1); setTransitionTab('jobs') }}
            onPick={(m) => {
              setTransitionPrefill({ start_pose: m.start_pose, target_pose: m.target_pose,
                start_role: m.start_role, target_role: m.target_role, cset: m.cset })
              setTransitionOpen(true)
            }} />
        ) : transitionTab === 'jobs' ? (
          <div style={{ overflowY: 'auto', minHeight: 0 }} data-testid="transition-jobs">
            {!transitionJobs.length ? <div className="ga-hint">{t('No transition jobs.')}</div> : null}
            {transitionJobs.map((job) => <div key={job.task_id} style={{ display: 'flex', gap: 8, padding: '3px 0', alignItems: 'center',
              borderBottom: '1px solid var(--border, #30363d)' }}>
              <LampDot lamp={job.state === 'published' ? 'green' : job.status === 'failed' || job.status === 'cancelled' ? 'red'
                : job.state === 'awaiting_choice' ? 'yellow' : 'grey'} title={t(job.state || job.phase || job.status)} />
              <span>{job.request.start_pose} → {job.request.target_pose} · {t(job.state || job.phase || job.status)}</span>
              {job.error ? <span role="alert" className="ga-hint">{job.error}</span> : null}
              {job.state === 'awaiting_choice' ? <button type="button" className="ga-btn ga-btn-sm ga-btn-primary" onClick={() => setTransitionChoice(job)}>{t('Choose a transition')}</button> : null}
              {['failed', 'cancelled'].includes(job.status) || ['published', 'discarded', 'expired'].includes(job.state || '')
                ? <button type="button" className="ga-btn ga-btn-sm" onClick={() => {
                  void apiPost(`/poses/transition-jobs/${job.task_id}/dismiss`, {}).then(() => setTransitionRefresh((n) => n + 1))
                    .catch((error: Error) => setTransitionError(error.message))
                }}>{t('Dismiss')}</button> : null}
            </div>)}
          </div>
        ) : (
          <UnsavedScopeProvider scope={editors}>
            <ClipTransitions key={transitionRefresh} poses={data.entries} onSaved={() => { void loadClips() }} />
          </UnsavedScopeProvider>
        )}
        {transitionOpen ? <PoseTransitionDialog poses={data.entries} listing={clipList} initial={transitionPrefill ?? undefined}
          onClose={() => setTransitionOpen(false)}
          onStarted={() => { setTransitionOpen(false); setTransitionRefresh((n) => n + 1); setTransitionTab('jobs') }} /> : null}
        {transitionChoice ? <PoseTransitionChoice key={transitionChoice.task_id} job={transitionChoice} poses={data.entries} listing={clipList}
          onClose={() => setTransitionChoice(null)} onDecided={() => {
            setTransitionChoice(null); setTransitionRefresh((n) => n + 1); void reloadLibrary()
          }} /> : null}
      </div>
    )
  }

  if (view === 'catalog' || view === 'inbox') {
    // Full-height column: the browser's panes scroll on their own inside it
    // (facets, list, preview+import), the page itself does not — otherwise
    // the import button sat below the browser's bottom edge.
    return (
      <div className="ga-poses-sub" style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
        {viewSwitch}
        {view === 'catalog'
          ? <ClipCatalog onCreatePose={createPoseFromClip} rootDropOf={rootDropOf} />
          : <ClipInbox onCreatePose={createPoseFromClip} rootDropOf={rootDropOf} />}
        {entryGuardDialog}
      </div>
    )
  }

  return (
    // The view switch sits ABOVE the two columns, not inside the list pane:
    // collapsing the pane must not take the way back to Library/Import with it.
    <div className="ga-poses-sub" style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      {viewSwitch}
      {!isPose && <UnsavedScopeProvider scope={editors}><ExpressionSetsEditor selected={expressionSet}
        reloadKey={data.entries.map(e => e.key).join(',')} onSaved={load}
        labels={Object.fromEntries(data.entries.map(e => [e.key, e.label || e.key]))}
        worldOnlyMembers={data.entries.filter(e => e.store === 'world' && !e.resettable).map(e => e.key)}
        onSelect={id => {
          const original = data.entries.find(e => e.key === selected)
          if (draft && (isNew || JSON.stringify(draft) !== JSON.stringify(original))) setPendingSet(id)
          else setExpressionSet(id)
        }} /></UnsavedScopeProvider>}
      <div className="ga-twocol">
        <ListPane id="poses" label={t('Catalog')}>
            <ListHeader
            title={t('Catalog')}
            onNew={() => guardEntry(addNew)}
          />

          <div style={{ display: 'flex', gap: 6, marginBottom: 8 }}
            title={t('The catalog is the closed set of render keys: a pose key carries the body-posture prompt and the animation kind, an expression key the facial prompt. Free text is matched onto a key — it never creates one.')}>
            {(['pose', 'expression'] as Axis[]).map((a) => (
              <button
                key={a}
                type="button"
                className={`ga-btn ga-btn-sm${axis === a ? ' ga-btn-primary' : ''}`}
                onClick={() => { if (a !== axis) guardEntry(() => guardEditors(() => setAxis(a))) }}
              >
                {a === 'pose' ? t('Poses') : t('Expressions')}
              </button>
            ))}
          </div>

          {data.problems.length ? (
            <div className="ga-form-hint" style={{ color: 'var(--warn, #d29922)' }}>
              {data.problems.map((p) => (
                <div key={p}>⚠ {p}</div>
              ))}
            </div>
          ) : null}

          {/* Place types — the finite vocabulary a marker speaks. Collapsed by
              default so it does not eat the catalog list's height; opened, it
              scrolls INSIDE a capped box (the column has no scrollbar of its
              own, so a full-height block would push the two lists below it out
              of view). */}
          {isPose ? (
            <div style={{ marginBottom: 8, flex: '0 0 auto' }}>
              <button
                type="button"
                className="ga-btn ga-btn-sm"
                style={{ width: '100%' }}
                onClick={() => setShowGroups((v) => !v)}
              >
                {showGroups ? '▾' : '▸'} {t('Place types')} ({Object.keys(groupsDraft).length})
              </button>
              {showGroups ? (
                <div style={{ marginTop: 6, maxHeight: '40vh', overflowY: 'auto', paddingRight: 4 }}>
                  <p className="ga-form-hint" style={{ margin: '0 0 6px' }}>
                    {t('A marker names a place type; every pose belongs to exactly one. Root drop × 1.70 m is how far a figure’s root sinks below the marked surface.')}
                  </p>
                  {Object.entries(groupsDraft).map(([key, g]) => {
                    const used = groupUsage[key] || 0
                    const poses = data.entries.filter((p) => (p.group || '') === key)
                    return (
                      <div key={key} className="ga-fieldset">
                        <div
                          className="ga-fieldset-title"
                          style={{ display: 'flex', alignItems: 'center', gap: 6 }}
                        >
                          <code style={{ flex: 1 }}>{key}</code>
                          <button
                            type="button"
                            className="ga-btn ga-btn-sm ga-btn-danger"
                            disabled={used > 0}
                            title={
                              used
                                ? `${t('Still in use — reassign these poses first')} (${used})`
                                : t('Remove this place type')
                            }
                            onClick={() => removeGroup(key)}
                          >
                            ×
                          </button>
                        </div>
                        <Field label={t('Label')}>
                          <input
                            className="ga-input"
                            value={g.label}
                            onChange={(e) => patchGroup(key, { label: e.target.value })}
                          />
                        </Field>
                        <Field
                          label={t('Root drop')}
                          hint={`× 1.70 m = ${(g.root_drop * REFERENCE_HEIGHT_M).toFixed(2)} m`}
                        >
                          <input
                            className="ga-input"
                            type="number"
                            min={0}
                            max={1}
                            step={0.001}
                            value={g.root_drop}
                            onChange={(e) =>
                              patchGroup(key, { root_drop: Number(e.target.value) })
                            }
                          />
                        </Field>
                        <Field
                          label={t('Needs a marker')}
                          tip={t('On: a pose of this type is only possible where a marker of it stands. Off: the poses are offered anywhere in the room, take no place and their spot is never named.')}
                        >
                          <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                            <input
                              type="checkbox"
                              checked={g.needs_place !== false}
                              onChange={(e) =>
                                patchGroup(key, { needs_place: e.target.checked })
                              }
                            />
                            <span style={{ fontSize: '0.85em', opacity: 0.75 }}>
                              {g.needs_place !== false
                                ? t('a marker is required')
                                : t('no marker needed')}
                            </span>
                          </label>
                        </Field>
                        <Field
                          label={t('Stored in')}
                          tip={t('The shared catalog travels with the repository; this world keeps its own version in its world.db, which overrides the shared one for the same key and is never committed.')}
                        >
                          <select
                            className="ga-input"
                            value={g.store || 'shared'}
                            onChange={(e) => patchGroup(key, { store: e.target.value as Store })}
                          >
                            <option value="shared">{t('shared catalog (committed)')}</option>
                            <option value="world">{t('this world (never committed)')}</option>
                          </select>
                        </Field>
                        <Field
                          label={t('Default pose')}
                          tip={t('The pose a click on such a marker sets. It has to be a pose of this place type — only a place type without poses may stay empty.')}
                        >
                          <select
                            className="ga-input"
                            value={g.default}
                            onChange={(e) => patchGroup(key, { default: e.target.value })}
                          >
                            {!poses.length ? (
                              // A place type only just added has no poses yet: a
                              // pose can only name a type that already exists, so
                              // the default arrives with the first pose.
                              <option value="">{t('— none —')}</option>
                            ) : !g.default ? (
                              // With poses the server demands a real default —
                              // show the gap instead of silently rendering the
                              // first pose while the value is still empty.
                              <option value="" disabled>
                                {t('— pick a default pose —')}
                              </option>
                            ) : null}
                            {poses.map((p) => (
                              <option key={p.key} value={p.key}>
                                {p.key}
                              </option>
                            ))}
                          </select>
                        </Field>
                        <Field
                          label={t('Follow pose')}
                          tip={t('The pose a figure goes into when a pose of this type ends normally, unless the pose names its own. Any solo pose, of any place type.')}
                        >
                          <select
                            className="ga-input"
                            value={g.follow || ''}
                            onChange={(e) => patchGroup(key, { follow: e.target.value })}
                          >
                            <option value="">{t('— none —')}</option>
                            {soloPoseKeys.map((k) => (
                              <option key={k} value={k}>{k}</option>
                            ))}
                            {g.follow && !soloPoseKeys.includes(g.follow) ? (
                              <option value={g.follow}>{g.follow} ({t('unknown')})</option>
                            ) : null}
                          </select>
                        </Field>
                      </div>
                    )
                  })}
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    <input
                      className="ga-input"
                      style={{ flex: 1, minWidth: 90 }}
                      placeholder={t('new key')}
                      value={newGroupKey}
                      onChange={(e) => setNewGroupKey(e.target.value)}
                    />
                    <button type="button" className="ga-btn ga-btn-sm" onClick={addGroup}>
                      + {t('Place type')}
                    </button>
                  </div>
                  <DetailToolbar inline dirty={groupsRecord.dirty} saving={groupsRecord.saving} onDiscard={groupsRecord.discard}
                    onSave={() => { void groupsRecord.save().then((ok) => { if (ok) void load() }) }} />
                </div>
              ) : null}
            </div>
          ) : null}

          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginBottom: 8 }}>
            {isPose ? <>
              <button type="button" className="ga-btn ga-btn-sm"
                onClick={() => setAnimationDialog({ mode: 'free' })}>
                {t('New from description')}
              </button>
              {animationJobs.filter((job) => {
                const hasEntry = data.entries.some((entry) => entry.key === job.key)
                // An entry row shows only its NEWEST job; every other job still
                // waiting for a choice stays reachable here.
                const inRow = hasEntry && jobsByKey.get(job.key || '')?.task_id === job.task_id
                return (!hasEntry && (activeJob(job) || failedJob(job)))
                  || (awaitingChoice(job) && !inRow)
              }).map((job) => (
                <div key={job.task_id} style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  {job.key ? <code>{job.key}</code> : null}{jobStatus(job)}
                </div>
              ))}
            </> : null}
            <input
              className="ga-input"
              placeholder={t('Search…')}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            {isPose ? (
              <label style={{ display: 'flex', gap: 6, alignItems: 'center', fontSize: '0.8em' }}>
                <input
                  type="checkbox"
                  checked={onlyMissing}
                  onChange={(e) => setOnlyMissing(e.target.checked)}
                />
                <span>
                  {t('Without clip')} ({missingCount})
                </span>
              </label>
            ) : null}
            {isPose && Object.keys(data.groups || {}).length ? (
              <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                {Object.entries(data.groups || {}).map(([key, g]) => (
                  <button
                    key={key}
                    type="button"
                    className={`ga-btn ga-btn-sm${groupFilter === key ? ' ga-btn-primary' : ''}`}
                    title={`${g.label} (${groupUsage[key] || 0})`}
                    // clicking the active chip clears the filter again
                    onClick={() => setGroupFilter((prev) => (prev === key ? '' : key))}
                  >
                    {g.label || key}
                  </button>
                ))}
              </div>
            ) : null}
          </div>

          <ul className="ga-list">
            {!list.length ? <li className="ga-list-empty">{t('No entries')}</li> : null}
            {list.map((p) => (
              <li key={p.key}>
                <button
                  type="button"
                  className={`ga-list-row${selected === p.key ? ' is-active' : ''}`}
                  onClick={() => guardEntry(() => select(p.key))}
                >
                  {isPose ? (() => {
                    const l = poseLamp(p.animation, clipList.clips, baseSets)
                    return <span style={{ marginRight: 6, alignSelf: 'center' }}><LampDot lamp={l.lamp} title={lampReason(l)} /></span>
                  })() : null}
                  <span className="ga-list-row-main">
                    {isPose ? <code>{p.key}</code> : <span title={p.key}>{p.label || p.key}</span>}
                    {isPose ? (
                      <span
                        className="ga-list-row-sub"
                        style={{ opacity: p.animation && p.group ? 1 : 0.4 }}
                      >
                        — {p.animation || t('no animation')} ·{' '}
                        {p.group || t('no place type')}
                      </span>
                    ) : null}
                  </span>
                  {isPose && p.participants > 1 ? (
                    <span className="ga-source" title={t('Takes {n} people').replace('{n}', String(p.participants))}>
                      {p.participants === 2 ? t('pair') : t('group of {n}').replace('{n}', String(p.participants))}
                    </span>
                  ) : null}
                  {isPose && p.label_de_missing ? (
                    <span className="ga-source">{t('No German label')}</span>
                  ) : null}
                  {p.movement ? <span className="ga-source">{t('movement')}</span> : null}
                  {p.is_default ? <span className="ga-source">{t('default')}</span> : null}
                  {p.store === 'world'
                    ? <span className="ga-source">{t('world')}</span> : null}
                </button>
                {isPose && jobsByKey.has(p.key) && (() => {
                  const job = jobsByKey.get(p.key)!
                  return activeJob(job) || failedJob(job) || awaitingChoice(job) ? jobStatus(job) : null
                })()}
              </li>
            ))}
          </ul>

          {isPose ? (
            <div data-testid="run-all" style={{ borderTop: '1px solid var(--border, #30363d)', paddingTop: 8, marginTop: 8,
              display: 'flex', flexDirection: 'column', gap: 4 }}>
              {toAnimate.length ? (
                <button type="button" className="ga-btn ga-btn-sm ga-btn-primary" disabled={!animMeta.models || runAllBusy}
                  title={t('Generates an animation for every solo pose whose kind has no clip file yet; poses with a clip are skipped. One hub job per variant, plus one LLM call per pose for the motion captions.')}
                  onClick={() => setRunAllOpen(true)}>
                  {t('Run all: animate {n} poses (+{jobs} jobs)').replace('{n}', String(toAnimate.length))
                    .replace('{jobs}', String(toAnimate.length * animMeta.variants))}
                </button>
              ) : <span className="ga-hint">{t('Everything is current — every animatable pose has a clip.')}</span>}
              {!animMeta.models ? <span className="ga-hint">{t('No pose-animation model is routed')} — <SettingsLink section={ROUTING_SECTION}>{t('open the routing')}</SettingsLink>.</span> : null}
            </div>
          ) : (
            <div style={{ borderTop: '1px solid var(--border, #30363d)', paddingTop: 8, marginTop: 8 }}>
              <button type="button" className="ga-btn ga-btn-sm ga-btn-danger" data-testid="clear-expression-images"
                disabled={busy || !exprImages}
                title={t('Deletes all expression images. To remove only incompatible history, use the per-character cleanup preview.')}
                onClick={() => setConfirmClear(true)}>
                {t('Clear rendered expression images ({n} images)').replace('{n}', exprImages === null ? '…' : String(exprImages))}
              </button>
            </div>
          )}
        </ListPane>

        <section className="ga-twocol-right">
          <SubTabs value={entryTab} onChange={setEntryTab}
            tabs={[{ id: 'entry', label: t('Entry') }, { id: 'candidates', label: `${t('Candidates')} (${candidates.length})` }]} />
          {entryTab === 'candidates' ? (
          <div
            style={{
              display: 'flex', flexDirection: 'column', minHeight: 0, overflowY: 'auto',
            }}
          >
            <div
              style={{
                display: 'flex', alignItems: 'center', justifyContent: 'space-between',
                gap: 8, marginBottom: 4,
              }}
            >
              <h4 style={{ margin: 0 }}>
                {t('Candidates')} ({candidates.length})
              </h4>
              {candidates.length > 0 && (
                <button
                  type="button"
                  className="ga-btn ga-btn-sm"
                  disabled={busy}
                  onClick={() => ask({ title: t('Dismiss all'), confirmLabel: t('Yes, dismiss'), run: dismissAll,
                    message: t('Dismiss all {n} open candidates?').replace('{n}', String(candidates.length)) })}
                >
                  {t('Dismiss all')}
                </button>
              )}
            </div>
            <p className="ga-hint" style={{ marginTop: 0 }}>
              {t('Free text that landed on the default key. Approve it as its own entry, attach it as a synonym, or dismiss it. "Seen" counts first sightings per server run.')}
            </p>
            {!candidates.length ? (
              <div className="ga-list-empty">{t('No open candidates')}</div>
            ) : (
              <ul className="ga-list">
                {candidates.map((c) => (
                  <li
                    key={c.raw_text}
                    style={{
                      display: 'grid',
                      gridTemplateColumns: 'minmax(0, 1fr) auto',
                      gap: 8,
                      alignItems: 'center',
                      padding: '4px 0',
                      borderBottom: '1px solid var(--border, #30363d)',
                    }}
                  >
                    <div style={{ display: 'flex', gap: 8, minWidth: 0, alignItems: 'baseline' }}>
                      <code style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={c.raw_text}>{c.raw_text}</code>
                      <span className="ga-hint" style={{ whiteSpace: 'nowrap' }}>
                        {t('seen')} {c.count}× · {t('nearest')}: {c.nearest_key || '–'}
                      </span>
                    </div>
                    <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                      <button
                        type="button"
                        className="ga-btn ga-btn-sm"
                        onClick={() => guardEntry(() => startApprove(c))}
                      >
                        {t('Approve')}
                      </button>
                      <select
                        className="ga-input"
                        style={{ maxWidth: 180 }}
                        value={synonymOf[c.raw_text] || ''}
                        disabled={busy}
                        onChange={(e) => setSynonymOf((s) => ({ ...s, [c.raw_text]: e.target.value }))}
                      >
                        <option value="">{t('As synonym of…')}</option>
                        {data.entries.map((p) => (
                          <option key={p.key} value={p.key}>
                            {p.key}
                          </option>
                        ))}
                      </select>
                      <button type="button" className="ga-btn ga-btn-sm" disabled={busy || !synonymOf[c.raw_text]}
                        onClick={() => { void asSynonym(c, synonymOf[c.raw_text]) }}>
                        {t('Add as synonym')}
                      </button>
                      <button
                        type="button"
                        className="ga-btn ga-btn-sm"
                        onClick={() => ask({ title: t('Dismiss'), confirmLabel: t('Dismiss'), run: () => dismiss(c),
                          message: `${t('Dismiss this candidate?')} “${c.raw_text}”` })}
                      >
                        {t('Dismiss')}
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
          ) : !draft ? (
            <div className="ga-placeholder">{t('Pick an entry or create a new one.')}</div>
          ) : (
            <>
              <DetailToolbar
                title={
                  approveOf
                    ? `${t('Approve candidate')}: ${approveOf}`
                    : isNew
                      ? isPose
                        ? t('New pose')
                        : t('New expression')
                      : draft.key
                }
                saveKind={isNew ? 'create' : undefined}
                dirty={isNew ? entryDirty || undefined : entryDirty}
                onSave={save}
                onDiscard={isNew ? undefined : () => setDraft(JSON.parse(draftBase) as Entry | null)}
                onCancel={isNew ? () => { openDraft(null); setIsNew(false); setApproveOf('') } : undefined}
                onDelete={isNew || draft.deletable === false || draft.resettable ? undefined : () => setDeleteOpen(true)}
              />
              {!isNew && draft.resettable && <button type="button" className="ga-btn ga-btn-sm"
                onClick={() => setDeleteOpen(true)}>{t('Reset World override')}</button>}
              {/* Three columns on one screen (A110): identity · animation · preview. Long
                  explanations sit in the ⓘ mouse-over of each field. */}
              <div className="ga-form" style={{ display: 'grid',
                gridTemplateColumns: isPose ? 'minmax(240px, 1fr) minmax(240px, 1fr) minmax(300px, 340px)' : 'minmax(0, 720px)',
                gap: 14, alignItems: 'start' }}>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  <Field
                    label={t('Key')}
                    tip={t('Canonical name, lowercase (e.g. sitting). This is the render and cache key.')}
                  >
                    <div style={{ display: 'flex', gap: 8 }}>
                      <input
                        className="ga-input"
                        value={draft.key}
                        disabled={!isNew}
                        onChange={(e) => upd('key', e.target.value)}
                      />
                      {!isNew && draft.renamable !== false ? (
                        <button className="ga-btn ga-btn-sm" style={{ whiteSpace: 'nowrap' }}
                          onClick={() => setRenameOpen(true)}>
                          {t('Rename key')}
                        </button>
                      ) : null}
                    </div>
                  </Field>

                <Field
                  label={isPose ? t('Pose text') : t('Expression text')}
                  hint={
                    isPose
                      ? t('Body posture for the image generation — arms, legs, posture. Third person, no names.')
                      : t('Facial expression for the image generation — brow, eyes, mouth. Third person, no names.')
                  }
                >
                  <textarea
                    className="ga-textarea"
                    rows={3}
                    value={draft.prompt}
                    onChange={(e) => upd('prompt', e.target.value)}
                  />
                </Field>

                <Field
                  label={t('Synonyms')}
                  tip={t('Comma-separated. Free text matching one of these lands on this key directly, without an embedding lookup.')}
                >
                  <CommaListInput
                    value={draft.synonyms}
                    onChange={(next) => upd('synonyms', next)}
                  />
                </Field>

                {!isPose && <Field label={t('Expression label')}>
                  <input className="ga-input" maxLength={80} value={draft.label || ''}
                    onChange={e => upd('label', e.target.value)} />
                </Field>}
                {isPose && <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                  <Field label={t('Label (en)')}
                    tip={t('Gerund phrase, e.g. “dancing”. Empty = the key.')}>
                    <input className="ga-input" maxLength={80} value={draft.label || ''}
                      onChange={(e) => upd('label', e.target.value)} />
                  </Field>
                  <Field label={t('Label (de)')}
                    tip={t('Noun form, e.g. “Tanzen”. Used in German sentences.')}>
                    <input className="ga-input" maxLength={80} value={draft.label_de || ''}
                      onChange={(e) => upd('label_de', e.target.value)} />
                  </Field>
                </div>}

                <Field
                  label={t('Stored in')}
                  tip={t('The shared catalog travels with the repository. Pick this'
                          + ' world for an entry that must never be committed —'
                          + ' a licensed or adult clip; it lives in the world.db. An'
                          + ' entry is only reachable in the game once it is in one of'
                          + ' the two, and the world layer wins over the shared file'
                          + ' for the same key.')}
                >
                  <select
                    className="ga-input"
                    value={draft.store || 'shared'}
                    onChange={(e) => upd('store', e.target.value as Store)}
                  >
                    <option value="shared">{t('shared catalog (committed)')}</option>
                    <option value="world">{t('this world (never committed)')}</option>
                  </select>
                </Field>

                {isPose ? (
                  <Field
                    label={t('Belongs to package')}
                    tip={t('A pose of a package is offered only while that package is active in this world, and only to characters who can take part in it. Without a package the pose is always offered.')}
                  >
                    <select
                      className="ga-input"
                      value={draft.requires_package || ''}
                      onChange={(e) => upd('requires_package', e.target.value)}
                    >
                      <option value="">{t('— none —')}</option>
                      {(packages || []).map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.label}{p.loaded ? '' : ` (${t('not active')})`}
                        </option>
                      ))}
                      {/* keep a package that is not installed here */}
                      {draft.requires_package && !packages?.some((p) => p.id === draft.requires_package) ? (
                        <option value={draft.requires_package}>
                          {draft.requires_package}{packages ? ` (${t('not installed')})` : ''}
                        </option>
                      ) : null}
                    </select>
                  </Field>
                ) : null}

                {isPose ? (
                  <Field
                    label={t('Participants')}
                    tip={t('How many people the pose takes: 1 = alone, 2 = a pair (kissing, embracing), 3 to 5 = a group, started only through a furniture action. A multi-person pose is skipped when a single-character image is rendered. A clip with roles sets it.')}
                  >
                    <input
                      className="ga-input"
                      type="number"
                      min={1}
                      max={MAX_PARTICIPANTS}
                      step={1}
                      value={draft.participants || 1}
                      onChange={(e) => {
                        const n = Math.max(1, Math.min(MAX_PARTICIPANTS, Math.round(Number(e.target.value) || 1)))
                        setDraft((d) => (d ? { ...d, participants: n,
                          places: d.places && d.places > n ? n : d.places } : d))
                      }}
                    />
                  </Field>
                ) : null}

                </div>
                {isPose ? (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                    {(() => {
                      const l = poseLamp(draft.animation, clipList.clips, baseSets)
                      return (
                        <div data-testid="pose-lamp" style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                          <LampDot lamp={l.lamp} title={lampReason(l)} /><span className="ga-hint">{lampReason(l)}</span>
                        </div>
                      )
                    })()}
                    <Field
                      label={t('Animation')}
                      tip={t('Clip kind a 3D figure plays. Options come from the clips present in shared/models/clips.')}
                    >
                      <select
                        className="ga-input"
                        value={draft.animation}
                        onChange={(e) => {
                          const kind = e.target.value
                          // a clip with roles has no solo half: the pose takes one
                          // participant per role
                          setDraft((d) => (d ? { ...d, animation: kind,
                            participants: data.role_counts?.[kind] ?? d.participants } : d))
                        }}
                      >
                        <option value="">{t('— pick a kind —')}</option>
                        {data.kinds.map((k) => (
                          <option key={k} value={k}>
                            {(data.role_counts?.[k] ?? 1) === 2 ? `${k} — ${t('pair')}`
                              : (data.role_counts?.[k] ?? 1) > 2
                                ? `${k} — ${t('group of {n}').replace('{n}', String(data.role_counts?.[k]))}`
                                : k}
                          </option>
                        ))}
                        {/* keep an animation whose clip has since been removed */}
                        {draft.animation && !data.kinds.includes(draft.animation) ? (
                          <option value={draft.animation}>
                            {draft.animation} ({t('no clip')})
                          </option>
                        ) : null}
                      </select>
                    </Field>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      {(draft.participants || 1) === 1 && (approveOf || !isNew) ? (
                        <button type="button" className="ga-btn ga-btn-sm" style={{ whiteSpace: 'nowrap' }}
                          title={t('One hub job per variant ({n} by default, changeable in the dialog), plus one LLM call for the motion captions. You pick one variant afterwards.')
                            .replace('{n}', String(animMeta.variants))}
                          disabled={animationJobs.some((job) => job.key === draft.key && activeJob(job))}
                          onClick={() => {
                            const entry = data.entries.find((item) => item.key === draft.key)
                            setAnimationDialog(approveOf
                              ? { mode: 'candidate', rawText: approveOf }
                              : { mode: 'entry', entryKey: draft.key, prompt: entry?.prompt || draft.prompt })
                          }}>
                          {(approveOf ? t('Generate new (+{n} jobs)') : draft.animation ? t('Regenerate (+{n} jobs)')
                            : t('Generate animation (+{n} jobs)')).replace('{n}', String(animMeta.variants))}
                        </button>
                      ) : null}
                      {draft.animation && data.kinds.includes(draft.animation) ? (
                        <button type="button" className="ga-btn ga-btn-sm" style={{ whiteSpace: 'nowrap' }}
                          title={t('Show this clip in the Library — preview, orientation, heights')}
                          onClick={() => openInLibrary(draft.animation, draft.key)}>
                          {t('Library →')}
                        </button>
                      ) : null}
                    </div>
                    {(data.role_counts?.[draft.animation] ?? 1) > 1 ? (
                      <div className="ga-form-hint">
                        {t('Clip with {n} roles: {n} figures play it together at one anchor — this pose takes {n} participants.')
                          .split('{n}').join(String(data.role_counts?.[draft.animation]))}
                      </div>
                    ) : null}
                    <Field
                      label={t('Finale clip')}
                      tip={t('Optional closing clip: one participant plays it once inside the running action, then goes back to the pose’s own clip. It needs as many roles as the pose has participants, a solo pose a solo clip. Left empty, a package may assign one by its naming rule (shown as “automatic”). Offers with a finale are marked in the HUD.')}
                    >
                      <select
                        className="ga-input"
                        value={draft.finale_animation || ''}
                        onChange={(e) => upd('finale_animation', e.target.value)}
                      >
                        <option value="">
                          {draft.finale_auto
                            ? t('— automatic: {kind} —').replace('{kind}', draft.finale_auto)
                            : t('— none —')}
                        </option>
                        {data.kinds
                          .filter((k) => (data.role_counts?.[k] ?? 1) === (draft.participants || 1))
                          .map((k) => <option key={k} value={k}>{k}</option>)}
                        {draft.finale_animation && !data.kinds.includes(draft.finale_animation) ? (
                          <option value={draft.finale_animation}>
                            {draft.finale_animation} ({t('no clip')})
                          </option>
                        ) : null}
                      </select>
                      {(() => {
                        const finale = draft.finale_animation || draft.finale_auto || ''
                        return finale && data.kinds.includes(finale) ? (
                          <button type="button" className="ga-btn ga-btn-sm"
                            title={t('Show this clip in the Library — preview, orientation, heights')}
                            onClick={() => openInLibrary(finale, draft.key)}>
                            {t('Open in library')}
                          </button>
                        ) : null
                      })()}
                    </Field>
                    <Field
                      label={t('Follow pose')}
                      tip={t('The pose a figure goes into when this one ends normally — finished, or ended from the HUD — instead of standing up: lying on after a scene in bed, catching breath after a dance. A multi-person pose names one per role. Left empty, a package or the place type decides (shown as “automatic”). Only solo poses can follow.')}
                    >
                      {rolesFor(draft.participants || 1).map((role) => {
                        const own = followOf(draft.follow_pose, role)
                        const auto = followOf(draft.follow_auto, role)
                        return (
                          <label key={role || 'solo'} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                            {role ? <span style={{ minWidth: 52 }}>{t('Role {role}').replace('{role}', role.toUpperCase())}</span> : null}
                            <select
                              className="ga-input"
                              value={own}
                              onChange={(e) => upd('follow_pose', role
                                ? { ...Object.fromEntries(ROLES.slice(0, draft.participants || 1)
                                    .map((r) => [r, followOf(draft.follow_pose, r)])), [role]: e.target.value }
                                : e.target.value)}
                            >
                              <option value="">
                                {auto ? t('— automatic: {pose} —').replace('{pose}', auto) : t('— none —')}
                              </option>
                              {soloPoseKeys.filter((k) => k !== draft.key).map((k) => (
                                <option key={k} value={k}>{k}</option>
                              ))}
                              {own && !soloPoseKeys.includes(own) ? (
                                <option value={own}>{own} ({t('unknown')})</option>
                              ) : null}
                            </select>
                          </label>
                        )
                      })}
                    </Field>
                    {(draft.participants || 1) > 1 ? (
                      <Field
                        label={t('Lead role')}
                        tip={t('The clip role that leads the running scene: its state sets the pace of the whole pose. Left empty, role A leads.')}
                      >
                        <select
                          className="ga-input"
                          value={draft.lead_role || ''}
                          onChange={(e) => upd('lead_role', e.target.value)}
                        >
                          <option value="">— (a)</option>
                          {ROLES.slice(0, draft.participants || 1).map((r) => (
                            <option key={r} value={r}>{r}</option>
                          ))}
                        </select>
                      </Field>
                    ) : null}
                    <Field
                      label={t('Place type')}
                      tip={t('The kind of marker this pose can be played on. Every pose belongs to exactly one place type.')}
                    >
                      <select
                        className="ga-input"
                        value={draft.group || ''}
                        onChange={(e) => upd('group', e.target.value)}
                      >
                        <option value="">{t('— pick a place type —')}</option>
                        {Object.entries(data.groups || {}).map(([key, g]) => (
                          <option key={key} value={key}>
                            {g.label ? `${g.label} (${key})` : key}
                          </option>
                        ))}
                        {/* keep a place type that has since been removed visible */}
                        {draft.group && !(data.groups || {})[draft.group] ? (
                          <option value={draft.group}>
                            {draft.group} ({t('unknown')})
                          </option>
                        ) : null}
                      </select>
                    </Field>

                    {(draft.participants || 1) > 1 ? (
                      <div className="ga-form-row">
                        <Field
                          label={t('Places')}
                          tip={(() => {
                            const span = data.pair_spans?.[draft.animation]
                            if (typeof span !== 'number') {
                              return t('How many slots of the anchor marker the group uses. A slot is 0.60 m — one body width.')
                            }
                            return t('The clip measures {span} m between the two figures; a slot is 0.60 m. That is the space they STAND in, not the floor the pose sweeps — a dance needs two slots however close the dancers are.')
                              .replace('{span}', span.toFixed(2))
                          })()}
                        >
                          <div style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
                            {Array.from({ length: draft.participants || 1 }, (_, i) => i + 1).map((n) => (
                              <label
                                key={n}
                                style={{ display: 'flex', gap: 4, alignItems: 'center' }}
                              >
                                <input
                                  type="radio"
                                  name="pose-places"
                                  checked={draft.places === n}
                                  onChange={() => upd('places', n)}
                                />
                                <span>{n}</span>
                                {suggestedPlaces(data.pair_spans?.[draft.animation]) === n && (
                                  <span style={{ opacity: 0.6, fontSize: '0.8em' }}>
                                    {t('(measured)')}
                                  </span>
                                )}
                              </label>
                            ))}
                            {!(draft.places && draft.places >= 1 && draft.places <= (draft.participants || 1)) && (
                              <span style={{ color: '#d6b06a', fontSize: '0.82em' }}>
                                {t('Please choose — a multi-person pose has no sensible default.')}
                              </span>
                            )}
                          </div>
                        </Field>
                        {/* The yaw offset is dialled UNDER THE PREVIEW, against
                            the virtual marker the pair sits on — one control,
                            where the effect is visible. Only a pose without an
                            animation (and so without a preview) keeps the plain
                            field here, so the value stays editable. */}
                        {draft.animation ? null : (
                          <Field
                            label={t('Yaw offset')}
                            tip={t('Degrees the pair or group clip’s frame turns against the marker facing.')}
                          >
                            <input
                              className="ga-input"
                              type="number"
                              min={-180}
                              max={180}
                              step={1}
                              value={draft.yaw_offset ?? 0}
                              onChange={(e) => upd('yaw_offset', Number(e.target.value))}
                            />
                            <span style={{ alignSelf: 'center' }}>°</span>
                          </Field>
                        )}
                      </div>
                    ) : null}

                  </div>
                ) : null}
                {isPose ? (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                    {/* Below the select, not inside the Field: .ga-field-control
                        is a flex ROW and would put the canvas beside the select.
                        A PAIR or GROUP is previewed on a virtual marker of its
                        place type (a group on a double bed) and carries the yaw
                        dial; a solo pose never turns against
                        a marker, so it gets no `onYawOffset`. */}
                    {draft.animation && clipKinds.has(draft.animation) ? (<div>
                      <ClipPreview
                        kind={draft.animation}
                        bust={animationJobs.find((job) => job.key === draft.key && job.state === 'published')?.task_id}
                        height={320}
                        group={draft.group}
                        rootDrop={(data.groups || {})[draft.group || '']?.root_drop ?? 0}
                        yawOffset={draft.yaw_offset ?? 0}
                        onYawOffset={(draft.participants || 1) > 1
                          ? (deg) => upd('yaw_offset', deg)
                          : undefined}
                      />
                      {(() => {
                        const built = Math.max(0, ...clipList.clips.filter((c) => c.kind === draft.animation)
                          .map((c) => c.built_s || 0))
                        return built ? <div className="ga-hint" data-testid="pose-built">
                          {t('Built {time}').replace('{time}', new Date(built * 1000).toLocaleString())}</div> : null
                      })()}
                    </div>) : <div className="ga-placeholder">{draft.animation ? t('No clip file for this kind — nothing to preview.')
                      : t('No animation kind picked — nothing to preview.')}</div>}
                  </div>
                ) : null}
                {draft.movement && draft.deletable === false ? <div className="ga-form-hint">
                  {t('Movement poses are fixed: change their clip, but they cannot be deleted or renamed.')}
                </div> : null}
                {draft.is_default ? (
                  <div className="ga-form-hint">
                    {t('Default entry: every free text the catalog cannot absorb falls back to this key. It cannot be deleted.')}
                  </div>
                ) : null}
              </div>
            </>
          )}
        </section>
      </div>
      {confirmDialog}
      <ConfirmDialog open={confirmClear} title={t('Clear rendered expression images')} danger
        confirmLabel={t('Clear {n} images').replace('{n}', String(exprImages ?? 0))}
        message={t('Deletes {n} rendered expression images of every character. They are rendered again on demand (image jobs then).')
          .replace('{n}', String(exprImages ?? 0))}
        onConfirm={() => { void clearExpressionImages() }} onClose={() => setConfirmClear(false)} />
      <ConfirmDialog open={runAllOpen} title={t('Animate poses without a clip')}
        confirmLabel={t('Start {jobs} jobs').replace('{jobs}', String(toAnimate.length * animMeta.variants))}
        message={t('{n} poses × {v} variants = {jobs} hub jobs, plus one LLM call per pose. Each job ends with variants to choose from: {keys}')
          .replace('{n}', String(toAnimate.length)).replace('{v}', String(animMeta.variants))
          .replace('{jobs}', String(toAnimate.length * animMeta.variants)).replace('{keys}', toAnimate.join(', '))}
        onConfirm={() => { void runAll() }} onClose={() => setRunAllOpen(false)} />
      {entryGuardDialog}
      <ConfirmDialog open={pendingSet !== null} title={t('Discard unsaved changes?')}
        message={t('Switching expression sets discards the open entry draft.')}
        confirmLabel={t('Discard')}
        onConfirm={() => { if (pendingSet !== null) setExpressionSet(pendingSet); setPendingSet(null) }}
        onClose={() => setPendingSet(null)} />
      <ConfirmDialog open={deleteOpen} title={draft?.resettable ? t('Reset override') : t('Delete')}
        confirmLabel={draft?.resettable ? t('Reset override') : t('Delete')} danger
        message={[draft?.key || '', transitionCount
          ? t('Also removes {n} transition rule(s).').replace('{n}', String(transitionCount)) : '']
          .filter(Boolean).join(' · ')}
        onConfirm={() => { void remove() }} onClose={() => setDeleteOpen(false)} />
      <PromptDialog
        open={renameOpen}
        title={isPose ? t('Rename pose key') : t('Rename expression key')}
        label={t('New key')}
        message={t('Every stored reference in this world follows the new key. Other worlds keep the old key and fall back to the default pose there.')}
        initialValue={draft?.key || ''}
        confirmLabel={t('Rename')}
        onSubmit={(v) => { void renameKey(v) }}
        onClose={() => setRenameOpen(false)}
      />
      {animationDialog ? (
        <PoseAnimationDialog open {...animationDialog} onClose={closeAnimationDialog}
          onStarted={animationStarted} />
      ) : null}
      {choiceJob ? (
        <PoseAnimationChoice taskId={choiceJob.task_id} poseKey={choiceJob.key}
          generator={choiceJob.generator} candidates={choiceJob.candidates || []}
          onClose={() => setChoiceJob(null)}
          onDecided={(kind) => {
            const decided = choiceJob
            setChoiceJob(null)
            setJobsRefresh((value) => value + 1)
            void reloadLibrary()
            if (kind && axis === 'pose') {
              const chosen = (entry: Entry) => (entry.key === decided.key ? { ...entry, animation: kind } : entry)
              setDraft((current) => (current ? chosen(current) : current))
              patchDraftBase(chosen)
            }
          }} />
      ) : null}
    </div>
  )
}
