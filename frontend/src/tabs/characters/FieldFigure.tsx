/**
 * FieldFigure — the Figure tab (template tab `figure_tab`, section `figure`,
 * humanoid only; plan docs/superpowers/plans/2026-11-12-unified-worn-pieces.md
 * Task 10, spec "The UI" + "Rules for the buttons", ruling 8; laid out to the
 * user's tab checklist in Task UI5, the way the Hairstyles tab is).
 *
 * One flow, one Build:
 * - the flow head: the status light with its words (`statusLight` / `headerLine`: "Up to date", "2 changes",
 *   "1 change · a step failed", "Building · 2 changes"), the ONE primary button Build (POST …/figure/build) with
 *   its cost on it — "Everything is current", disabled, when nothing is due —, its disabled reason written under
 *   it (a running Build is no disable, a click queues the next one); "Build automatically" (POST
 *   …/figure/auto-build, saved at once, runs nothing, what it means beside it) and "Pause automatic generation"
 *   (Ruling A42, GenerationPausePanel: while paused the light with its reason, what runs and finishes, "Resume —
 *   N hub jobs start" (POST …/figure/generation-pause {paused}) and the waiting jobs, each with Cancel behind an
 *   in-app confirmation (POST …/figure/waiting/cancel {id})); the pending changes with their cost, a failure;
 *   the plain body's change whose front was made from another reference (Ruling A86, `FrontChangeRow`) as its own
 *   row under them: its light, the reason in plain words, the front's Regenerate with its cost on the button — the
 *   front's image jobs plus what the new front makes due at the next Build (`frontRegenerate`, the Base body tab's
 *   count; POST …/base-body/images {view: "front", force: true}, the front tile's own action, 409 while a Build
 *   runs), "Open Base body tab", and that Build covers it in one go with the plan step's count (`frontBuildCovers`);
 * - left: the figure DELIVERED now (`served_url`, Ruling A119: the newest body with the ready pieces on it — never an old mesh), "Built <time>"
 *   in its corner; the mouse turns the figure; no extension-bone note (Ruling A73 — the 3D tab keeps it); over it
 *   what that figure is against the outfit worn now (Ruling A75, `served_state`): its light and reason, one line
 *   per piece it lacks — a figure without a piece is never shown as if it were the outfit;
 * - right: sub-tabs instead of scrolling —
 *   - "Outfit (text)" (Ruling A13b, a temporary NPC instead of "Worn now"): its outfit text, Dressed / Undressed, the
 *     body shape built from the text with its cost, and ↗ Wardrobe where both are edited (FreeTextOutfit);
 *   - "Worn now": every worn piece (the hair is the plain body's — the Base body tab's Hair sub-tab, user
 *     2026-12-08) (name · mode, ↗ Wardrobe — the mode lives on the item, ruling P4), each a
 *     step row: its light, the state ("Ready", "Due: own mesh · 3 hub jobs", "Waits for the Build", "Building",
 *     "Failed", "Refused on the body shape" — Ruling A31 wording, the measured reasons and what each button does
 *     on mouse-over; "Ready — Accepted by you" when the fit it uses was refused by its checks and accepted by the
 *     user), the reason in plain words and its single steps with their cost: Retry (the Build, which retries a
 *     cached chain failure, ruling 7a), Re-fit — no hub job (POST …/figure/refit {item_id}: that piece's CPU fit
 *     and the CPU assembly only, hub steps stay due for the Build — Ruling FR-I2; 409 while a Build runs),
 *     Regenerate mesh (POST …/garments/{item}/run {step: "mesh", force, chain}, only when the refusal points at
 *     the piece itself — Ruling A23), Details (an own-mesh piece's chain dialog, GarmentPieceDialog — a WORN
 *     piece's only entry, opened without its "Run all", Ruling 10a; "Details — use a refused image" when every
 *     attempt of an image view was refused, Ruling A79: the dialog's "Refused images" takes one by hand); a closable piece has Closed / Open
 *     (PieceStateToggle, saved at once — Task 11b) with what the switch starts and costs beside it, and an
 *     own-mesh closable piece the single action that builds its OTHER state's mesh ("Build the open mesh — 6
 *     hub jobs", POST …/garments/{item}/run {state}; the Build only ever makes the worn state's);
 *   - "Build plan": what the Build runs, one row per step with its light and cost;
 *   - "Body": the plain body (its views, model, face and rig live in the Base body tab — one line and "Open Base
 *     body tab") and the body shape as step rows, and the stored bodies and textures (FigureStored,
 *     Delete behind an in-app confirmation);
 *   - "Dressed views" (Ruling A70, from the dissolved Pose tab): one line that the Build makes them, then one step
 *     row per dressed view (FieldModelRefs `layout="steps"`): light, state, reason, small thumbnails that enlarge,
 *     where the view comes from — a copy of the body shape's / plain body's view (A224)
 *     (↗ Body / ↗ Base body) — and its own button with its true cost: "Copy this view again from the body shape —
 *     no job" (`viewAction`); the face view's note
 *     with the link to the Base body tab. Kept mounted while hidden: it polls the views and counts them;
 *   - "Outfit model" (Ruling A70): the current outfit's model as a step row with the proof's numbers and its own
 *     steps (FigureOutfitModel).
 *
 * Nothing here starts a chain except Build and Retry (both POST …/figure/build — a manual Build) and the single
 * steps of a piece. Every humanoid is on the figure pipeline (Ruling A13); one without a plain body yet keeps the
 * model it has and the button reads "Build base body (N hub jobs)" with NO_BASE_BODY_NOTE_AUTO /
 * NO_BASE_BODY_NOTE_MANUAL under it. Polls GET
 * …/figure while a Build runs (useFigure); the tab re-reads on the push topic `generation`.
 */
