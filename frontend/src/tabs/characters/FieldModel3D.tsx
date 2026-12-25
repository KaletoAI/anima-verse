import { createPortal } from 'react-dom'
import { clearModel3DPanel, publishModel3DPanel, useModel3DPanel, useModel3DTargets } from './model3dPanel'
import { hasExtensionSection, localAction, model3dHead } from './model3dModel'
import { StepLight } from './StepRows'
import { LIGHT_COLOR } from './stepStyle'
import { previewMotionSliders } from './motionFieldPreview'
import { ExtensionMotionSliders } from './ExtensionMotionDraft'
import type { Physics } from '../../lib/motionDraft'
import type { SecondaryMotionPayload, ExtensionRigDeclaration, CollisionPayload, FootPose, HairStrandRecord } from '@anima/scene-render'
import { STRAND_RECORD_VERSION } from '@anima/scene-render'
import { CollisionScales } from './CollisionScales'
import { collisionStepLine, recomputePath } from './collisionChannelsModel'
import type { ChannelDeclaration, ChannelOverrides } from './collisionChannelsModel'
/**
 * FieldModel3D — the character's 3D model for the current outfit. ONE model,
 * produced either way: GENERATE it from the T-pose render (mesh backend) or
 * UPLOAD a GLB/FBX. Both write the same per-outfit slot, so the animated
 * preview always shows the current model regardless of where it came from.
 * Rendered template-driven via the section flag `special: "model3d_gen"`.
 *
 * Backend: GET /characters/{n}/model3d (status), POST .../model3d/generate,
 * POST .../model3d/fetch-job (collect a finished gateway job by its id),
 * POST .../model3d/upload, POST .../model3d/rig, GET .../model3d/file (bytes),
 * DELETE .../model3d.
 *
 * Base-body pipeline (`st.pipeline`, server app/core/model3d_pipeline.py):
 * the outfit model is built on the rigged base body, so "Generate" is the
 * Figure tab's Build (FigureBuildButton, Ruling A13b — no mesh-backend dialog), re-rig acts on the base
 * body, and upload / "Fetch by job ID" / the upload rig label are not
 * offered (the server refuses them too).
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { ApiError, announceWrite, apiDelete, apiGet, apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { MeshBackendDialog } from '../../components/MeshBackendDialog'
import { Model3DViewer } from './Model3DViewer'
import { ModelStepLines, ModelSteps } from './ModelSteps'
import { ModelFaceActions } from './ModelFaceActions'
import type { FaceCleanupState, FaceReferenceState } from './ModelFaceActions'
import type { ModelStep, ModelStepLine } from './ModelSteps'
import type { Freshness } from './FreshnessBadge'
import { OutfitBatchDialog } from './OutfitBatchDialog'
import { BuildProblemNote } from './BuildProblem'
import { FigureBuildButton } from './FigureBuildButton'
import { clockSettings, formatDateTime, useClockSettings } from '../../lib/clockFormat'
import { staleModelText } from './figureModel'
import { ViewerSelect } from './StatePreviewRow'
import type { ModelStaleReason } from './figureModel'
import { useConfirm } from '../../lib/useConfirm'
import { pollGoesOn } from '../../lib/guardedPoll'

/** What Blender measured in the actual geometry — as opposed to what the
 *  file's header claims. Absent until the model has been measured. */
interface Model3DMeasured {
  /** world-space bounding box [x, y, z] in metres */
  dims_m?: number[]
  /** lowest point; 0 means the model stands on the ground plane */
  min_z?: number
  tris?: number
  verts?: number
  bones?: number
  mixamo_bones?: number
  /** bones named as fingers — the Mixamo rig always carries its 30, so the
   *  count alone never says whether they were skinned */
  finger_bones?: number
  /** finger bones that actually drive mesh (own a vertex with weight >= 0.5);
   *  0 with finger_bones > 0 = the hands were rigged as one block */
  finger_bones_weighted?: number
  /** vertices driven by a finger bone, as stored */
  finger_verts?: number
  /** 0 with vertex_colors > 0 = colour lives in the vertices, no UVs */
  uv_layers?: number
  vertex_colors?: number
  at?: string
}

/** Geometry-defect indicators (display only). The suspect verdict needs all
 *  three markers together — each alone is a false-alarm generator, and the
 *  rule is calibrated on one known case. Nothing acts on this. */
interface Model3DDiagnosis {
  data?: {
    skin_spread_max?: number
    skin_spread_bone?: string
    bones_with_verts?: number
    tiny_parts?: number
    loose_parts?: number
  }
  flags?: { skin_spread?: boolean; bones_missing?: boolean; fragments?: boolean }
  suspect?: boolean
  at?: string
}

export interface ExtensionRigResult {
  status?: 'none_applicable' | 'not_found' | 'failed' | 'applied'
  reason?: string
  metrics?: Record<string, unknown>
  per_tier?: Record<string, ExtensionRigResult>
}

export interface Model3DInfo {
  attached_part?: { status: string; reason: string; protrusion_mm: number | null; warning: boolean }
  limb_weights?: { checked: boolean; vertices: number; fully_foreign: number; error: string }
  /** The file stands at its real height (normalize ran). */
  normalized?: boolean
  /** The finger reset after normalize (server: model_overview.hand_summary) — a line per hand. */
  hands?: { checked: boolean; lines: ModelStepLine[]; error: string; detail: string }
  /** The distance tier's finger guard (model_overview.low_hands_line), absent without such a tier. */
  low_hands?: ModelStepLine
  tpose_status?: 'current' | 'changed' | 'other_outfit' | 'unknown'
  head_twist?: { current: number | null; corrected: number | null }
  clips?: Record<string, { loop: boolean }>
  rig_metrics?: {
    fold?: Record<string, number>
    sym_max_pct?: number
    landmark_fallback?: string[]
    clips?: Record<string, { stretch_p999: number; contact_err_max: number; tail_min_z: number; ik_unreachable: number }>
  }
  face_retexture?: { photo?: { balance: number; skin_recolor?: number | { status: string; reason: string }; tone_match?: number; brightness: number; applied_on?: 'hub' | 'local' | 'none'; reason?: string }; reference?: 'face' | 'front'; status: string; reason?: string; error?: string; at?: string; backend?: string; job_id?: string; face_texture_lost?: boolean; dark_gate?: { ok?: boolean; retried?: boolean; retry_yaw?: number; chosen?: string; dark_share?: number; photo_dark_share?: number; warning?: string }; upscale?: { status: string; backend?: string; in?: number[]; out?: number[]; cached?: boolean; busy?: boolean; error?: string } }
  face_retexture_revert?: 'snapshot' | 'rerig' | null
  face_retexture_snapshot?: { ok: boolean; created_at?: string; error?: string }
  face_retexture_compare_url?: string
  /** What the NEXT face retexture projects from (server `model3d.face_info`): the stored face texture source
   *  (A163) and, for the face view, whether the run renders it first (`face_view_due`). */
  face_reference?: FaceReferenceState | null
  model_rev?: string
  extension_rig?: ExtensionRigResult
  /** The served body's collision capsules (app/core/collision.py); null for
   *  a model that gets none. */
  collision?: CollisionPayload | null
  /** Every declared channel with its placement on this model or the plain reason (`collision_channels.
   *  declarations_info`) — the Channels panel off the pipeline. */
  channel_declarations?: ChannelDeclaration[]
  /** The fitted shoe's foot pose of the SERVED file (`garment_assembly.served_foot_pose`); null for the bare file.
   *  Every viewer of the served figure passes it on (Ruling A52): the shoe is bound with its foot turned back by
   *  the fit's extension, so without it the shoe stands bent up at the front with its heel through the floor. */
  foot_pose?: FootPose | null
  filename?: string
  /** signature of the SERVED file (nearest match: another combination's) */
  signature?: string
  /** how the served model was found: exact | neutral | nearest */
  match?: string
  /** Base-body pipeline: the served file was built on an older base body
   *  (or before the pipeline) — shown with all its details, plus a hint. */
  stale_base?: boolean
  /** The side overview of an outfit model on the base-body pipeline (server,
   *  app/core/model_overview.py); absent for a model of the old path, which
   *  keeps the overview built here. */
  steps?: ModelStep[]
  /** Current / outdated / no data — the viewer's corner badge. */
  freshness?: Freshness | null
  stale_reason?: ModelStaleReason
  /** Base-body pipeline: the face belongs to the base body — the face
   *  dialog and its status act on this signature. */
  face_signature?: string
  format?: string
  rig?: string
  rig_error?: string
  size?: number
  url?: string
  texture_url?: string
  created_at?: string
  backend?: string
  mesh_backend?: string
  rig_backend?: string
  has_unrigged_source?: boolean
  unrigged_source_reason?: string
  /** gateway job id when the model was collected afterwards by that id */
  job_id?: string
  source?: string
  source_filename?: string
  /** what the rig stage was asked for when this model was generated; absent
   *  for uploads. The measurement says what it actually delivered. */
  measured?: Model3DMeasured
  diagnosis?: Model3DDiagnosis
  /** Resolutions that exist for this file: always 'full', plus 'low' once a
   *  reduced version has been built. */
  tiers?: string[]
  low_size?: number
  low_tris?: number
  low_ratio?: number
  refined?: { retexture: boolean; reason?: string; bytes_saved?: number; at?: string }
  lod_error?: string
  /** The strand record of the served full-tier hair (`hair_strands.served`, strand-hair spec § 6.2.3): where to
   *  fetch it and its sha256. Null/absent = no per-strand hair (Swing off, no grafted hair, HairDeck chains). */
  hair_strands?: { url: string; sha256: string } | null
}

