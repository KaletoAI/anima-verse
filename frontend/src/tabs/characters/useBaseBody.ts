/**
 * useBaseBody — the character's plain (base) body as the `plain_body` of
 * `GET /characters/{name}/figure?plain=1` (and, as `figure`, the rest of that answer) reports it
 * (`app/core/base_body.py::base_info` + the model extras, app/routes/figure.py
 * `_plain_body`), polled while anything of it
 * runs: a base view render, the base model, or the current outfit's model on
 * the pipeline. Same poll pattern as FieldModelRefs: one load, then a 3 s
 * tick while active (no give-up — a render may wait minutes in the queue;
 * after ~2 min the tick slows down), stopped on unmount / character switch.
 */
import type { BodyShapeInfo } from './bodyShapeModel'
import type { BasePostprocessInfo } from './ViewPostprocessPanel'
import type { ChannelDeclaration, ChannelOverrides, TeethOptions } from './collisionChannelsModel'
import { useCallback, useEffect, useRef, useState } from 'react'
import { apiGet } from '../../lib/api'
import type { ImageTileMeta } from './RefImage'
import type { FacingPair, FacingTile } from './viewFacingModel'
import type { Freshness } from './FreshnessBadge'
import type { ModelStep } from './ModelSteps'
import type { CollisionPayload, ExtensionRigDeclaration, SecondaryMotionPayload } from '@anima/scene-render'
import type { ExtensionRigResult } from './FieldModel3D'
import type { FaceCleanupState, FaceFields } from './ModelFaceActions'
import type { FigurePayload, ModelStaleReason } from './figureModel'
import type { BaseRunAll, MeshRepairState, PreviewStateChoice, TipSmoothingState } from './baseBodyModel'
import { pollGoesOn } from '../../lib/guardedPoll'

export const BASE_VIEWS = ['front', 'back', 'left', 'right'] as const
export type BaseView = typeof BASE_VIEWS[number]

/** Per-view render state (system-time stamps). */
export interface BaseViewStatus {
  running: boolean
  started_at?: string | null
  failed: boolean
  error?: string | null
  failed_at?: string | null
  /** A caveat on a view that was stored anyway (the front's hand check). */
  warning?: string | null
}

/** Base model of the CURRENT base signature. */
export interface BaseModelInfo {
  signature: string
  url: string | null
  created_at: string | null
  /** running · failed (run error, or the rig failed on a static mesh) ·
   *  unrigged (static checkpoint without a run) · ready */
  status: 'running' | 'failed' | 'unrigged' | 'ready'
  error: string
  /** Why the new mesh of a refresh has no rig while this body stays in use; '' = none waits */
  pending_error?: string
  /** What was done to the stored model, step by step (server,
   *  app/core/model_overview.py) — absent while none is stored. */
  steps?: ModelStep[]
  /** Built from the base views stored now? */
  freshness?: Freshness | null
  /** The base body's capsule set — the one every outfit model inherits
   *  (figure.py `_plain_body_extras`, `collision.ensure`). */
  collision?: CollisionPayload | null
}

/** The base model's face fields (`model3d.face_info`), merged into `model`. */
export type BaseModelWithFace = BaseModelInfo & FaceFields

/** The current outfit's model on the pipeline. */
export interface BaseOutfitInfo {
  signature: string
  /** stale = built on an older base body (or without the base body, for
   *  another body detail, as another figure or on an older body shape). */
  status: 'running' | 'failed' | 'stale' | 'ready' | 'missing'
  error: string
  /** Why a stale model is stale; null unless status is stale. */
  stale_reason: ModelStaleReason | null
  /** Warnings of the stored model: dressed views left out because the
   *  edit turned the figure around, own-mesh pieces left in the body texture
   *  of a model built before A224 (server English text). */
  warnings: string[]
  url: string | null
}

/** One side of a pair tip group (`extension_tip.tip_panels`); every
 *  position/direction is in the model's own glTF frame, metres. */
export interface ExtensionTipSide {
  side: 'left' | 'right'
  /** Where the tip goes without an offset: the colour marker or the
   *  geometry crest. */
  suggested: [number, number, number]
  /** The built tip (stub base), null while the group was not built. */
  tip: [number, number, number] | null
  /** Surface tangents at the suggestion: up, and away from the midline. */
  tangent_up: [number, number, number]
  tangent_out: [number, number, number]
  /** [up, out] mm the built tip was moved by. */
  offset_mm: [number, number]
}

export interface ExtensionTipDisc {
  enabled: boolean
  color: string
  diameter_mm: number
  soft_mm: number
}

export interface ExtensionTipOverride {
  offsets: Array<{ up: number; out: number }>
  mirror: boolean
  disc: ExtensionTipDisc
}