import { SubTabs } from '@anima/player-ui'
import { AccessoryPieceControls } from './WardrobeAccessory'
import { ModeSwitchButton } from './WardrobeGarment'
import { cpuProgressText } from '../../lib/cpuProgress'
import { useCallback, useState } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { Model3DViewer } from './Model3DViewer'
import { GarmentPieceDialog, PieceStateToggle } from './WardrobeGarment'
import { TemplateParamsDialog } from './TemplateParamsDialog'
import { FigureStored } from './FigureStored'
import { RefImage } from './RefImage'
import { ShapeViewRegenerate } from './ShapeViewRegenerate'
import { SHAPE_VIEW_LABELS } from './shapeViewModel'
import { FieldModelRefs } from './FieldModelRefs'
import { FigureOutfitModel } from './FigureOutfitModel'
import { fullBodyBuildNote } from './fullBodyReferenceModel'
import { VIEWS_BY_BUILD } from './dressedViewsModel'
import { GenerationPausePanel, GenerationPauseSwitch } from './GenerationPausePanel'
import { AttemptLines, BuildProblemView, FailureDetails } from './BuildProblem'
import { StepLight, StepRowView } from './StepRows'
import type { StepRowData } from './StepRows'
import { jobsLabel } from './hairstylesModel'
import { LIGHT_COLOR, PANEL } from './stepStyle'
import { useFigure } from './useFigure'
import { imageRefusal } from './refusedAttemptsModel'
import {
  BUILD_DEFERRED_NOTE, BUILD_RUNNING_NOTE, FREE_TEXT_KEY, BUILD_STATUS, ESTIMATE_NOTE, FAILED_ATTEMPTS,
  MESH_MODE_LABELS, attemptLines, failureLines, isLeftDue,
  FRONT_WAITS_FOR_BUILD, NO_BASE_BODY_NOTE_AUTO, NO_BASE_BODY_NOTE_MANUAL, REFIT_LABEL, STEP_NAMES, autoBuildNote,
  baseBodyLine, bodyRows, buildButton,
  changeLine, frontBuildCovers, frontRegenerate, headerLine, imageJobsTr, noBaseBody, planRows, regenerateMeshLabel,
  retryLabel, servedLines, shortCost, stateMeshAction, stateToggleNote, statusLight, templateBuilt, templateCost,
  templateSummary, templateTextureWarning, templateStretchWarning, templateCutLine, wornState, isOwnMeshMode, isThinPieceRefusal,
} from './figureModel'
import { PictureModal } from './PictureModal'
import type { FigurePayload, FigureWornRow, GenerationPause, PieceState, WaitingJob } from './figureModel'
import type { Light } from './hairstylesModel'

const ERROR_STYLE: CSSProperties = { color: LIGHT_COLOR.red, overflowWrap: 'anywhere' }

/** The answers of POST …/figure/refit (Ruling FR-I2) besides the Build's own. */
const REFIT_STATUS: Record<string, string> = { started: 'Re-fit started (CPU only)' }
const BUTTONS: CSSProperties = { display: 'flex', gap: 4, flexWrap: 'wrap', alignItems: 'center' }

const noop = () => undefined

export type FigureSub = 'worn' | 'outfit' | 'plan' | 'body' | 'views' | 'model'
type Sub = FigureSub

/** The dressed views are the T-pose kind's (a literal kept stable for FieldModelRefs' poll). */
const TPOSE: ('tpose')[] = ['tpose']