interface MeshBackend {
  name: string
  model?: string
  cost?: number
  face_num?: number | null
  /** Hard ceiling of the face count (0/absent = none). */
  face_num_max?: number | null
  /** Alias can bake reduced LOD stages in the same job (from its schema). */
  lod_stages?: boolean
}

export interface Model3DStatus {
  motion?: SecondaryMotionPayload
  motion_defaults?: SecondaryMotionPayload['groups']
  signature?: string
  rig?: string
  has_input?: boolean
  model?: Model3DInfo | null
  options?: { auto_generate?: boolean; face_before_rig?: boolean; face_cleanup?: boolean; face_source?: 'face' | 'front'; face_photo?: { balance?: number; skin_recolor?: number; tone_match?: number; brightness?: number };
    face_controls?: { strength?: number; feather?: number; render_resolution?: number; yaw?: number };
    extension_rig_models?: Record<string, Record<string, { enabled?: boolean; flip?: boolean; tip?: unknown }>>;
    extension_motion?: Record<string, Physics & { bounce?: number; weight?: number }>
    collision_scales?: Record<string, number>
    collision_channels?: ChannelOverrides }
  extension_groups?: ExtensionRigDeclaration[]
  /** Item id -> name of the pieces ``motion.held`` names. */
  held_item_names?: Record<string, string>
  /** Switches the served outfit model takes from its base model (locked here). */
  extension_inherited?: Record<string, { enabled: boolean; reason: string }>
  rig_backends?: MeshBackend[]
  /** The character's own rigger and what it means for the stored model (`model3d.rigger_state`). */
  rigger?: { pick: string; options: MeshBackend[]; chain: string[]; current: string; refused: string; due: boolean }
  upscale_backends?: MeshBackend[]
  upscale_runnable?: boolean
  face_retexture_backends?: MeshBackend[]
  face_retexture_result?: { task_id: string; ok: boolean; error?: string }
  rerig_result?: { task_id: string; ok: boolean; error?: string }
  backends?: MeshBackend[]
  default?: string
  animation_set?: string
  animation_sets?: string[]
  animation_set_derived?: string
  pending?: boolean
  /** Base-body pipeline state; null/absent off the pipeline. */
  pipeline?: {
    base_signature: string
    /** status of the current base model: ready | running | failed | unrigged; null = none */
    base_model?: string | null
    /** the base model's unrigged source is retained — what a re-rig needs */
    rerig_source: boolean
    /** every dressed view of the current outfit matches the current base */
    dressed_current: boolean
    /** The served model is NOT the current outfit's (another combination's stand-in, or none) —
     *  server `model3d_pipeline.fallback_state`; null when the current outfit's own model is served. */
    fallback?: { current_signature: string; current_name: string; served_signature: string;
      served_name: string } | null
  } | null
  /** The face cleanup of the source the face acts on (the base body's on
   *  the pipeline) — server `model3d.face_cleanup_state`. */
  face_cleanup?: FaceCleanupState | null
  /** Local Blender install — decides whether measuring is offered at all. */
  blender?: { enabled?: boolean; executable?: string; version?: string; usable?: boolean }
}