/** A pair tip extension group of the base model (`extension_tips`). */
export interface ExtensionTipPanelInfo {
  id: string
  /** The group's declared label, else its id. */
  label: string
  /** This model's own switch (extension_rig_models[sig][group].enabled,
   *  the 3D tab's Enabled box). */
  enabled: boolean
  /** Whether the build uses the group — false also when its source group is off. */
  active: boolean
  status: string
  reason: string
  tip_source: 'colour' | 'geometry' | null
  sides: Array<ExtensionTipSide | null>
  /** The stored override (null = none). */
  override: ExtensionTipOverride | null
  /** The last build's disc result. */
  disc: { status: string; reason: string; pixels: number } | null
  limits: { offset_max_mm: number; diameter_mm: [number, number]; soft_max_mm: number
    disc_defaults: ExtensionTipDisc }
  /** A Rebuild of this model runs now. */
  running: boolean
  /** The saved settings are not built yet (Task UI2: Save stores them, Rebuild or Run all builds them). */
  due?: boolean
  /** The last Apply's error ('' when it succeeded). */
  error: string
  /** The group's light (Ruling A53: in its tip panel, no longer in the Extension bones box). */
  light?: ExtensionGroupLight | null
  /** The motion values the group declares (e.g. `length`, `girth`), edited in the panel. */
  controls?: string[]
  /** When the model's extension rig was last built (null: never applied). */
  built_at?: string | null
}

/** The base front's skin detail step (`base_skin.info`). */
export interface BaseSkinInfo {
  /** Whether the step applies to the stored front (Ruling A92: the world switch on AND the front not made from the
   *  full-body reference) — it drives "Run skin step". */
  enabled: boolean
  /** The world switch `base_body.skin_detail_step` (Ruling A92). */
  world_enabled?: boolean
  /** Why the step does not apply to this front ("" when it does or the switch is off). */
  note?: string
  /** The stored neutral front the step started from (null = none). */
  neutral_url: string | null
  neutral_meta?: ImageTileMeta | null
  /** The front sidecar's `skin_step` record (null = none). */
  step: { applied?: boolean; outcome?: string; error?: string | null; reason?: string | null; at?: string } | null
}

/** The extension bones of the base model (Ruling A45): what the "Extension bones" box and the viewer show. */
export interface BaseExtensionState {
  /** The groups the base model carries. */
  groups: ExtensionRigDeclaration[]
  /** Its extension rig record (with the distance mesh's under `per_tier.low`). */
  result: ExtensionRigResult
  /** The stored tiers (`full`, and `low` once the distance mesh is built). */
  tiers: string[]
  low_tris?: number | null
  /** The motion payload without the worn clothing and states — the base body is shown bare. */
  motion?: SecondaryMotionPayload
  /** The saved switches differ from the ones the rig was built with. */
  due: boolean
  /** Why it is due: `groups` — the groups themselves changed since the build (Ruling A49); `settings` — a saved
   *  setting; '' — not due. */
  due_reason?: 'groups' | 'settings' | ''
  /** One traffic light per group (Ruling A49): a group whose build found nothing never reads as simply active. */
  lights?: Record<string, ExtensionGroupLight>
  /** The background rebuild of the extension bones runs on this model. */
  running: boolean
  /** The groups the Extension bones box lists: those without a tip panel (Ruling A53). */
  box_groups?: string[]
  /** The states the viewer's state preview offers (Ruling A66): those whose bone pose moves one of the groups. */
  states?: PreviewStateChoice[]
}

/** A group's light in the Extension bones box (`model3d.extension_group_lights`): English state and reason
 *  (translated by the client), `detail` = the build record's own reason (shown as is). */
export interface ExtensionGroupLight {
  light: 'green' | 'yellow' | 'red' | 'grey'
  state: string
  reason: string
  detail: string
}

export interface BaseBodyInfo {
  pipeline: boolean
  humanoid: boolean
  /** Where the body comes from, picture or sliders, with the slider values (`body_shape.info`; null: no humanoid). */
  body_shape?: BodyShapeInfo | null
  signature: string
  images: Partial<Record<BaseView, string | null>>
  /** Per stored view: model, creation time and freshness for the image tile. */
  image_meta?: Partial<Record<BaseView, (ImageTileMeta & {
    /** A side view's facing and what its Mirror makes due (Ruling A91, `base_body._facing_tile`). */
    facing?: FacingTile | null
  }) | null>>
  /** Both side views facing the same edge (Ruling A91, `view_facing.pair_state`). */
  facing_pair?: FacingPair | null
  status: Partial<Record<BaseView, BaseViewStatus>>
  model: BaseModelWithFace | null
  outfit: BaseOutfitInfo | null
  /** The face cleanup of the base source (`model3d.face_cleanup_state`). */
  face_cleanup?: FaceCleanupState | null
  /** The stored collision region scales (`model3d_opts.collision_scales`). */
  collision_scales?: Record<string, number>
  /** The stored per-channel overrides (`model3d_opts.collision_channels`; the Channels panel). */
  collision_channels?: ChannelOverrides
  /** The mouth's teeth options, complete (`model3d_opts.mouth_teeth`, Ruling A206; the Channels panel's mouth tab). */
  mouth_teeth?: TeethOptions
  /** Every declared channel with its placement on the base model or the plain reason there is none
   *  (`collision_channels.declarations_info`; without a base model each reads "No base model yet"). */
  channel_declarations?: ChannelDeclaration[]
  /** The base model's pair tip groups (figure.py `_plain_body_extras`). */
  extension_tips?: ExtensionTipPanelInfo[]
  /** The base mesh repair (`model3d.mesh_repair_state`; null without a stored humanoid base model). */
  mesh_repair?: MeshRepairState | null
  /** The tip smoothing (`extension_tip.tip_smoothing_state`, Ruling A43; null = no switched-on tip part — no row). */
  tip_smoothing?: TipSmoothingState | null
  /** The base model's extension bones (`model3d.model_extension_state`, Ruling A45; null without a stored model). */
  extension?: BaseExtensionState | null
  /** The front's skin detail step (null for a non-humanoid). */
  skin?: BaseSkinInfo | null
  /** Ruling A146: the reference post-process operations a package supplies (null = none). */
  postprocess?: BasePostprocessInfo | null
  /** What the front is made from (Ruling A74b, `base_body._front_reference_info`; null for a non-humanoid). */
  front_reference?: BaseFrontReference | null
  /** The Base body tab's "Run all" plan (`figure_build.base_run_all`). */
  run_all?: BaseRunAll | null
  /** What of the character's 3D work runs now (`figure_build.base_activity`, Ruling A55): `base` names base-body
   *  work in flight (a Build at a base step, Run all, a view, the base model, …), `other` is the server's neutral
   *  line while only an outfit model or garment is built — it never touches the base body's status. */
  activity?: BaseActivity | null
  now?: string
}