export function FieldFigure({ character, onOpenWardrobe, onOpenBaseBody,
  initialSub = 'worn' }: {
  character: string
  /** The sub-tab it opens on (a link into the Dressed views or the Outfit model; the check renders each). */
  initialSub?: Sub
  /** Opens the Wardrobe tab, where the modes are edited. */
  onOpenWardrobe?: () => void
  /** Opens the Base body tab (the plain body's views, model, face and rig, and their settings). */
  onOpenBaseBody?: () => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const { data, error, startPoll } = useFigure(character)
  const [posting, setPosting] = useState(false)
  const [openPiece, setOpenPiece] = useState<{ id: string; name: string } | null>(null)
  const [sub, setSub] = useState<Sub>(initialSub)
  const [autoSaved, setAutoSaved] = useState(false)
  // The dressed views' lights, comma-joined (FieldModelRefs `onLights`): the sub-tab names how many there are.
  const [viewLights, setViewLights] = useState('')
  const onViewLights = useCallback((l: string) => setViewLights(l), [])
  const openBody = useCallback(() => setSub('body'), [])
  const enc = encodeURIComponent(character)

  const post = useCallback(async (path: string, body: unknown, ok?: (d: Record<string, unknown>) => void) => {
    if (posting) return
    setPosting(true)
    try {
      const d = await apiPost<Record<string, unknown>>(`/characters/${enc}/${path}`, body)
      ok?.(d)
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setPosting(false)
      startPoll(300)
    }
  }, [enc, posting, startPoll, t, toast])

  const build = useCallback(() => post('figure/build', {}, (d) => {
    const status = String(d.status || '')
    toast(t(BUILD_STATUS[status] || status), 'success')
  }), [post, t, toast])

  const reload = useCallback(() => startPoll(0), [startPoll])

  /** A166: forget a failed step of the last Build — the status stops saying it failed; the next Build tries again. */
  const dismiss = useCallback((step: string) => post('figure/dismiss-failure', { step }, () => {
    toast(t('Dismissed — the next Build tries this step again'), 'success')
  }), [post, t, toast])

  /** Ruling A86: the front's Regenerate on the plain body's change — the front tile's own action (Base body tab). */
  const regenerateFront = useCallback(() => post('base-body/images', { view: 'front', force: true }, () => {
    toast(t('Started — the front renders; the Base body tab shows it'), 'success')
  }), [post, t, toast])

  /** Ruling A42: pause (no jobs) / resume (the held jobs start — the button names how many) / cancel one. */
  const setPaused = useCallback((paused: boolean) => post('figure/generation-pause', { paused }, () => {
    toast(paused ? t('Automatic generation paused') : t('Resumed — the held jobs start'), 'success')
  }), [post, t, toast])
  const cancelWaiting = useCallback((job: WaitingJob) => post('figure/waiting/cancel', { id: job.id }, () => {
    toast(t('Cancelled — it will not run'), 'success')
  }), [post, t, toast])

  /** Ruling A23 b: a piece whose fit on the body shape was refused — fit it again (CPU), or make its mesh anew.
   *  Re-fit (Ruling FR-I2) runs that piece's CPU fit and the CPU assembly only; while a Build runs it answers 409. */
  const refit = useCallback((row: FigureWornRow) => post('figure/refit', { item_id: row.item_id }, (d) => {
    const status = String(d.status || '')
    toast(t(REFIT_STATUS[status] || BUILD_STATUS[status] || status), 'success')
  }), [post, t, toast])
  const regenerateMesh = useCallback((row: FigureWornRow) => post(
    `garments/${encodeURIComponent(row.item_id)}/run`, { step: 'mesh', force: true, chain: true }, (d) => {
      toast(d.started ? t('Started') : t('Queued'), 'success')
    }), [post, t, toast])

  /** The other state's own mesh of a worn closable piece: its chain alone (queued behind the character's
   *  garment runs), never the Build. */
  const buildStateMesh = useCallback((row: FigureWornRow, state: PieceState) => post(
    `garments/${encodeURIComponent(row.item_id)}/run`, { state }, (d) => {
      toast(d.started ? t('Started') : t('Queued'), 'success')
    }), [post, t, toast])

  const setAutoBuild = useCallback((enabled: boolean) => post('figure/auto-build', { enabled }, () => {
    setAutoSaved(true)
  }), [post])

  if (!data) {
    return error ? <div className="ga-hint" style={ERROR_STYLE}>{error}</div>
      : <div className="ga-hint">{t('Loading…')}</div>
  }
  // Every humanoid is on the pipeline (Rulings A13, A13b — temporary NPCs too).
  if (!data.humanoid) return <div className="ga-hint">{t('The figure is for humanoid characters only.')}</div>
  if (!data.pipeline) return <div className="ga-hint">{t('No figure — the figure is for humanoid characters')}</div>

  // The hair is the plain body's (user 2026-12-08): it shows in the Base body tab's Hair sub-tab, not here.
  const wornCount = data.worn.length
  // Ruling A13b: a temporary NPC wears one outfit text — its first sub-tab shows that text instead of pieces.
  const freeText = data.free_text ?? null
  const shown: Sub = freeText && sub === 'worn' ? 'outfit' : !freeText && sub === 'outfit' ? 'worn' : sub
  const tabs = [
    freeText
      ? { id: 'outfit' as const, label: t('Outfit (text)'),
        title: t('The outfit text: built into the body shape while it is worn') }
      : { id: 'worn' as const, label: `${t('Worn now')} (${wornCount})` },
    { id: 'plan' as const, label: `${t('Build plan')} (${data.cost.steps.length})`,
      title: t('What the Build runs') },
    { id: 'body' as const, label: t('Body') },
    { id: 'views' as const, label: viewLights ? `${t('Dressed views')} (${viewLights.split(',').length})`
      : t('Dressed views'),
    // Ruling A90: the line that the Build renders them is the sub-tab's mouse-over.
    title: `${t('The outfit’s views of the figure: the input of its texture and model')}\n${t(VIEWS_BY_BUILD)}` },
    { id: 'model' as const, label: t('Outfit model'), title: t('The current outfit’s model and its steps') },
  ]

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8, minWidth: 0, fontSize: 13 }}>
      {/* Ruling A90: ONE line above the viewer; everything else is a notice line in the right-hand panel. */}
      <FigureHeader data={data} posting={posting} autoSaved={autoSaved} onBuild={build}
        onAutoBuild={(enabled) => { void setAutoBuild(enabled) }}
        onPause={() => { void setPaused(true) }} />
      <div className="ga-split ga-split-views ga-split-figure">
        <div className="ga-split-col">
          {/* The figure gets the wider column and no tilt toolbar (user 2026-11-13): the canvas fills the column. */}
          {data.served_url ? (
            <Model3DViewer key={data.served_url} url={data.served_url} format="glb" height={600} subject="figure"
              builtAt={data.served_built_at} footPose={data.served_foot_pose ?? null}
              clipGroup={data.served_foot_pose ? 'ground' : undefined} />
          ) : (
            <div className="ga-hint" style={{ height: 200, display: 'flex', alignItems: 'center',
              justifyContent: 'center', border: '1px solid var(--border, #30363d)', borderRadius: 6 }}>
              {t('No figure yet — Build makes it')}
            </div>
          )}
        </div>
        <div className="ga-split-col" style={PANEL}>
          <FigureNotices data={data} posting={posting} onBuild={build} onDismiss={(step) => { void dismiss(step) }}
            onRegenerateFront={() => { void regenerateFront() }}
            onOpenBaseBody={onOpenBaseBody}>
            {data.generation_pause ? (
              <GenerationPausePanel gp={data.generation_pause} busy={posting} onResume={() => { void setPaused(false) }}
                onCancel={(job) => { void cancelWaiting(job) }} />
            ) : null}
            <ServedStateNote state={data.served_state} />
          </FigureNotices>
          <SubTabs inline tabs={tabs} value={shown} onChange={setSub} />
          {shown === 'outfit' ? (
            <FreeTextOutfit data={data} onOpenWardrobe={onOpenWardrobe} />
          ) : shown === 'worn' ? (
            <WornRows data={data} character={character} busy={posting} onRetry={build} onOpenWardrobe={onOpenWardrobe}
              onOpenPiece={(id, name) => setOpenPiece({ id, name })} onStateMesh={buildStateMesh} onChanged={reload}
              onRefit={refit} onRegenerateMesh={regenerateMesh} />
          ) : shown === 'plan' ? (
            <PlanRows data={data} />
          ) : shown === 'body' ? (
            <BodySection data={data} character={character} onChanged={reload} onOpenBaseBody={onOpenBaseBody} />
          ) : shown === 'model' ? (
            <FigureOutfitModel character={character}
              refresh={`${data.build.running ? 'running' : 'idle'}:${data.served_built_at || ''}`} />
          ) : null}
          {/* Kept mounted while hidden: it polls the views and counts them for the sub-tab's label. */}
          <div style={shown === 'views' ? { display: 'flex', flexDirection: 'column', gap: 6 } : { display: 'none' }}>
            <FieldModelRefs character={character} kinds={TPOSE} layout="steps" onOpenBaseBody={onOpenBaseBody}
              onOpenBody={openBody} onLights={onViewLights}
              refreshKey={`${data.build.running ? 'running' : 'idle'}:${data.served_built_at || ''}`} />
          </div>
        </div>
      </div>
      {openPiece ? (
        <GarmentPieceDialog character={character} itemId={openPiece.id} name={openPiece.name} noRunAll
          onStatus={noop} onClose={() => { setOpenPiece(null); reload() }} />
      ) : null}
    </div>
  )
}

/** Ruling A13b: a temporary NPC's wardrobe is one outfit text — built into the body shape while it is worn, the plain
 *  body while it is not. Shown here; the text and Dressed / Undressed are edited in the Wardrobe tab (the link). */