export function FieldModel3D({ character, onOpenBaseBody }: {
  character: string
  /** Switches to the Base body tab (where the plain body's face, rig and
   *  collision live on the pipeline — Task UI1). */
  onOpenBaseBody?: () => void
}) {
  // Subscribe to the shared clock settings so the stamps above re-render
  // once the server-configured format and timezone arrive.
  useClockSettings()
  const { t } = useI18n()
  const { toast } = useToast()
  const enc = encodeURIComponent(character)
  const [st, setSt] = useState<Model3DStatus>({})
  const [busy, setBusy] = useState(false)
  const { ask, dialog: confirmDialog } = useConfirm()
  const [analysisResults, setAnalysisResults] = useState<Array<{ message: string; error: boolean }>>([])
  const panel = useModel3DPanel(character)
  const targets = useModel3DTargets(character)
  useEffect(() => () => clearModel3DPanel(character), [character])
  const [clip, setClip] = useState({ character: '', url: '' })
  const playSituation = useCallback((url: string) => setClip({ character, url }), [character])
  const [sliderPreview, setSliderPreview] = useState<{ context: string; groups: Record<string, Physics> }>({ context: '', groups: {} })
  const [previewState, setPreviewState] = useState('')
  const [previewFilters, setPreviewFilters] = useState<Array<{ id: string; label?: string; bone_pose?: Record<string, unknown> }>>([])
  const previewRef = useRef<HTMLDivElement>(null)
  const previewRequestRef = useRef(0)
  const previewContextRef = useRef('')
  previewContextRef.current = `${enc}:${previewState}`
  const previewStateRef = useRef(previewState)
  previewStateRef.current = previewState
  // The state preview lives here only OFF the base-body pipeline (an animal, a temporary NPC) and only for a model
  // with extension groups; on the pipeline it sits beside the Base body tab's viewer (Ruling A66).
  const statePreviewHere = hasExtensionSection(st)
  useEffect(() => {
    if (!statePreviewHere) return
    let cancelled = false
    apiGet<{ filters?: typeof previewFilters }>('/admin/prompt-filters/data')
      .then(data => { if (!cancelled) setPreviewFilters((data.filters || []).filter(row => Object.keys(row.bone_pose || {}).length > 0)) })
      .catch(() => { if (!cancelled) setPreviewFilters([]) })
    return () => { cancelled = true }
  }, [statePreviewHere])

  // Bumped on every Analyze run and on a character switch: a run whose token is
  // no longer current must not write results into another character's panel.
  const analysisRunRef = useRef(0)
  const [dialogOpen, setDialogOpen] = useState(false)
  const [batchOpen, setBatchOpen] = useState(false)
  const [pendingFbx, setPendingFbx] = useState<File | null>(null)
  // Which resolution the viewer shows — a VIEW state, never sent anywhere.
  const [viewTier, setViewTier] = useState<'full' | 'low'>('full')
  /** Slider preview of the collision scales (CollisionScales) — shown in the viewer instead of the stored set. */
  const [collisionPreview, setCollisionPreview] = useState<CollisionPayload | null>(null)
  const [recomputing, setRecomputing] = useState(false)
  // "Fetch by job ID": a mesh run that outlived our own poll is collected from
  // the gateway afterwards. jobErrors holds a failed model check, which the
  // admin may override with "Store anyway".
  const [jobOpen, setJobOpen] = useState(false)
  const [jobId, setJobId] = useState('')
  const [jobErrors, setJobErrors] = useState<string[]>([])
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const texRef = useRef<HTMLInputElement>(null)

  const load = useCallback(async () => {
    if (!character) return
    const context = previewContextRef.current
    const selected = previewStateRef.current
    try {
      const d = await apiGet<Model3DStatus>(`/characters/${enc}/model3d${selected ? `?preview_states=${encodeURIComponent(selected)}` : ''}`)
      if (context !== previewContextRef.current) return
      setSt(d)
      return d
    } catch { /* what is shown stays; the poll asks again */ }
  }, [character, enc])

  // Meshing takes minutes — poll until the backend reports it finished.
  const startPoll = useCallback(() => {
    if (pollRef.current) clearInterval(pollRef.current)
    let n = 0
    pollRef.current = setInterval(async () => {
      n += 1
      const d = await load()
      if (!pollGoesOn(d, (a) => !!a.pending) || n >= 200) {
        if (pollRef.current) clearInterval(pollRef.current)
        setBusy(false)
      }
    }, 5000)
  }, [load])

  useEffect(() => {
    let cancelled = false
    analysisRunRef.current += 1
    setAnalysisResults([])
    setJobOpen(false)
    setJobId('')
    setJobErrors([])
    // A fresh character carries no in-flight click from the previous one — the
    // local busy flag must not bleed across the switch (it would otherwise pin
    // "Generating…" on every character). The authoritative state is st.pending.
    setBusy(false)
    setSt({})
    load().then((d) => {
      // Backend still meshing (switched in / reloaded mid-run)? Track it to
      // completion so the display clears on its own.
      if (!cancelled && pollGoesOn(d, (a) => !!a.pending)) startPoll()
    })
    return () => {
      cancelled = true
      if (pollRef.current) clearInterval(pollRef.current)
    }
  }, [load, startPoll])

  useEffect(() => {
    let cancelled = false
    let visible = false
    let pending = false
    const context = `${enc}:${previewState}`
    const refresh = async () => {
      if (cancelled || pending || !visible || document.visibilityState !== 'visible') return
      pending = true
      const token = ++previewRequestRef.current
      try {
        const data = await apiGet<Model3DStatus>(`/characters/${enc}/model3d${previewState ? `?preview_states=${encodeURIComponent(previewState)}` : ''}`)
        if (!cancelled && context === previewContextRef.current && token === previewRequestRef.current) setSt(data)
      } catch { /* Keep the last successful preview during temporary request failures. */ }
      finally { pending = false }
    }
    const observer = new IntersectionObserver(entries => {
      visible = entries.some(entry => entry.isIntersecting)
      if (visible) void refresh()
    })
    if (previewRef.current) observer.observe(previewRef.current)
    const timer = previewState === '' ? setInterval(() => void refresh(), 5000) : undefined
    document.addEventListener('visibilitychange', refresh)
    return () => {
      cancelled = true
      observer.disconnect()
      clearInterval(timer)
      document.removeEventListener('visibilitychange', refresh)
    }
  }, [enc, previewState, st.model?.url])

  // Open the picker (the dialog preselects the admin default / only backend).
  const openDialog = useCallback(() => setDialogOpen(true), [])

  const generate = useCallback(
    async (force: boolean, backend: string,
           opts?: { face_num?: number; texture_size?: number }) => {
      if (busy) return
      setDialogOpen(false)
      setBusy(true)
      try {
        const q = new URLSearchParams()
        if (force) q.set('force', '1')
        if (backend) q.set('backend', backend)
        if (opts?.face_num) q.set('face_num', String(opts.face_num))
        if (opts?.texture_size) q.set('texture_size', String(opts.texture_size))
        const qs = q.toString()
        await apiPost(`/characters/${enc}/model3d/generate${qs ? `?${qs}` : ''}`, {})
        toast(t('Generating…'))
        startPoll()
      } catch (e) {
        const msg = e instanceof ApiError && e.status === 409
          ? t('No pose render for the current outfit — generate it first')
          : (e as Error).message
        toast(t('Error') + ': ' + msg, 'error')
        setBusy(false)
      }
    },
    [busy, enc, startPoll, t, toast],
  )

  // Collects a finished gateway job as the current outfit's model. A job that
  // is still queued/running changes nothing and only reports its progress.
  const fetchJob = useCallback(
    async (force: boolean) => {
      const id = jobId.trim()
      if (!id || busy) return
      setBusy(true)
      try {
        const q = new URLSearchParams({ job: id })
        if (force) q.set('force', '1')
        const d = await apiPost<{ status?: string; progress?: number | null; warnings?: string[] }>(
          `/characters/${enc}/model3d/fetch-job?${q.toString()}`, {})
        if (d.status === 'stored') {
          setJobErrors([])
          setJobOpen(false)
          setJobId('')
          await load()
          const warn = d.warnings || []
          toast(warn.length ? `${t('Saved')} — ${warn.join(' · ')}` : t('Saved'))
        } else {
          const pct = typeof d.progress === 'number' ? ` — ${Math.round(d.progress * 100)} %` : ''
          toast(`${d.status === 'queued' ? t('Job is still queued on the gateway') : t('Job is still running on the gateway')}${pct}`)
        }
      } catch (e) {
        const detail = e instanceof ApiError ? (e.detail as { errors?: unknown } | null) : null
        const errs = Array.isArray(detail?.errors) ? (detail.errors as string[]) : []
        if (errs.length) {
          setJobErrors(errs)
        } else {
          toast(t('Error') + ': ' + (e as Error).message, 'error')
        }
      } finally {
        setBusy(false)
      }
    },
    [busy, enc, jobId, load, t, toast],
  )

  // Independent per-character generation options.
  const setModelOption = useCallback(
    async (key: 'auto_generate', value: boolean) => {
      setSt((prev) => ({ ...prev, options: { ...(prev.options || {}), [key]: value } }))
      try {
        const d = await apiPost<{ options: Model3DStatus['options'] }>(
          `/characters/${enc}/model3d/options`, { [key]: value })
        setSt((prev) => ({ ...prev, options: d.options }))
        toast(t('Saved'))
      } catch (e) {
        toast(t('Error') + ': ' + (e as Error).message, 'error')
        load()
      }
    },
    [enc, load, t, toast],
  )

  // Upload a model AS the current-outfit model. GLB = one file; FBX = two
  // (the basecolor PNG is asked for right after). Validation errors come back
  // as 422 with concrete reasons — surface them, not a bare "failed".
  const uploadFiles = useCallback(
    async (file: File, texture: File | null) => {
      if (!file || busy) return
      setBusy(true)
      try {
        const fd = new FormData()
        fd.append('file', file)
        if (texture) fd.append('texture', texture)
        const res = await fetch(`/characters/${enc}/model3d/upload`, {
          method: 'POST',
          body: fd,
          credentials: 'same-origin',
        })
        const body = await res.json().catch(() => null)
        if (!res.ok) {
          const errs: string[] = Array.isArray(body?.detail?.errors) ? body.detail.errors : []
          throw new Error(errs.length ? errs.join(' · ') : (body?.detail?.toString?.() || `HTTP ${res.status}`))
        }
        announceWrite(`/characters/${enc}`)
        const warn: string[] = Array.isArray(body?.warnings) ? body.warnings : []
        await load()
        toast(warn.length ? `${t('Saved')} — ${warn.join(' · ')}` : t('Saved'))
      } catch (e) {
        toast(t('Error') + ': ' + (e as Error).message, 'error')
      } finally {
        setBusy(false)
        setPendingFbx(null)
      }
    },
    [busy, enc, load, t, toast],
  )

  const pickFile = useCallback(
    (file: File) => {
      if (file.name.toLowerCase().endsWith('.fbx')) {
        setPendingFbx(file)
        texRef.current?.click()
        return
      }
      uploadFiles(file, null)
    },
    [uploadFiles],
  )

  const setRig = useCallback(
    async (rig: string) => {
      try {
        await apiPost(`/characters/${enc}/model3d/rig`, { rig })
        await load()
        toast(t('Saved'))
      } catch (e) {
        toast(t('Error') + ': ' + (e as Error).message, 'error')
      }
    },
    [enc, load, t, toast],
  )

  // Both checks write the sidecar, so run sequentially and retain both results.
  const analyze = useCallback(async () => {
    const run = ++analysisRunRef.current
    const current = () => analysisRunRef.current === run
    setBusy(true)
    setAnalysisResults([])
    try {
      for (const [action, success] of [['measure', t('Measured')], ['diagnose', t('Geometry checked')]]) {
        let message = success
        let error = false
        try {
          const result = await apiPost<{ ok?: boolean; status?: string; error?: string }>(
            `/characters/${enc}/model3d/${action}?force=1`, {})
          if (!current()) return
          if (result.ok === false || result.status === 'stale' || result.error) {
            error = true
            message = `${success}: ${result.status || t('Error')}${result.error ? ` · ${result.error}` : ''}`
          }
          await load()
        } catch (e) {
          error = true
          message = `${success}: ${t('Error')}: ${(e as Error).message}`
        }
        if (!current()) return
        setAnalysisResults(results => [...results, { message, error }])
        toast(message, error ? 'error' : undefined)
      }
    } finally {
      if (current()) setBusy(false)
    }
  }, [enc, load, t, toast])

  // Re-encodes the textures. Writes the model, so it is offered only for a
  // model this outfit actually owns.
  const retexture = useCallback(async () => {
    setBusy(true)
    try {
      const d = await apiPost<{ applied?: boolean; reason?: string; bytes_saved?: number }>(
        `/characters/${enc}/model3d/retexture`, {})
      await load()
      toast(
        d.applied
          ? `${t('Textures re-encoded')} — ${(((d.bytes_saved || 0) / (1024 * 1024))).toFixed(1)} MB ${t('saved')}`
          : `${t('Left unchanged')}: ${d.reason || t('nothing to do')}`,
      )
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setBusy(false)
    }
  }, [enc, load, t, toast])

  // Builds the distance mesh at the detail configured for characters
  // (Media Generation → Blender Refinement).
  const buildLod = useCallback(async () => {
    setBusy(true)
    try {
      const d = await apiPost<{ tris?: number; tris_before?: number }>(
        `/characters/${enc}/model3d/lod`, {})
      await load()
      toast(`${t('Distance mesh built')}: ${d.tris_before?.toLocaleString()} → ${d.tris?.toLocaleString()} ${t('tris')}`)
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setBusy(false)
    }
  }, [enc, load, t, toast])

  const rebuildExtensions = useCallback(async () => {
    setBusy(true)
    try {
      const query = new URLSearchParams({ signature: st.model?.signature || '', tier: viewTier, force: 'true' })
      const result = await apiPost<{ ok?: boolean; reason?: string; error?: string; status?: string; extension_rig?: ExtensionRigResult }>(
        `/characters/${enc}/model3d/extension-rig?${query}`, {})
      await load()
      toast(`${t('Extension bones')}: ${result.reason || result.error || result.extension_rig?.reason || result.extension_rig?.status || result.status || t('Updated')}`,
        result.ok === false ? 'error' : undefined)
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally { setBusy(false) }
  }, [enc, load, st.model?.signature, viewTier, t, toast])

  const queueExtensions = useCallback(async () => {
    setBusy(true)
    try {
      await apiPost(`/characters/${enc}/model3d/extension-rig/batch`, {})
      toast(t('Queued in Improvements'))
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally { setBusy(false) }
  }, [enc, t, toast])

  const setExtensionOption = useCallback(async (id: string, key: 'enabled' | 'flip', value: boolean) => {
    const sig = st.model?.signature
    if (!sig) return
    setBusy(true)
    try {
      const modelOverrides = st.options?.extension_rig_models?.[sig]
      const overrides = { ...modelOverrides,
        [id]: { ...modelOverrides?.[id], [key]: value } }
      const result = await apiPost<{ options: Model3DStatus['options'] }>(
        `/characters/${enc}/model3d/options`, { signature: sig, extension_rig: overrides })
      setSt((previous) => ({ ...previous, options: result.options }))
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally { setBusy(false) }
  }, [enc, st.model?.signature, st.options?.extension_rig_models, t, toast])

  const setExtensionMotion = useCallback(async (id: string, values?: Physics, slidersOnly = false) => {
    setBusy(true)
    try {
      const overrides = structuredClone(st.options?.extension_motion ?? {})
      if (slidersOnly) overrides[id] = { ...overrides[id], ...values }
      else if (values === undefined || !Object.keys(values).length) delete overrides[id]
      else overrides[id] = values
      for (const group of st.extension_groups ?? []) {
        if (group.controls != null && overrides[group.id]) {
          overrides[group.id] = Object.fromEntries(Object.entries(overrides[group.id]).filter(([key]) => group.controls!.includes(key)))
        }
      }
      const result = await apiPost<{ options: Model3DStatus['options'] }>(
        `/characters/${enc}/model3d/extension-motion`, { extension_motion: overrides })
      setSt(previous => ({ ...previous, options: result.options }))
      toast(t('Saved'))
      await load()
      if (slidersOnly) setSliderPreview(previous => {
        const groups = { ...previous.groups }
        delete groups[id]
        return { ...previous, groups }
      })
      return true
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
      return false
    } finally { setBusy(false) }
  }, [enc, load, st.extension_groups, st.options?.extension_motion, t, toast])

  const remove = useCallback(async () => {
    try {
      await apiDelete(`/characters/${enc}/model3d`)
      await load()
      toast(t('Deleted'))
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
  }, [enc, load, t, toast])

  const model = st.model
  const pipeline = st.pipeline || null
  const canRerig = pipeline ? pipeline.rerig_source : !!model?.has_unrigged_source
  // A nearest match is another combination's model served as stand-in —
  // there is nothing stored for THIS outfit to replace or delete.
  const owned = !!model && model.match !== 'nearest'
  const pending = !!st.pending || busy
  const sizeMb = model?.size ? (model.size / (1024 * 1024)).toFixed(1) : ''
  const measured = model?.measured
  const canMeasure = !!st.blender?.usable
  // Finger verdict from the measurement: bones alone say nothing (the Mixamo
  // rig always carries its 30), so it is the WEIGHTED finger bones that
  // decide. A measurement from before this field asks for a re-measure.
  const fingers = ((): { label: string } => {
    if (!measured || typeof measured.finger_bones !== 'number') {
      return { label: t('fingers: measure again to see') }
    }
    if (measured.finger_bones === 0) {
      return { label: `${t('no finger bones')}` }
    }
    const weighted = measured.finger_bones_weighted ?? 0
    if (weighted === 0) {
      return {
        label: `${t('fingers not rigged — bones without mesh, the hand moves as one block')}`,
      }
    }
    return {
      label: `${t('fingers rigged')} (${weighted}/${measured.finger_bones} ${t('finger bones drive mesh')})`,
    }
  })()
  // Only a Mixamo rig can play the shared clips (humanoid characters).
  const mixamo = (model?.rig || st.rig) === 'mixamo'
  const rigless = model?.rig === 'none'
  const bust = model?.model_rev || model?.created_at || st.signature || ''

  // Cache-bust per combination so a re-generated mesh is re-fetched. The tier
  // is part of the URL, so switching it reloads the viewer with the other
  // resolution — same camera, same clip, only the mesh changes.
  const viewerUrl = model
    ? `/characters/${enc}/model3d/file?v=${encodeURIComponent(bust)}`
      + (viewTier === 'low' ? '&tier=low' : '')
    : ''
  const hasLow = !!model?.tiers?.includes('low')
  const sliderContext = `${character}:${model?.signature || st.signature || ''}`
  // The per-strand hair of the served model (Ruling A108): the game's record, fetched once per sha256, run by the
  // viewer the way the 3D client runs it (strand-hair spec § 6.2.5). Only the full tier carries the binding.
  const strandRef = model?.hair_strands?.url && model.hair_strands.sha256 ? model.hair_strands : null
  const strandKey = strandRef ? `${strandRef.url}|${strandRef.sha256}` : ''
  const [strandFetch, setStrandFetch] = useState<{ key: string; record: HairStrandRecord | null } | null>(null)
  useEffect(() => {
    if (!strandKey) return
    let gone = false
    apiGet<HairStrandRecord>(strandKey.slice(0, strandKey.indexOf('|')))
      .then((record) => { if (!gone) setStrandFetch({ key: strandKey, record: record?.version === STRAND_RECORD_VERSION ? record : null }) })
      .catch(() => { if (!gone) setStrandFetch({ key: strandKey, record: null }) })
    return () => { gone = true }
  }, [strandKey])
  const strandRecord = strandKey && strandFetch?.key === strandKey ? strandFetch.record : null
  const strandHair = useMemo(() => (strandRecord && viewTier === 'full' ? { record: strandRecord, stiffness: 1 } : null),
    [strandRecord, viewTier])
  const strandNote = !strandKey ? undefined
    : viewTier !== 'full' ? t('The distance model carries no strands — the hair stays on its chains.')
      : strandFetch?.key !== strandKey ? t('Loading the strands…')
        : !strandRecord ? t('No strand record for this fit — the hair stays still.') : undefined
  const previewMotion = useMemo(() => {
    const overrides = { ...st.options?.extension_motion }
    for (const group of st.extension_groups ?? []) {
      if (group.controls != null && overrides[group.id]) {
        overrides[group.id] = Object.fromEntries(Object.entries(overrides[group.id]).filter(([key]) => group.controls!.includes(key)))
      }
    }
    return previewMotionSliders(st.motion, st.motion_defaults,
      overrides, sliderPreview.context === sliderContext ? sliderPreview.groups : {})
  }, [st.motion, st.motion_defaults, st.extension_groups, st.options?.extension_motion, sliderPreview, sliderContext])
  const motionToolbar = st.extension_groups?.map(group => st.motion_defaults?.[group.id] && (group.controls == null || group.controls.some(key => ['bounce', 'weight'].includes(key))) ? (
    <fieldset className="ga-fieldset ga-model3d-group" key={`${sliderContext}:${group.id}`}>
      <legend>{group.id}</legend>
      <ExtensionMotionSliders controls={group.controls} overrides={st.options?.extension_motion?.[group.id] ?? {}}
        disabled={pending || rigless}
        onPreview={values => setSliderPreview(previous => ({ context: sliderContext,
          groups: { ...(previous.context === sliderContext ? previous.groups : {}), [group.id]: values } }))}
        onSave={values => setExtensionMotion(group.id, values, true)} />
    </fieldset>
  ) : null)
  const extensionResult = model?.extension_rig?.per_tier?.[viewTier] || model?.extension_rig
  const panelSnapshot = useMemo(() => ({
    st, pending, busy, rigless, mixamo, viewTier, extensionResult, canMeasure, model,
    setModelOption, setExtensionOption, setExtensionMotion, rebuildExtensions,
    playUrl: clip.character === character ? clip.url : '', setPlayUrl: playSituation,
  }), [st, pending, busy, rigless, mixamo, viewTier, extensionResult, canMeasure, model,
    setModelOption, setExtensionOption, setExtensionMotion, rebuildExtensions, clip, character, playSituation])
  useEffect(() => { publishModel3DPanel(character, panelSnapshot) }, [character, panelSnapshot])

  // One line per check (dot + label + short state); everything else in the tooltip.
  const statusRow = (label: string, value: string, color: string, explanation: string) => (
    <div className="ga-model3d-status-row"
      title={[`${label}: ${value}`, explanation && explanation !== value ? explanation : ''].filter(Boolean).join('\n')}>
      <span className={`ga-model3d-status-dot ga-model3d-status-${color}`} />
      <span className="ga-model3d-status-text">{label} · {value}</span>
    </div>
  )
  const tp = model?.tpose_status || 'unknown'
  const currentTwist = model?.head_twist?.current
  const fixedTwist = model?.head_twist?.corrected
  const turned = currentTwist != null && Math.abs(currentTwist) > 2
  const rigText = model?.rig_error ? t('Error') : turned
    ? `${t('head {n}° turned').replace('{n}', String(Math.abs(Math.round(currentTwist))))} → ${t('Re-rig')}`
    : `${model?.rig_backend || '–'}${fixedTwist != null ? ` · ${t('head {n}° fixed').replace('{n}', String(Math.abs(Math.round(fixedTwist))))}` : ''}`
  const face = model?.face_retexture
  const up = face?.upscale
  const faceText = face?.status === 'failed' ? t('Failed') : face?.status === 'skipped' ? t('Skipped') : face?.face_texture_lost ? t('Face texture lost')
    : face?.status === 'applied' ? (face.reference === 'face' ? t('Face view') : up?.status === 'applied' && up.backend
      ? `${up.backend}${up.in?.[0] && up.out?.[0] ? ` ×${+(up.out[0] / up.in[0]).toFixed(1)}` : ''}` : t('applied')) : '–'
  const photoText = face?.status === 'applied' && face.photo ? `${face.photo.balance ? ` · ${t('Light balance')} ${Math.round(face.photo.balance * 100)} %` : ''}${face.photo.tone_match != null && face.photo.tone_match !== 1 ? ` · ${t('Skin tone match')} ${Math.round(face.photo.tone_match * 100)} %` : ''}${typeof face.photo.skin_recolor === 'number' && face.photo.skin_recolor !== 1 ? ` · ${t('Skin colour correction')} ${Math.round(face.photo.skin_recolor * 100)} %` : ''}${face.photo.brightness !== 1 ? ` · ${t('Face brightness')} ${Math.round(face.photo.brightness * 100)} %` : ''}${face.photo.applied_on === 'hub' ? ' (hub)' : face.photo.applied_on === 'none' ? '' : ' (local)'}` : ''
  const part = model?.attached_part
  const partBuilt = part?.status === 'built' || part?.status === 'applied'
  const partText = partBuilt ? (part?.warning
    ? t('built — body still shows a protrusion of {n} mm; regenerate the pose render').replace('{n}', String(part.protrusion_mm))
    : t('built')) : part?.reason || t('not built')
  const weights = model?.limb_weights
  const hands = model?.hands
  const weightsText = weights?.error ? t('Error') : !weights?.checked ? t('not checked')
    : weights.vertices > 0 ? t('{n} vertices repaired').replace('{n}', String(weights.vertices)) : t('clean')
  const statusPanel = model?.steps?.length ? <ModelSteps steps={model.steps} /> : <div className="ga-model3d-status">
    {statusRow(t('Pose render'), tp === 'current' ? t('current') : tp === 'changed' ? t('re-rendered')
      : tp === 'other_outfit' ? t('other outfit') : t('unknown'),
      tp === 'current' ? 'green' : tp === 'changed' ? 'red' : tp === 'other_outfit' ? 'yellow' : 'grey',
      t('Pose render freshness'))}
    {statusRow(t('Mesh'), model?.mesh_backend || '–', model?.mesh_backend ? 'green' : 'grey', model?.mesh_backend || t('unknown'))}
    {statusRow(t('Rig'), rigText, model?.rig_error ? 'red' : turned ? 'yellow' : model?.rig_backend && currentTwist != null ? 'green' : 'grey', model?.rig_error || rigText)}
    {mixamo && statusRow(t('Weights'), weightsText, weights?.error ? 'red' : weights?.checked ? 'green' : 'yellow',
      weights?.error || (weights?.checked ? weightsText : t('Run the improvement "Repair rig weights"')))}
    {/* The finger reset (only where it can run: a normalised model with its unrigged source) and the
        distance tier's finger guard — one line per hand under the row. */}
    {mixamo && model?.normalized && hands && (hands.checked || model.has_unrigged_source) && statusRow(t('Hands'),
      hands.error && !hands.checked ? t('Error') : hands.checked ? t('Done') : t('not checked'),
      hands.error ? (hands.checked ? 'yellow' : 'red') : hands.checked ? 'green' : 'yellow',
      hands.error || hands.detail || (hands.checked ? '' : t('Run the improvement "Restore the fingers"')))}
    {mixamo && model?.normalized && <ModelStepLines lines={hands?.lines} />}
    {mixamo && model?.low_hands && <ModelStepLines lines={[{ ...model.low_hands, label: 'Distance mesh' }]} />}
    {part && statusRow(t('Part'), partText, !partBuilt ? 'red' : part.warning ? 'yellow' : 'green', partText)}
    {statusRow(t('Face'), faceText, face?.status === 'failed' ? 'red' : face?.face_texture_lost ? 'yellow' : face?.status === 'applied' ? 'green' : 'grey', [face?.error || face?.reason, photoText.replace(/^ · /, '')].filter(Boolean).join('\n'))}
  </div>
  const rigMetrics = model?.rig_metrics
  const hasRigMetrics = rigMetrics && (typeof rigMetrics.sym_max_pct === 'number'
    || Object.values(rigMetrics.fold || {}).some(v => typeof v === 'number')
    || Object.values(rigMetrics.clips || {}).some(v => Object.values(v).some(n => typeof n === 'number'))
    || !!rigMetrics.landmark_fallback?.length)


  // Collision capsules beside the viewer, so a slider's effect shows while it
  // moves. On the pipeline the set belongs to the base body (outfit models
  // inherit it) and is edited in the Base body tab — together with the channel settings; this model's collision step
  // (its light, the reason and its own "Recompute collision capsules", local, no hub job) stays here.
  const collisionStep = model?.steps?.find((row) => row.id === 'collision') ?? null
  const collisionLine = collisionStepLine(collisionStep)
  const recompute = async () => {
    if (!model?.signature) return
    setRecomputing(true)
    try {
      await apiPost(recomputePath(character, model.signature), {})
      toast(t('Collision capsules recomputed'))
      await load()
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally { setRecomputing(false) }
  }
  const recomputeRow = model?.signature ? (
    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
      {collisionLine ? (
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }} title={collisionStep?.detail || undefined}>
          <StepLight light={collisionLine.light} />
          <span className="ga-hint" style={{ color: LIGHT_COLOR[collisionLine.light] }}>
            {t('Collision capsules')} · {t(collisionLine.state)}
            {collisionLine.state === 'Due' ? ` — ${t('Channel settings changed — recompute to apply')}` : ''}
          </span>
        </span>
      ) : null}
      <button type="button" className="ga-btn ga-btn-sm" disabled={pending || recomputing}
        title={t('Fits this model’s collision capsules again and applies the saved channel settings — also when current.')}
        onClick={() => { void recompute() }}>{t('Recompute collision capsules')}</button>
      <span className="ga-hint">{t('local, no hub job')}</span>
    </div>
  ) : null
  // The scales panel previews live (the channels are the Base body tab's, Ruling A102).
  const viewerCollision = collisionPreview ?? model?.collision
  const collisionPanel = model && mixamo && model.format === 'glb' && model.collision !== undefined ? (
    pipeline ? (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
        <div className="ga-hint" title={t('Outfit models on the base body inherit its capsule set.')}>
          {t('Collision capsules')}: {t('from the base body')}
          {model.collision?.capsules ? ` · ${t('{n} capsules').replace('{n}', String(model.collision.capsules.length))}` : ''}
          {model.collision?.channels?.length
            ? ` · ${t('{n} channels').replace('{n}', String(model.collision.channels.length))}` : ''}
        </div>
        {recomputeRow}
        {onOpenBaseBody ? (
          <div className="ga-face-actions-row">
            <span className="ga-hint">{t('Capsule and channel settings are made in the Base body tab.')}</span>
            <button type="button" className="ga-btn ga-btn-sm" onClick={onOpenBaseBody}>{t('Open Base body tab')}</button>
          </div>
        ) : null}
      </div>
    ) : (
      <>
        <CollisionScales character={character} collision={model.collision}
          scales={st.options?.collision_scales} disabled={pending}
          onPreview={setCollisionPreview} onSaved={load} />
        {/* Ruling A102: the channel settings and display live only in the Base body tab. */}
        {model.channel_declarations?.length ? recomputeRow : null}
      </>
    )
  ) : null
  // On the base-body pipeline the Bounce / Weight sliders sit in the Base body tab's Extension bones box
  // (Ruling A45); the preview here plays the saved values on the outfit model.
  const sliderTools = rigless || pipeline ? null : motionToolbar
  // Beside the viewer only what changes it live (off the pipeline: the collision scales and the motion sliders);
  // on the pipeline the capsule line is a fact of the Steps sub-tab and the viewer takes the whole column.
  const asideTools = !pipeline && (collisionPanel || sliderTools?.some(Boolean))
    ? <>{collisionPanel}{sliderTools}</> : undefined

  const fallback = pipeline?.fallback || null
  // A stand-in on screen: said once; the flow head's Build builds the current outfit (Ruling A13b — the old
  // "Build current outfit" button started the same Build).
  const fallbackBanner = fallback ? (
    <div className="ga-hint" role="status" style={{ color: 'var(--ga-warn, #c77d0a)' }}>
      {fallback.served_signature
        ? t('Showing {served} — current outfit not built yet ({current}).')
          .replace('{served}', fallback.served_name || fallback.served_signature)
          .replace('{current}', fallback.current_name || fallback.current_signature)
        : t('Current outfit not built yet ({current}).')
          .replace('{current}', fallback.current_name || fallback.current_signature)}
    </div>
  ) : null
  const head = model3dHead({ pending, hasModel: !!model, rigError: !!model?.rig_error,
    standIn: !!fallback || model?.match === 'nearest',
    stale: !!model?.stale_base || model?.freshness?.state === 'stale' }, t)

  // The Steps sub-tab (Model3DDetails): the model's steps, one line each, the numbers on mouse-over.
  const stepsPart = model ? (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      {statusPanel}
      {pipeline ? collisionPanel : null}
    </div>
  ) : <div className="ga-hint">{t('No model yet — the steps show once it is built')}</div>

  // The Model sub-tab: what the file is, what was measured, and the single steps on it with their cost.
  const modelPart = (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      {model ? (
        <>
          {hasRigMetrics && model.rig_metrics ? (
            <fieldset className="ga-fieldset">
              <legend>{t('Rig metrics')}</legend>
              {Object.entries(model.rig_metrics.fold || {}).filter(([, value]) => typeof value === 'number').map(([leg, fold]) => <div key={leg}>{t('Leg fold')}: {leg} — {fold.toFixed(3)}</div>)}
              {typeof model.rig_metrics.sym_max_pct === 'number' ? <div>{t('Symmetry error')}: {model.rig_metrics.sym_max_pct.toFixed(3)} %</div> : null}
              {Object.entries(model.rig_metrics.clips || {}).filter(([, value]) => Object.values(value).some(n => typeof n === 'number')).map(([name, metrics]) => (
                <div key={name}>{name}: {[
                  typeof metrics.stretch_p999 === 'number' ? `${t('Stretch p99.9')} ${metrics.stretch_p999.toFixed(3)}` : '',
                  typeof metrics.contact_err_max === 'number' ? `${t('Contact error')} ${metrics.contact_err_max.toFixed(3)} %` : '',
                  typeof metrics.tail_min_z === 'number' ? `${t('Tail minimum')} ${metrics.tail_min_z.toFixed(4)} m` : '',
                  typeof metrics.ik_unreachable === 'number' ? `${t('IK unreachable')} ${metrics.ik_unreachable}` : '',
                ].filter(Boolean).join(' · ')}</div>
              ))}
              {model.rig_metrics.landmark_fallback?.length ? <p className="ga-hint">{t('Landmark fallback')}: {model.rig_metrics.landmark_fallback.join(', ')}</p> : null}
            </fieldset>
          ) : null}
          <div className="ga-hint">
            {model.source === 'upload' ? t('uploaded') : t('generated')}
            {' · '}
            {(model.format || '').toUpperCase()}
            {model.rig ? ` · ${t('rig')}: ${model.rig}` : ''}
            {sizeMb ? ` · ${sizeMb} MB` : ''}
            {model.texture_url ? ` · +${t('texture')}` : ''}
            {model.backend ? ` · ${model.backend}` : ''}
            {model.job_id ? ` · ${t('job')} ${model.job_id}` : ''}
            {model.created_at ? ` · ${formatDateTime(model.created_at, clockSettings())}` : ''}
            {model.source_filename ? ` · ${model.source_filename}` : ''}
          </div>
          {/* What is actually IN the file, measured by Blender — the line
              above only repeats what the container claims. */}
          {measured ? (
            <div className="ga-hint">
              {/* Named axes, not three bare numbers: the height is the third
                  one, and read as the first it looks like the figure is the
                  wrong size when it is only the width. */}
              <span title={t('Raw size of the mesh as stored. The 3D client scales every figure to the character height, so this is not the size on screen.')}>
                {`${t('measured')}: ${t('Height')} ${(measured.dims_m?.[2] ?? 0).toFixed(2)} m`}
                {` · ${t('Width')} ${(measured.dims_m?.[0] ?? 0).toFixed(2)} · ${t('Depth')} ${(measured.dims_m?.[1] ?? 0).toFixed(2)}`}
              </span>
              {measured.bones
                ? ` · ${measured.bones} ${t('bones')}${measured.mixamo_bones ? ' (mixamo)' : ''}`
                : ''}
              {/* Are the fingers rigged? Not a bone count — the Mixamo rig
                  always ships its finger bones — but whether those bones own
                  vertices. */}
              {measured.bones ? (
                <span
                  title={t('Finger bones that own at least one vertex with weight ≥ 0.5. A "No fingers" bake keeps the bones but skins the whole hand to the hand bone.')}
                >
                  {` · ${fingers.label}`}
                </span>
              ) : null}
              {measured.uv_layers === 0 && (measured.vertex_colors || 0) > 0
                ? ` · ${t('no UVs, colour in the vertices')}`
                : ''}
              {typeof measured.min_z === 'number' && Math.abs(measured.min_z) > 0.01
                ? ` · ${t('centred on the origin, not standing on the ground')}`
                : ''}
            </div>
          ) : null}
          {/* Defect indicators (display only): the verdict needs all three
              markers together; single markers are listed as numbers so a
              mermaid tail does not read as a defect. */}
          {model.diagnosis ? (
            <div className="ga-hint" style={model.diagnosis.suspect ? { color: 'var(--ga-warn, #c77d0a)' } : undefined}>
              {model.diagnosis.suspect
                ? `⚠ ${t('Geometry looks broken (all three markers fire): garment surfaces far off their bones, most joints without vertices, many floating fragments. Regenerating with a better pose render usually fixes this.')}`
                : `${t('geometry check')}: ${t('no defect pattern')}`}
              {model.diagnosis.data
                ? ` · ${t('spread')} ${(model.diagnosis.data.skin_spread_max ?? 0).toFixed(1)}`
                  + `${model.diagnosis.data.skin_spread_bone ? ` (${model.diagnosis.data.skin_spread_bone})` : ''}`
                  + ` · ${model.diagnosis.data.bones_with_verts ?? 0} ${t('joints with mesh')}`
                  + ` · ${model.diagnosis.data.tiny_parts ?? 0} ${t('fragments')}`
                : ''}
            </div>
          ) : null}
          {/* Upload rig declarations decide whether shared clips apply.
              (owned: the update writes the CURRENT combination's sidecar —
              a nearest stand-in has none.) */}
          {owned && model.source === 'upload' && !pipeline ? (
            <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
              <span className="ga-hint" style={{ whiteSpace: 'nowrap' }}>{t('Rig')}</span>
              <select
                className="ga-input"
                value={model.rig || 'mixamo'}
                disabled={pending}
                onChange={(e) => setRig(e.target.value)}
              >
                <option value="mixamo">mixamo</option>
                <option value="generic">generic</option>
              </select>
            </label>
          ) : null}
        </>
      ) : null}
      {model ? <div className="ga-hint">
        {pipeline
          ? `${t('Built from the base body')} · ${pipeline.base_signature}`
          : <>{t('Mesh backend')}: {model.mesh_backend || t('Unknown')} · {t('Rig backend')}: {model.rig_backend || t('Unknown')}</>}
      </div> : null}
      {model?.refined && !model.refined.retexture && model.refined.reason ? <p className="ga-hint" role="status">{t('Texture re-encoding failed — the model was published without this improvement.')}: {model.refined.reason}</p> : null}
      {model?.lod_error ? <p className="ga-hint" role="status">{t('Distance mesh rebuild failed')}: {model.lod_error}</p> : null}
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
        {model ? (
          <a className="ga-btn ga-btn-sm" href={`/characters/${enc}/model3d/file?download=true`} download>
            {t('Download')}
          </a>
        ) : null}
        {model && canMeasure ? (
          <button type="button" className="ga-btn ga-btn-sm" disabled={pending} onClick={analyze}
            title={`${t('Reads the real size, triangle count and bone names out of the file. Does not change the model.')} ${t('Checks the geometry for the known bake defect (garments turned into flat surfaces). Reads only — the finding is shown, nothing is changed.')}`}>
            {localAction('Analyze', t)}
          </button>
        ) : null}
        {/* Only for a GLB this outfit owns — it rewrites the stored file. */}
        {owned && canMeasure && model?.format === 'glb' ? (
          <button type="button" className="ga-btn ga-btn-sm" disabled={pending} onClick={retexture}
            title={t('Re-encodes the textures to JPEG — typically 60–90 % smaller with the geometry untouched. The original is kept, and the result is only used if it still validates.')}>
            {localAction('Shrink textures', t)}
          </button>
        ) : null}
        {owned && canMeasure && model?.format === 'glb' ? (
          <button type="button" className="ga-btn ga-btn-sm" disabled={pending} onClick={buildLod}
            title={t('Builds a reduced copy of this mesh for viewing at a distance. The full model is untouched — the client picks whichever fits the camera distance.')}>
            {localAction(model.tiers?.includes('low') ? 'Rebuild distance mesh' : 'Build distance mesh', t)}
          </button>
        ) : null}
        {/* Delete targets the CURRENT combination's entry — a nearest
            stand-in belongs to another combination and has none to delete. */}
        {owned ? (
          <button type="button" className="ga-btn ga-btn-sm" style={{ marginInlineStart: 12 }} disabled={pending}
            onClick={() => ask({ title: t('Delete 3D model'), run: remove,
              message: t('The stored 3D model of this outfit is deleted for good. Making it again costs hub jobs.') })}>
            {t('Delete')}
          </button>
        ) : null}
      </div>
        {/* Face cleanup, face retexture and the rig act on the model with
          the retained source: off the pipeline this outfit's model, on it
          the base body — whose actions live in the Base body tab. */}
      {pipeline ? (
        <div className="ga-face-actions-row">
          <span className="ga-hint">{t('Face cleanup, face retexture, re-rig and collision capsules act on the base body.')}</span>
          {onOpenBaseBody ? (
            <button type="button" className="ga-btn ga-btn-sm" onClick={onOpenBaseBody}>{t('Open Base body tab')}</button>
          ) : null}
        </div>
      ) : (
        <ModelFaceActions character={character} st={st} face={model ?? null}
          signature={model?.signature || st.signature || ''} cleanup={st.face_cleanup}
          hasModel={!!model} canRerig={canRerig}
          rerigBlocked={t('No retained unrigged mesh source. Generate a new model to enable re-rigging.')}
          onReload={load} onStarted={startPoll} />
      )}
      <div aria-live="polite">
        {analysisResults.map((result, index) => <div key={index} className="ga-hint" role="status"
          style={result.error ? { color: 'var(--ga-warn, #c77d0a)' } : undefined}>{result.message}</div>)}
      </div>
    </div>
  )

  // The Advanced sub-tab: the rare actions.
  const advancedPart = (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', }}>
          {/* A gateway mesh job is an img2mesh result — the pipeline builds
              its outfit models from the base body instead. */}
          {!pipeline ? (
          <button
            type="button"
            className={`ga-btn ga-btn-sm${jobOpen ? ' ga-btn-primary' : ''}`}
            disabled={pending}
            aria-expanded={jobOpen}
            onClick={() => setJobOpen((v) => !v)}
            title={t('Collects a mesh job that finished on the gateway after the generation here gave up waiting — by the job id from the log.')}
          >
            {t('Fetch by job ID…')}
          </button>
          ) : null}
          {/* Pre-warm the whole wardrobe: one T-pose render + mesh per saved
              outfit, without dressing the character. */}
          <button
            type="button"
            className="ga-btn ga-btn-sm"
            onClick={() => setBatchOpen(true)}
            title={pipeline
              ? t('Dresses the base body views and builds the outfit model for every saved outfit — the character keeps wearing what it wears.')
              : t('Renders the pose reference and the mesh for every saved outfit — the character keeps wearing what it wears.')}
          >
            ⚙ {t('All outfits…')}
          </button>
          {st.extension_groups?.length ? (
          <button type="button" className="ga-btn ga-btn-sm" disabled={pending || !canMeasure}
            onClick={queueExtensions}>{t('Rebuild extension bones for all models')}</button>
          ) : null}
        </div>
      {jobOpen && !pipeline ? (
        <div className="ga-form" style={{ gap: 6 }}>
          <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
            <input
              className="ga-input"
              style={{ flex: '1 1 12rem', minWidth: 0 }}
              value={jobId}
              placeholder={t('Job ID, e.g. 466a4e41b73d')}
              aria-label={t('Job ID')}
              disabled={pending}
              onChange={(e) => {
                setJobId(e.target.value)
                setJobErrors([])
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter') fetchJob(false)
              }}
            />
            <button
              type="button"
              className="ga-btn ga-btn-sm ga-btn-primary"
              disabled={pending || !jobId.trim()}
              onClick={() => fetchJob(false)}
            >
              {t('Fetch')}
            </button>
          </div>
          <div className="ga-hint">
            {t('Stored as the model of the outfit worn right now, replacing the current one. A job that is still running changes nothing — try again once it is done.')}
          </div>
          <div className="ga-hint">
            {t('A valid unrigged delivery is retained as the static current mesh. Use Re-rig from mesh afterwards; no Store anyway override is needed.')}
          </div>
          {jobErrors.length ? (
            <div className="ga-hint" style={{ color: 'var(--ga-warn, #c77d0a)' }}>
              {`${t('The delivered model fails the check')}: ${jobErrors.join(' · ')}`}
              {' '}
              <button
                type="button"
                className="ga-btn ga-btn-sm"
                disabled={pending}
                onClick={() => fetchJob(true)}
              >
                {t('Store anyway')}
              </button>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  )

  return (
    <div className="ga-form ga-model3d-tab">
      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        <StepLight light={head.light} />
        <strong style={{ color: LIGHT_COLOR[head.light] }}>{head.words}</strong>
        {pipeline ? (
          // The Figure tab's Build (Ruling A13b) — same plan, same job count, no cascade of its own.
          <FigureBuildButton character={character} primary onStarted={() => startPoll()} />
        ) : (
          <>
            <button type="button" className="ga-btn ga-btn-sm ga-btn-primary" disabled={pending || !st.has_input}
              onClick={openDialog}
              title={!st.has_input ? t('No pose render for the current outfit — generate it first')
                : t('The next dialog picks the mesh backend and shows its cost')}>
              {pending ? t('Generating…') : owned ? t('Regenerate…') : t('Generate…')}
            </button>
            <button type="button" className="ga-btn ga-btn-sm" disabled={pending} onClick={() => fileRef.current?.click()}>
              {owned ? t('Upload (replace)') : t('Upload GLB/FBX')}
            </button>
          </>
        )}
      </div>
      {pipeline ? <BuildProblemNote character={character} onStarted={() => startPoll()} /> : null}
      {fallbackBanner}
      {model ? (
        <>
          <div ref={previewRef} className="ga-model3d-fit">
          <Model3DViewer
            sideToolbar={!!asideTools}
            subject="figure"
            height={500}
            freshness={model.freshness}
            builtAt={model.created_at}
            motion={rigless ? undefined : previewMotion}
            strandHair={strandKey && !rigless ? strandHair : undefined}
            strandNote={strandNote}
            motionToolbar={asideTools}
            url={viewerUrl}
            format={model.format || 'fbx'}
            clipUrl={mixamo ? panel?.playUrl || '' : ''}
            embeddedTakes={model.rig === 'generic'}
            clipLoops={model.clips}
            textureUrl={model.texture_url ? `${model.texture_url}?v=${bust}` : ''}
            collision={viewerCollision}
            showCollision={!!collisionPreview}
            footPose={model.foot_pose ?? null}
            viewControl={statePreviewHere ? (
              // Off the pipeline: the preview state, small on the preview itself (user 2026-12-08).
              <ViewerSelect label={t('Preview state')} value={previewState} disabled={rigless}
                options={[{ value: '', label: t('Current (live)') }, { value: 'none', label: t('None') },
                  ...previewFilters.map(row => ({ value: row.id, label: row.label || row.id }))]}
                onChange={setPreviewState} />
            ) : undefined}
          />
          </div>
          {/* The viewer's own controls: which mesh it shows (the preview state sits on the preview, viewControl). */}
          <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', alignItems: 'center' }}>
          {canMeasure && model.format === 'glb' && !rigless ? (
            <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
              <span className="ga-hint" style={{ whiteSpace: 'nowrap' }}>{t('Showing')}</span>
              <button
                type="button"
                className={`ga-btn ga-btn-sm${viewTier === 'full' ? ' ga-btn-primary' : ''}`}
                aria-pressed={viewTier === 'full'}
                onClick={() => setViewTier('full')}
              >
                {t('Full')}
                {measured?.tris ? ` · ${measured.tris.toLocaleString()}` : ''}
              </button>
              <button
                type="button"
                className={`ga-btn ga-btn-sm${viewTier === 'low' ? ' ga-btn-primary' : ''}`}
                aria-pressed={viewTier === 'low'}
                onClick={() => setViewTier('low')}
              >
                {t('Distance')}
                {model.low_tris ? ` · ${model.low_tris.toLocaleString()}` : ''}
              </button>
              {!hasLow ? (
                <span className="ga-hint">
                  {t('none built yet — asking for it starts the build, reload in a moment')}
                </span>
              ) : null}
            </div>
          ) : null}
          </div>
          {/* A pose an active (or previewed) state names that clothing holds back (motion.held) — on and off the
              base-body pipeline, live or previewed. */}
          {Object.entries(st.motion?.held ?? {}).map(([group, held]) => (
            <div key={group} className="ga-hint" role="status">
              {held.by.length
                ? t('Pose "{pose}" not applied: {group} is covered by {pieces}')
                  .replace('{pose}', held.pose).replace('{group}', group)
                  .replace('{pieces}', held.by.map(id => st.held_item_names?.[id] ?? id).join(', '))
                : t('Pose "{pose}" not applied: {group} is covered (outfit text)')
                  .replace('{pose}', held.pose).replace('{group}', group)}
            </div>
          ))}
          {/* Only a Mixamo skeleton can play the shared clips. */}
          {rigless ? (
            <div className="ga-hint" role="status" style={model.rig_error ? { color: 'var(--ga-warn, #c77d0a)' } : undefined}>
              {st.pending
                ? t('Mesh retained — rigging is running. Showing the new mesh statically.')
                : model.rig_error
                  ? `${t('Mesh retained — rigging failed. Showing the new mesh statically.')}: ${model.rig_error}`
                  : t('Mesh retained — no rig yet. Use Re-rig from mesh to animate it.')}
            </div>
          ) : !mixamo ? (
            <div className="ga-hint">
              {t('Generic rig (no standard skeleton) — Mixamo clips will not drive this model.')}
            </div>
          ) : null}
          {model.stale_base ? (
            <div className="ga-hint" role="status" style={{ color: 'var(--ga-warn, #c77d0a)' }}>
              {staleModelText(model.stale_reason, t)}
            </div>
          ) : null}
          {model.match === 'nearest' && !fallback ? (
            <div className="ga-hint">
              {t('No model for the current outfit yet — showing the stored model with the most similar outfit combination until one is generated.')}
            </div>
          ) : null}
        </>
      ) : (
        <div className="ga-hint" style={{ height: 200, display: 'flex', alignItems: 'center', justifyContent: 'center',
          border: '1px solid var(--border, #30363d)', borderRadius: 6, padding: 12, textAlign: 'center' }}>
          {pending
            ? t('Generating the 3D model — this takes a few minutes.')
            : pipeline
              ? t('No 3D model for this outfit yet — the Figure tab’s Build makes it from the base body.')
              : t('No 3D model for this outfit yet — upload one or generate it from the pose render.')}
        </div>
      )}
      {/* The details sit in the panel beside (Model3DDetails); inline only if this tab has no such panel. */}
      {targets ? createPortal(stepsPart, targets.steps) : stepsPart}
      {targets ? createPortal(modelPart, targets.model) : modelPart}
      {targets ? createPortal(advancedPart, targets.advanced) : advancedPart}
      <input
        ref={fileRef}
        type="file"
        accept=".glb,.fbx"
        style={{ display: 'none' }}
        onChange={(e) => {
          const f = e.target.files?.[0]
          if (f) pickFile(f)
          e.target.value = ''
        }}
      />
      {/* Second step of the FBX case: its basecolor PNG. */}
      <input
        ref={texRef}
        type="file"
        accept="image/png,image/jpeg"
        style={{ display: 'none' }}
        onChange={(e) => {
          const tex = e.target.files?.[0] || null
          if (pendingFbx) uploadFiles(pendingFbx, tex)
          e.target.value = ''
        }}
      />

      <MeshBackendDialog
        open={dialogOpen}
        title={model ? t('Regenerate') : t('Generate 3D model')}
        backends={st.backends || []}
        defaultBackend={
          st.default || ((st.backends || []).length === 1 ? (st.backends || [])[0].name : '')
        }
        onGenerate={(backend, opts) => generate(!!model, backend, opts)}
        onClose={() => setDialogOpen(false)}
      />

      <OutfitBatchDialog
        open={batchOpen}
        character={character}
        onClose={() => setBatchOpen(false)}
        onDone={load}
      />
      {confirmDialog}
    </div>
  )
}