/** `plain_body.front_reference` (Ruling A74b): the front is an edit of the profile image (`method` "reference",
 *  `url` the picture) or made from text without one (`note` says so); `current` false = the stored front was made
 *  from something else (`reason`) — only Regenerate / Run all re-renders it. */
export interface BaseFrontReference {
  method: 'reference' | 'text'
  /** Ruling A87: "full_body" — the picture is the full-body reference; "" — the profile image. */
  source?: string
  image: string
  url: string
  current: boolean
  reason: string
  note: string
}

/** `plain_body.activity` (Ruling A55). */
export interface BaseActivity { base: string; other: string }

const POLL_MS = 3000
const POLL_SLOW_MS = 15000
const POLL_SLOW_AFTER = 40

export const viewsRunning = (d: BaseBodyInfo | null | undefined) =>
  BASE_VIEWS.some((v) => !!d?.status?.[v]?.running)

/** A 3D run of this character (base model or outfit model) — they share one
 *  per-character guard on the server, so either blocks both buttons. */
export const modelRunning = (d: BaseBodyInfo | null | undefined) =>
  d?.model?.status === 'running' || d?.outfit?.status === 'running'

/** A tip Apply or the Extension bones box's Rebuild (extension rebuild of the base model) runs. */
export const tipsRunning = (d: BaseBodyInfo | null | undefined) =>
  !!d?.extension_tips?.some((group) => group.running) || !!d?.extension?.running

const isActive = (d: BaseBodyInfo | null | undefined) =>
  viewsRunning(d) || modelRunning(d) || !!d?.face_cleanup?.running || tipsRunning(d) || !!d?.run_all?.running
  || !!d?.mesh_repair?.running || !!d?.activity?.base || !!d?.activity?.other

export function useBaseBody(character: string) {
  const enc = encodeURIComponent(character)
  const [info, setInfo] = useState<BaseBodyInfo | null>(null)
  /** The rest of the same answer: the figure's own payload (the single actions' costs `body.plain.jobs`,
   *  "Build automatically", a running Build). */
  const [figure, setFigure] = useState<FigurePayload | null>(null)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  // Poll generation: a tick of a stopped/restarted chain drops its result.
  const pollIdRef = useRef(0)

  const stopPoll = useCallback(() => {
    pollIdRef.current += 1
    if (timerRef.current) clearTimeout(timerRef.current)
    timerRef.current = null
  }, [])

  const startPoll = useCallback(
    (delayMs = 0) => {
      stopPoll()
      const id = pollIdRef.current
      let n = 0
      const tick = async () => {
        timerRef.current = null
        // No answer (null): what is shown stays, and the poll goes on.
        const answer = await apiGet<FigurePayload & { plain_body?: BaseBodyInfo }>(`/characters/${enc}/figure?plain=1`)
          .catch(() => null)
        if (pollIdRef.current !== id) return
        if (answer) {
          setInfo(answer.plain_body ?? null)
          setFigure(answer)
        }
        if (!pollGoesOn(answer, (a) => isActive(a.plain_body))) return
        n += 1
        timerRef.current = setTimeout(tick, n >= POLL_SLOW_AFTER ? POLL_SLOW_MS : POLL_MS)
      }
      timerRef.current = setTimeout(tick, delayMs)
    },
    [enc, stopPoll],
  )

  useEffect(() => {
    setInfo(null)
    setFigure(null)
    if (!character) return stopPoll
    startPoll()
    return stopPoll
  }, [character, startPoll, stopPoll])

  return { info, figure, setInfo, startPoll }
}