function FreeTextOutfit({ data, onOpenWardrobe }: { data: FigurePayload; onOpenWardrobe?: () => void }) {
  const { t } = useI18n()
  const ft = data.free_text
  if (!ft) return null
  const jobs = data.changes.find((c) => c.key === FREE_TEXT_KEY)?.jobs ?? null
  const built = data.body?.shape.state === 'ready'
  const worn: StepRowData = ft.worn
    ? { name: t('Dressed'), light: ft.description ? 'green' : 'yellow', state: t('Worn'),
      reason: ft.description || t('No outfit text yet — write it in the Wardrobe.'), detail: ft.description }
    : { name: t('Undressed'), light: 'green', state: t('Not worn'),
      reason: t('The figure is the plain body — no job.'), detail: ft.description }
  const shape: StepRowData | null = !ft.worn || !ft.description ? null : built
    ? { name: t('Outfit body shape'), light: 'green', state: t('Current'),
      reason: t('The outfit text is built into the body shape.') }
    : { name: t('Outfit body shape'), light: data.build.running ? 'blue' : 'yellow',
      state: data.build.running ? t('Building') : t('Due'),
      reason: t('Build makes the body shape from the outfit text ({cost}).').replace('{cost}', jobsLabel(jobs, t)) }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <StepRowView row={worn}>
        {onOpenWardrobe ? (
          <div style={BUTTONS}>
            <button type="button" className="ga-btn ga-btn-sm" onClick={onOpenWardrobe}
              title={t('The outfit text and Dressed / Undressed are set in the Wardrobe tab')}>↗ {t('Wardrobe')}</button>
          </div>
        ) : null}
      </StepRowView>
      {shape ? <StepRowView row={shape} /> : null}
      <div className="ga-hint">{ft.worn ? t('Undressed, the figure is the plain body at once — no job.')
        : t('Dressed again, the figure wears the model built from the outfit text.')}</div>
    </div>
  )
}

/** Ruling A75: what the shown figure is against the outfit worn now — its light and reason, one line per piece it
 *  lacks (the measured refusal on mouse-over). A figure without a piece is never shown as if it were the outfit.
 *  Ruling A90: notice lines in the right-hand panel, each in one line with the whole on mouse-over; a figure that
 *  shows the outfit worn now (green) is no notice. */
function ServedStateNote({ state }: { state: FigurePayload['served_state'] }) {
  const { t } = useI18n()
  if (!state || state.light === 'green' || !servedLines(state, t).length) return null
  return (
    <>
      {servedLines(state, t).map((line, i) => (
        <div key={i} className={`ga-notice${line.head ? '' : ' is-sub'}`} title={[line.text, line.title].filter(Boolean).join('\n')}>
          {line.light ? <StepLight light={line.light} /> : null}
          <span className={`ga-one-line ga-notice-text${line.head ? '' : ' ga-hint'}`}
            style={line.head ? { color: LIGHT_COLOR[state.light], fontWeight: 600 } : undefined}>{line.text}</span>
        </div>
      ))}
    </>
  )
}

/** Before the first poll with the field (an older server): not paused, nothing waits. */
const NOT_PAUSED: GenerationPause = { paused: false, since: null, waiting: [], running: [], resume_jobs: 0,
  resume_unknown: 0 }

/** The Figure tab's one line above the viewer (Ruling A90): the light, "N changes" (the due list on its mouse-over
 *  and behind its ▸ toggle), Build with its cost, "Build automatically" and "Pause automatic generation" — what each
 *  does on mouse-over. Everything else is a notice line in the right-hand panel (`FigureNotices`). */
function FigureHeader({ data, posting, autoSaved, onBuild, onAutoBuild, onPause }: {
  data: FigurePayload
  posting: boolean
  /** "Build automatically" was saved in this visit: its note says so. */
  autoSaved: boolean
  onBuild: () => void
  onAutoBuild: (enabled: boolean) => void
  /** Ruling A42: "Pause automatic generation" (no jobs). */
  onPause: () => void
}) {
  const { t } = useI18n()
  const [open, setOpen] = useState(false)
  const button = buildButton(data, t)
  const light = statusLight(data.status)
  // Ruling A86: the plain body's front made from another reference is its own notice with its action, not a part of
  // the due list.
  const frontChange = data.changes.find((c) => c.key === 'body' && c.front)
  const listed = data.changes.filter((c) => c !== frontChange)
  const due = listed.map((c) => changeLine(c, t))
  const served = data.served_state && data.served_state.light === 'green' ? t(data.served_state.state) : ''
  const head = headerLine(data.status, data.changes.length, t, data.problem?.step_label)
  const autoNote = autoSaved ? autoBuildNote(data.auto_build, t)
    : data.auto_build ? t('Changes start the Build by themselves') : t('Changes wait for Build')
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      <div className="ga-figure-head">
        <StepLight light={light} title={served || undefined} />
        {due.length ? (
          <button type="button" className="ga-due-toggle" style={{ color: LIGHT_COLOR[light] }} aria-expanded={open}
            title={`${t('Due')}:\n${due.join('\n')}`} onClick={() => setOpen((v) => !v)}>
            {head} {open ? '▾' : '▸'}
          </button>
        ) : <strong style={{ color: LIGHT_COLOR[light] }} title={served || undefined}>{head}</strong>}
        <button type="button" className="ga-btn ga-btn-sm ga-btn-primary" disabled={posting || !!button.disabled}
          title={[t('Runs every step that is missing or out of date, in order, and skips what is current'),
            data.cost.hub_jobs ? t(ESTIMATE_NOTE) : ''].filter(Boolean).join(' — ')} onClick={onBuild}>
          {button.label}
        </button>
        <label style={{ display: 'flex', gap: 6, alignItems: 'center', cursor: 'pointer' }}
          title={`${autoNote}\n${t('Outfit changes, a new body or a piece that became ready start the Build by themselves (an outfit change nobody made by hand after 10 minutes); such a Build also makes a missing base body, but never refreshes an outdated one — only a Build you start does. Off: they only collect as changes until you click Build. Never stops a running Build.')}`}>
          <input type="checkbox" checked={data.auto_build} disabled={posting}
            onChange={(e) => onAutoBuild(e.target.checked)} />
          <span>{t('Build automatically')}</span>
          {autoSaved ? <span className="ga-hint" style={{ color: LIGHT_COLOR.yellow }}>{t('Saved')}</span> : null}
        </label>
        <GenerationPauseSwitch gp={data.generation_pause ?? NOT_PAUSED} busy={posting} onPause={onPause} />
      </div>
      {open && due.length ? (
        <div className="ga-hint" style={{ color: LIGHT_COLOR.yellow, display: 'flex', flexDirection: 'column' }}>
          {due.map((line, i) => <span key={i} className="ga-one-line" title={line}>{t('Due')}: {line}</span>)}
        </div>
      ) : null}
    </div>
  )
}

/** Ruling A131: the notice while a new body is built or the newest body has no fits yet. */
const NEW_BODY_NOTE = 'New body being built — the pieces are fitted again after it (CPU, 0 hub jobs)'

/** Ruling A90: the Figure tab's notices at the top of its right-hand panel, one line each — light, the reason in a few
 *  words (the whole on mouse-over), the button with its cost — never a box above the viewer: why Build waits, the
 *  running Build's step, a deferred or paused automatic Build, a failed step with its fix (Ruling A61), the other
 *  failed steps, the plain body's outdated front with its Regenerate (Ruling A86), the full-body reference
 *  information (Ruling A87), and the caller's (the generation pause, the served figure's lacks). Nothing to say → no
 *  list. */
function FigureNotices({ data, posting, onBuild, onDismiss, onRegenerateFront, onOpenBaseBody, children }: {
  data: FigurePayload
  posting: boolean
  onBuild: () => void
  /** A166: forget a failed step of the last Build (POST …/figure/dismiss-failure). */
  onDismiss: (step: string) => void
  /** Ruling A86: the front's Regenerate (POST …/base-body/images {view: "front", force: true}). */
  onRegenerateFront: () => void
  onOpenBaseBody?: () => void
  children?: ReactNode
}) {
  const { t } = useI18n()
  const button = buildButton(data, t)
  const running = data.build.running
  const step = data.build.step
  // A worn piece's failure is written in its own row; the notices name only the others (an assembly, a texture).
  const wornIds = new Set(data.worn.map((r) => r.item_id))
  const failed = Object.entries(data.build.failed || {}).filter(([, f]) => !f.item_id || !wornIds.has(f.item_id))
  // The step the problem line says in full is not repeated.
  const others = failed.filter(([name]) => name !== data.problem?.step)
  const frontChange = data.changes.find((c) => c.key === 'body' && c.front)
  const fullBody = data.full_body_reference ? fullBodyBuildNote(data.full_body_reference.base, undefined, t) : ''
  const runningText = running
    ? (step ? `${t('Running')}: ${step.index && step.count ? `${step.index}/${step.count} ` : ''}${step.label}`
      + (step.live ? ` — ${cpuProgressText(step.live, t)}` : '') : t('Running')) : ''
  const lines: ReactNode[] = []
  const line = (key: string, light: Light | null, text: string, title?: string, actions?: ReactNode) => lines.push(
    <div key={key} className="ga-notice" title={title || text}>
      {light ? <StepLight light={light} /> : null}
      <span className="ga-one-line ga-notice-text ga-hint"
        style={light === 'red' || light === 'yellow' || light === 'blue' ? { color: LIGHT_COLOR[light] } : undefined}>{text}</span>
      {actions}
    </div>,
  )
  const dismissButton = (step: string) => (
    <button type="button" className="ga-btn ga-btn-sm" disabled={posting} onClick={() => onDismiss(step)}
      title={t('Forgets this failure — the status stops saying a step failed; the next Build tries it again')}>
      {t('Dismiss')}
    </button>
  )
  if (!running && data.problem) {
    const problemStep = data.problem.step
    lines.push(<BuildProblemView key="problem" problem={data.problem} busy={posting} onRun={onBuild} compact
      extra={data.problem.dismissable ? dismissButton(problemStep) : undefined} />)
  }
  if (!running) {
    others.forEach(([name, f]) => {
      // The step's failure as data says it in plain words (a run left due is a note, not red); the raw message, each
      // attempt on a line of its own, and Blender's output stay behind "Details" / "Blender output".
      const plain = f.failure?.lines.length ? failureLines(f.failure, t).join(' ') : ''
      const attempts = plain ? [] : attemptLines(f.error)
      line(`failed-${name}`, isLeftDue(f.failure) ? 'grey' : 'red',
        `${t(STEP_NAMES[name] || name)}: ${plain || (attempts.length > 1 ? t(FAILED_ATTEMPTS) : f.error)}`,
        [plain, f.error].filter(Boolean).join('\n'), f.dismissable ? dismissButton(name) : undefined)
      if (!plain && attempts.length > 1) lines.push(<AttemptLines key={`failed-${name}-attempts`} detail={f.error} />)
      lines.push(<FailureDetails key={`failed-${name}-details`} failure={f.failure} detail={f.error} />)
    })
  }
  if (frontChange) {
    const jobs = data.body?.plain.jobs
    const action = frontRegenerate(frontChange.front, jobs, t)
    const covers = frontBuildCovers(frontChange.jobs, t)
    line('front', 'yellow', `${t(frontChange.name)} · ${t('Outdated')}: ${t(frontChange.delivered)}`,
      [`${t(frontChange.name)} · ${t('Outdated')}: ${t(frontChange.delivered)}`, action.note, covers].filter(Boolean).join('\n'), (
        <>
          <button type="button" className="ga-btn ga-btn-sm" disabled={posting || running} onClick={onRegenerateFront}
            aria-label={action.label}
            title={[action.label, action.note, running ? t(FRONT_WAITS_FOR_BUILD) : '',
              t('Renders the plain body’s front again — the same as the front view’s Regenerate in the Base body tab')]
              .filter(Boolean).join('\n')}>
            ↻ {t('Front view')}{jobs ? ` · ${shortCost(jobs.front, jobs.model_followup ? jobs.after_front : undefined, t)}` : ''}
          </button>
          {onOpenBaseBody ? (
            <button type="button" className="ga-btn ga-btn-sm" title={t('Open Base body tab')}
              onClick={onOpenBaseBody}>↗ {t('Base body')}</button>
          ) : null}
        </>
      ))
  }
  if (runningText) line('running', 'blue', runningText, `${runningText} — ${t(BUILD_RUNNING_NOTE)}`)
  // Ruling A131: instead of a bare list of left-off pieces — the pieces wait for the new body.
  if (data.new_body) line('newbody', 'blue', t(NEW_BODY_NOTE))
  if (button.disabled && button.disabled !== button.label) line('disabled', 'grey', button.disabled)
  if (noBaseBody(data) && !running) {
    line('nobase', 'grey', t(data.auto_build ? NO_BASE_BODY_NOTE_AUTO : NO_BASE_BODY_NOTE_MANUAL))
  }
  if (!running && data.build.deferred) line('deferred', 'grey', t(BUILD_DEFERRED_NOTE))
  if (!running && data.build.paused) {
    line('paused', 'grey', t('Paused before {step} — Resume builds the rest').replace('{step}', data.build.paused.label))
  }
  // Ruling A87: no full-body reference is information, never a due step; the outfit's is generated automatically
  // before its dressed front (Ruling A104) — a failed attempt says so (the front was made from the base front).
  if (fullBody) {
    line('fullbody', 'grey', fullBody,
      `${fullBody}\n${t('Optional — never generated by the Build (Base body → Views).')}`)
  }
  // The caller's lines (the pause, the served figure's lacks) render nothing when they have nothing to say.
  const extra = !!data.generation_pause?.paused || (!!data.served_state && data.served_state.light !== 'green'
    && servedLines(data.served_state, (k) => k).length > 0)
  if (!lines.length && !extra) return null
  return (
    <div className="ga-notices" aria-label={t('Notices')}>
      {lines}
      {children}
    </div>
  )
}

/** Plan 2026-11-20-template-cut-uv-texture: the row's "Texture: cut (IoU 0.94, ΔE 3.1)" line — with the atlas in use
 *  a small thumbnail of it in front (click enlarges); a wanted cut the figure cannot use says why the projection
 *  shows. */
function CutTextureLine({ character, itemId, template }: {
  character: string
  itemId: string
  template: FigureWornRow['template']
}) {
  const { t } = useI18n()
  const [big, setBig] = useState(false)
  const cut = template?.metrics?.cut
  const line = templateCutLine(template, t)
  const inUse = template?.metrics?.texture === 'cut' && cut?.state === 'ready' && !!cut.csig
  const src = inUse ? `/characters/${encodeURIComponent(character)}/figure/template/${encodeURIComponent(itemId)}`
    + `/cut/atlas.png?v=${cut!.csig}` : ''
  const label = t('Texture from cut')
  return (
    <div className="ga-hint" data-cut-line={cut?.state || ''} data-cut-build={template?.cut_build?.state || ''}
      style={{ display: 'flex', alignItems: 'center', gap: 6,
      ...((cut && (['stale', 'drape_behind', 'drape_other', 'failed'].includes(cut.state)
          || (cut.state === 'rejected' && template?.cut_build?.state !== 'due')))
        || template?.cut_build?.state === 'failed' ? { color: 'var(--ga-warn, #c77d0a)' } : {}) }}>
      {src ? (
        <button type="button" onClick={() => setBig(true)} title={`${label}\n${t('click to enlarge')}`}
          style={{ width: 32, height: 32, padding: 0, cursor: 'zoom-in', background: '#fff', flex: '0 0 auto',
            border: '1px solid var(--border, #30363d)', borderRadius: 3, overflow: 'hidden' }}>
          <img src={src} alt={label} style={{ width: '100%', height: '100%', objectFit: 'contain' }} />
        </button>
      ) : null}
      <span>{line}</span>
      {big && src ? (
        <PictureModal label={label} onClose={() => setBig(false)}><img src={src} alt={label} /></PictureModal>
      ) : null}
    </div>
  )
}

function WornRows({ data, character, busy, onRetry, onOpenWardrobe, onOpenPiece, onStateMesh,
  onChanged, onRefit, onRegenerateMesh }: {
  data: FigurePayload
  character: string
  busy: boolean
  onRetry: () => void
  onOpenWardrobe?: () => void
  onOpenPiece: (itemId: string, name: string) => void
  /** Build the other open / closed state's own mesh of a piece. */
  onStateMesh: (row: FigureWornRow, state: PieceState) => void
  /** A piece was toggled open / closed: reload. */
  onChanged: () => void
  /** Ruling A23 b: the single steps of a piece whose fit on the body shape was refused. */
  onRefit: (row: FigureWornRow) => void
  onRegenerateMesh: (row: FigureWornRow) => void
}) {
  const { t } = useI18n()
  /** The template piece whose parameter dialog is open (Ruling A138). */
  const [params, setParams] = useState<string | null>(null)
  const wardrobe = onOpenWardrobe ? (
    <button type="button" className="ga-btn ga-btn-sm" onClick={onOpenWardrobe}
      title={t('The mode is set in the Wardrobe')}>↗ {t('Wardrobe')}</button>
  ) : null
  const retry = (
    <button type="button" className="ga-btn ga-btn-sm" disabled={busy} onClick={onRetry}
      title={t('Runs the Build: the failed step again, then what depends on it')}>
      {retryLabel(data.cost.hub_jobs, t)}
    </button>
  )
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <span className="ga-hint">
        {data.outfit ? t('Worn now (outfit “{name}”)').replace('{name}', data.outfit) : t('Worn now')}
      </span>
      {data.worn.map((row) => {
        const cell = wornState(row, t)
        const note = row.note && row.state !== 'left_out'
          && row.state !== 'failed' && row.state !== 'fit_refused' ? t(row.note) : ''
        const other: PieceState | null = row.piece_state ? (row.piece_state === 'open' ? 'closed' : 'open') : null
        // A failed drape says what is wrong in plain words instead of its raw checks (those are behind Details).
        const drapeFailure = row.mode === 'template' && row.template?.state === 'failed' ? row.template.failure : null
        // A refusal over several attempts: one line per attempt under the row, the raw message behind Details.
        const attempts = row.state === 'failed' && !drapeFailure ? attemptLines(row.failure || '') : []
        const sub = drapeFailure?.lines.length ? failureLines(drapeFailure, t).join(' ')
          : attempts.length > 1 ? t(FAILED_ATTEMPTS) : cell.sub
        return (
          <StepRowView key={row.item_id}
            row={{ name: row.name, light: cell.light, state: cell.text, detail: cell.detail,
              reason: [sub, note].filter(Boolean).join(' · ') }}
            aside={<span className="ga-hint">· {t(MESH_MODE_LABELS[row.mode] || row.mode)}</span>}>
            <div style={BUTTONS}>
              {wardrobe}
              {isOwnMeshMode(row.mode) ? (
                <button type="button" className="ga-btn ga-btn-sm" aria-haspopup="dialog"
                  title={row.state === 'fit_refused'
                    ? t('Details shows the refused fit on each body, marked where it fails, and can accept it.')
                    : row.state === 'failed' && imageRefusal(row.failure)
                      ? t('Details shows each refused image with its reasons; “Use this attempt” takes one by hand (no hub job, Undo puts it back).')
                      : t('The piece’s mesh steps, each redone on its own, with their cost')}
                  onClick={() => onOpenPiece(row.item_id, row.name)}>
                  {row.state === 'failed' && imageRefusal(row.failure) ? t('Details — use a refused image')
                    : t('Details')}
                </button>
              ) : null}
              {row.mode === 'template' ? (
                <button type="button" className="ga-btn ga-btn-sm" aria-haspopup="dialog"
                  title={t('The sewing-pattern parameters this piece is draped from; “Suggest from picture” asks the LLM once')}
                  onClick={() => setParams(row.item_id)}>
                  {row.template?.params ? t('Edit parameters…') : t('Set parameters…')}
                </button>
              ) : null}
              {row.mode === 'accessory' ? <AccessoryPieceControls character={character} itemId={row.item_id} /> : null}
              {isThinPieceRefusal(row.failure) ? (
                // Ruling A118 J6: a piece too thin for its own mesh — one click moves it to a mode that fits.
                <>
                  {row.accessory_kind ? (
                    <ModeSwitchButton character={character} itemId={row.item_id} mode="accessory"
                      kind={row.accessory_kind} onChanged={onChanged} />
                  ) : null}
                  <ModeSwitchButton character={character} itemId={row.item_id} mode="in_body" onChanged={onChanged} />
                </>
              ) : null}
              {row.mode === 'template' && row.template?.state === 'failed' ? retry : null}
              {row.state === 'failed' ? retry : null}
              {row.state === 'fit_refused' ? (
                <>
                  <button type="button" className="ga-btn ga-btn-sm" disabled={busy} onClick={() => onRefit(row)}
                    title={t('Fits this piece on the body shape again and assembles the figure — CPU only, no hub job; steps that need hub jobs stay due for the next Build')}>
                    {t(REFIT_LABEL)}
                  </button>
                  {row.piece_broken ? (
                    <button type="button" className="ga-btn ga-btn-sm" disabled={busy}
                      onClick={() => onRegenerateMesh(row)}
                      title={t('Makes the piece’s mesh anew, then fits it')}>
                      {regenerateMeshLabel(row.regenerate_jobs, t)}
                    </button>
                  ) : null}
                </>
              ) : null}
            </div>
            {drapeFailure ? <FailureDetails failure={drapeFailure} /> : null}
            {attempts.length > 1 ? (
              <>
                <AttemptLines detail={row.failure} />
                <FailureDetails detail={row.failure} />
              </>
            ) : null}
            {row.mode === 'template' ? (
              <div className="ga-hint" title={templateCost(row.template?.cost, t)}>
                {templateSummary(row.template?.params || null, t)}
                {row.template && templateBuilt(row.template, t) ? ` · ${templateBuilt(row.template, t)}` : ''}
                {' · '}{templateCost(row.template?.cost, t)}
              </div>
            ) : null}
            {row.mode === 'template' && row.template?.state === 'ready' && row.template.transferred_from ? (
              <TransferLine character={character} itemId={row.item_id} from={row.template.transferred_from}
                failed={row.template.real_drape_failed || ''} jobs={row.template.real_drape_jobs || 0}
                busy={busy} onBuild={onRetry} />
            ) : null}
            {row.mode === 'template' && templateCutLine(row.template, t) ? (
              <CutTextureLine character={character} itemId={row.item_id} template={row.template} />
            ) : null}
            {row.mode === 'template' && templateStretchWarning(row.template, t) ? (
              <div className="ga-hint" role="status" style={{ color: 'var(--ga-warn, #c77d0a)' }}>
                {templateStretchWarning(row.template, t)}
              </div>
            ) : null}
            {row.mode === 'template' && templateTextureWarning(row.template, t) ? (
              <div className="ga-hint" role="status" style={{ color: 'var(--ga-warn, #c77d0a)' }}>
                {templateTextureWarning(row.template, t)}
              </div>
            ) : null}
            {row.piece_state ? (
              <div style={BUTTONS}>
                {/* Its own "then Build runs automatically" stays off: the note beside it names the cost too. */}
                <PieceStateToggle character={character} itemId={row.item_id} state={row.piece_state}
                  autoBuild={false} disabled={busy} onChanged={onChanged} />
                <span className="ga-hint">{stateToggleNote(row, data.auto_build, t)}</span>
              </div>
            ) : null}
            {isOwnMeshMode(row.mode) && other ? (
              row.other_state_jobs === 0 ? (
                <div className="ga-hint">{stateMeshAction(other, 0, t)}</div>
              ) : (
                <div>
                  <button type="button" className="ga-btn ga-btn-sm" disabled={busy}
                    title={t('Only this piece’s chain; the Build makes only the worn state’s mesh')}
                    onClick={() => onStateMesh(row, other)}>
                    {stateMeshAction(other, row.other_state_jobs, t)}
                  </button>
                </div>
              )
            ) : null}
          </StepRowView>
        )
      })}
      {!data.worn.length ? <div className="ga-hint">{t('Nothing worn')}</div> : null}
      {params ? (
        <TemplateParamsDialog character={character} itemId={params} onClose={() => setParams(null)}
          onSaved={onChanged} />
      ) : null}
    </div>
  )
}

/** Garment transfer: this drape was carried over from another character's body — with the way to a real one: the
 *  transferred drape is marked as not wanted (POST …/figure/template/{item}/real-drape), then the Build drapes it. */
function TransferLine({ character, itemId, from, failed, jobs, busy, onBuild }: {
  character: string
  itemId: string
  from: string
  /** Why the real drape asked for before did not come ("" = none was, or it is not known to have failed). */
  failed: string
  /** Image jobs the real drape leads to (cut pieces only). */
  jobs: number
  busy: boolean
  onBuild: () => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [posting, setPosting] = useState(false)
  const run = async () => {
    setPosting(true)
    try {
      await apiPost(`/characters/${encodeURIComponent(character)}/figure/template/${encodeURIComponent(itemId)}/real-drape`, {})
      onBuild()
    } catch (e) {
      toast(t(e instanceof Error ? e.message : String(e)), 'error')
    } finally {
      setPosting(false)
    }
  }
  return (
    <div style={BUTTONS}>
      <span className="ga-hint">{t('Transferred from {character}').replace('{character}', from)}</span>
      <button type="button" className="ga-btn ga-btn-sm" disabled={busy || posting} onClick={() => { void run() }}
        title={[t('Runs the Build and drapes this piece on this body itself, about a minute on the CPU. It holds for this state of the piece and the body: after a change the drape may be carried over again.'),
          ...(jobs > 0 ? [t('The texture from cut is then made for the new cut ({cost}).').replace('{cost}', imageJobsTr(jobs, t))] : [])].join(' ')}>
        {jobs > 0 ? `${t('Drape on this body')} — ${imageJobsTr(jobs, t)}` : t('Drape on this body')}
      </button>
      {failed ? (
        <span className="ga-hint" style={{ color: 'var(--warning, #d29922)' }} data-real-drape-failed="">
          {t('The real drape failed, the transferred one stays: {reason}').replace('{reason}', t(failed))}
        </span>
      ) : null}
    </div>
  )
}

function PlanRows({ data }: { data: FigurePayload }) {
  const { t } = useI18n()
  const rows = planRows(data, t)
  if (!rows.length) return <div className="ga-hint">{t('Nothing to build — every step is current.')}</div>
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <span className="ga-hint">
        {t('The Build runs these in order and skips what is current; Build above starts them.')}
      </span>
      {rows.map((r) => <StepRowView key={r.key} row={r} />)}
    </div>
  )
}

/** Round 2026-11-25 (Henrik's naked back): the worn body shape's views as small thumbnails, each with its own
 *  Regenerate (ShapeViewRegenerate: the in-app confirmation names the image jobs and that the next Build re-meshes
 *  the shape). A view that came out EMPTY although the dressed front wears clothing says so in red. */
function ShapeViews({ character, data, onStarted }: { character: string; data: FigurePayload; onStarted: () => void }) {
  const { t } = useI18n()
  const shape = data.body?.shape
  if (!shape?.views) return null
  const run = shape.regenerate?.running
  const last = shape.regenerate?.last
  const busy = data.build.running ? t('A Build runs — regenerate after it') : run ? t('A body shape view renders now') : null
  const enc = encodeURIComponent(character)
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
      <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
        {shape.views.map((v) => (
          <div key={v.view} style={{ display: 'flex', flexDirection: 'column', gap: 3, width: 120 }}>
            <span className="ga-hint">{t(SHAPE_VIEW_LABELS[v.view] || v.view)}{run?.view === v.view ? ` · ${t('Rendering…')}` : ''}</span>
            {v.exists ? (
              <RefImage key={`${v.view}-${v.stamp}`} src={`/characters/${enc}/figure/shape/${encodeURIComponent(shape.key)}/views/${v.view}?v=${v.stamp}`}
                height={150} radius={6} compact label={`${t('Body shape')} · ${t(SHAPE_VIEW_LABELS[v.view] || v.view)}`} />
            ) : <div className="ga-hint ga-ref-empty" style={{ height: 150 }}>{t('No render yet')}</div>}
            {v.lost_clothing ? (
              <span className="ga-hint" style={{ color: 'var(--danger, #f85149)' }}
                title={t('The draft wears nothing although the dressed front wears clothing — regenerate it.')}>
                {t('Lost the clothing')}</span>
            ) : v.empty ? <span className="ga-hint" title={t('Empty composite: the draft put nothing on — the base view unchanged')}>{t('Empty composite')}</span> : null}
            <ShapeViewRegenerate character={character} view={v.view} jobs={v.jobs}
              disabledReason={busy || (v.view !== 'front' && !shape.views?.find((f) => f.view === 'front')?.exists
                ? t('Render the front first') : null)} onStarted={onStarted} />
          </div>
        ))}
      </div>
      {last && !run && last.shape === shape.key && !last.ok ? (
        <div className="ga-hint" style={{ color: 'var(--danger, #f85149)' }}>
          {t('The last Regenerate of the {view} failed: {error}').replace('{view}', t(SHAPE_VIEW_LABELS[last.view] || last.view))
            .replace('{error}', last.error || t('unknown'))}</div>
      ) : null}
    </div>
  )
}

function BodySection({ data, character, onChanged, onOpenBaseBody }: {
  data: FigurePayload
  character: string
  onChanged: () => void
  onOpenBaseBody?: () => void
}) {
  const { t } = useI18n()
  if (!data.body) return <div className="ga-hint">{t('No body yet — Build makes it')}</div>
  const names = (state: string) => data.worn.filter((r) => r.mode === state && r.state !== 'left_out').map((r) => r.name)
  const shapeNames = [...(data.hair?.mode === 'body' ? [t('hair')] : []), ...names('in_body')]
  const plainNote = data.changes.find((c) => c.key === 'body')?.note
  const rows = bodyRows(data.body, shapeNames, t, data.build.running ? data.build.step?.name ?? null : null)
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      {rows.map((r) => (
        <StepRowView key={r.key} row={{ ...r, reason: r.key === 'plain' && plainNote ? `${r.reason} · ${t(plainNote)}` : r.reason }}>
          {r.key === 'plain' && onOpenBaseBody ? (
            <div style={BUTTONS}>
              <button type="button" className="ga-btn ga-btn-sm" onClick={onOpenBaseBody}
                title={baseBodyLine(data.body?.plain.state || 'ready', t)}>{t('Open Base body tab')}</button>
            </div>
          ) : null}
          {r.key === 'shape' && data.body?.shape.views?.length ? (
            <ShapeViews character={character} data={data} onStarted={onChanged} />
          ) : null}
        </StepRowView>
      ))}
      <span className="ga-fieldset-title" style={{ margin: '6px 0 0' }}>{t('Stored bodies and textures')}</span>
      <FigureStored character={character} onDeleted={onChanged} />
    </div>
  )
}
