/**
 * THE PER-FIGURE RUNTIME (Ruling A110, spec
 * `docs/superpowers/specs/2026-11-16-poses-tab-redesign-design.md` § 4): the
 * part of a figure's frame that the 3D client and the Game-Admin preview run
 * identically. Extracted from the `Figure` of the former browser 3D scene
 * (deleted in plan E3), which wrapped it with its mixer, bridges, travel,
 * lift, height, first person and LOD; the native client ports the same rules
 * (`native/Figures/Figure.cs`); the admin preview drives a bare mixer around
 * this runtime.
 *
 * What it owns (per figure, created from the instance the owner shows):
 *  - the secondary motion (`createSecondaryMotion`), with the extension-tip
 *    collision (`setCollision`) and the motion payload re-configured by `rev`
 *    (hair chains dropped while the strands run, `withoutHairGroups`);
 *  - the GPU garment push (`createGarmentCollision`, per-figure material clones);
 *  - the pose shapes of draped template garments (`bindPoseShapes`, Ruling A141), set in `poseStep`;
 *  - the cloth motion of the pieces with `extras.garment.cloth` (`bindClothMotion`, full tier only), stepped at the
 *    end of phase B on the final pose (the native client's `ClothMotionModifier`);
 *  - the per-strand hair (`createStrandHair` on the record `loadStrandRecord`
 *    hands in; `prepareStrandHair` / `setStrandHair`);
 *  - the partner binding: own capsules (`bindCollision`) and channels
 *    (`bindChannels`) as OTHER figures read them, bound lazily on the instance
 *    shown now (`frameFigure`, `partnerSnapshot`);
 *  - the channel openings around what occupies its channels
 *    (`bindChannelOpening`, `applyChannelOpenings`), and per occupant the
 *    CHANNEL READOUT of that frame — how far the entering part is in, how much
 *    it stretches the channel (`channelReadout.ts`; `channelReadouts()`,
 *    `inspect().readouts`).
 *
 * THE TWO-PHASE FRAME (cross-person collision spec Part 1, `partnerFrame.ts`,
 * `frameLoop.ts`): the owner poses the figure (phase A — mixer, placement, foot
 * fixes) and then calls `poseStep`, which records what phase B needs and
 * configures the motion (it solves nothing). After EVERY figure posed,
 * `runFigureFrame` plans partners, snapshots them once and calls
 * `updateSecondary` (phase B: strands, then secondary motion) per figure.
 * Secondary motion never runs inside phase A.
 *
 * `three` is a parameter, never an import (package rule).
 */
import type { Object3D, Vector3 } from 'three'
import { POINT_TARGET_OPS, TARGET_BONE_NAMES, targetFrames, type TargetBones, type TargetFrame } from './contactTarget'
import { bodyFrameOf, rootTurnOf, type BendFrame, type RootAngle } from './chainBend'
import { normBoneName } from './clipRetarget'
import { createSecondaryMotion, withoutHairGroups } from './secondaryMotion'
import type { SecondaryMotion, SecondaryMotionPayload } from './secondaryMotion'
import { createGarmentCollision } from './garmentCollision'
import type { GarmentCollision } from './garmentCollision'
import { bindPoseShapes } from './poseShapes'
import { bindClothMotion } from './clothBinding'
import type { ClothBinding } from './clothBinding'
import { bindMouthOpen, mouthOpenFor, mouthPassHeight } from './mouthOpen'
import type { MouthOpen } from './mouthOpen'
import { MOUTH_CHANNEL_ID } from './contactTarget'
import type { PoseShapes } from './poseShapes'
import { createStrandHair } from './hairSim'
import type { StrandHair } from './hairSim'
import { STRAND_LIMITS } from './hairSimMath'
import type { HairStrandRecord } from './hairSimMath'
import { bindCollision, COLLISION_VERSION } from './collision'
import type { CapsuleNow, CollisionBinding, CollisionPayload } from './collision'
import { bindChannels } from './channels'
import { bindChannelOpening, createOpeningGeometries } from './channelOpening'
import type { ChannelOpeningBinding, OpeningSegment } from './channelOpening'
import { channelReadout } from './channelReadout'
import type { ChannelReadout } from './channelReadout'
import type { ChannelOccupant } from './frameLoop'
import { bodySphere, consumerPartnerCapsules, reachSphere, snapshotPartner } from './partnerContact'
import type { PartnerSnapshot, Sphere } from './partnerContact'
import type { FrameFigure } from './partnerFrame'

type Three = typeof import('three')

export interface FigureRuntimeOptions {
  /** The figure's root (the owner places and turns it); its first child is the instance shown. */
  root: Object3D
  /** The shared model template the instance was cloned from (rest data for the secondary motion). */
  template?: Object3D
  /** The motion payload NOW — read every `poseStep`, a new `rev` reconfigures. */
  motion: () => SecondaryMotionPayload | undefined
  /** The body's collision payload (capsules, channels); null = none. */
  collision: CollisionPayload | null | undefined
  /** The tier the model was loaded at: only `full` runs strands; `low` steps the motion as far. */
  tier: 'full' | 'low'
  /** A sphere about the root holding the bound body in its bind pose (metres) — the frame plan's prefilter. */
  bindRadius: number
  /** The model the instance came from has been retired (a swap is in progress): bind nothing new. */
  retired?: () => boolean
  /** Whether the cloth pieces move as cloth now (read every phase B; default OFF — a caller opts in, as the game's
   *  "Cloth physics" does). Only the full tier simulates. */
  clothMotion?: () => boolean
}

/** One of this figure's channels as the last opening pass left it: `radius` = the largest occupying segment's
 *  radius × its chain's weight (metres; the surface opens to it plus `OPENING_MARGIN_M`), `applied` = recomputed
 *  this frame (the budget may defer it), `maxPush` = the largest vertex push of the last apply (metres). */
export interface OpeningInspection { channel: string; radius: number;
  /** The channel radius the occupants grew it to (Ruling A161; the declared R when none is thicker). */ channelR: number; segments: number; applied: boolean; maxPush: number }

/** `FigureRuntime.inspect()` — see there. Capsules/channels in world space. */
export interface FigureInspection {
  capsules: { id: string; region: string; now: CapsuleNow }[]
  channels: { id: string; o: [number, number, number]; u: [number, number, number]; r: number; depth: number;
    funnel: number; coneDeg: number; accepts: string[]; suppress: string[] }[]
  /** Ruling A126: this figure's chains with an op, engaged or not (`SecondaryMotion.opChains`), world segments. */
  chains: { op: string; segments: { a: [number, number, number]; b: [number, number, number]; r: number }[]
    /** Ruling A145: the chain's raised (straightening) fraction 0 … 1 — what picks its bend limits. */
    raised: number }[]
  /** This figure's chains engaged in a PARTNER's channel: weight w and the chain's largest segment radius (metres). */
  engaged: { partner: string; channel: string; w: number; radius: number }[]
  openings: OpeningInspection[]
  /** Ruling A203: how far the mouth is open now (0..1); null = this body carries no `mouth_open`. */
  mouthOpen: number | null
  /** The channel readouts of THIS figure's channels after the last opening pass: one per entering chain
   *  (`channelReadout.ts`). `receiver` is '' — the runtime does not know the name its owner gives it. */
  readouts: ChannelReadout[]
  /** Ruling A139: the point contact targets this figure's bones resolve now (hands, the head stand-in), world. */
  targets: TargetFrame[]
}

/** The phase-B outputs of one figure the frame loop reads (`frameLoop.ts`). */
export type ChannelOccupants = ReturnType<SecondaryMotion['channelOccupants']>

export class FigureRuntime {
  readonly secondary: SecondaryMotion
  private readonly three: Three
  private readonly root: Object3D
  private readonly motionNow: () => SecondaryMotionPayload | undefined
  private readonly collisionPayload: CollisionPayload | null
  private readonly retired: () => boolean
  readonly tier: 'full' | 'low'
  readonly bindRadius: number
  private garmentCollision: GarmentCollision | null
  /** Ruling A141: the template garments' pose shapes (null = none on this instance). */
  readonly poseShapes: PoseShapes | null
  private secondaryRev?: string
  private secondaryTime = performance.now()
  private readonly secondaryPosition: Vector3
  private readonly secondaryNextPosition: Vector3
  private readonly frameScratch: Vector3
  private secondaryPlaced = false
  private readonly secondaryFar: boolean
  /** Phase A's record for phase B (null = nothing posed since the last phase B; several phase A calls add up). */
  private pendingSecondary: { realDelta: number; frozen: boolean; far: boolean } | null = null
  private disposed = false
  /** Ruling A158: the running clip's direct root angle of the attached part (null = none). */
  private rootAngle: RootAngle | null = null

  /** Hands the strand record (undefined = still loading, null = none). Set by the owner after construction. */
  loadStrandRecord?: () => HairStrandRecord | null | undefined
  private strand: StrandHair | null = null
  private strandRefused = false
  private strandOn = false
  /** A first-person body hides its hair: strands stay off while set. */
  private strandBlocked = false

  private partnerBinding: CollisionBinding | null = null
  private partnerBoundOn: Object3D | null = null
  private partnerRefused = false
  private partnerChannels: ReturnType<typeof bindChannels> = null
  private openings = new Map<string, ChannelOpeningBinding | null>()
  /** One geometry clone per body mesh, shared by all of `openings` (two open channels on one mesh). */
  private readonly openingGeometries = createOpeningGeometries()
  private openingsOn: Object3D | null = null
  /** What the last opening pass put on each of this figure's channels (`inspect`): per occupied channel. */
  private openingState = new Map<string, OpeningInspection>()
  /** The channel readouts of the last opening pass (`channelReadouts`). */
  private readouts: ChannelReadout[] = []
  /** Ruling A203: the open mouth of the instance shown now (null = its body carries none). */
  private mouth: { on: Object3D | null; open: MouthOpen | null } = { on: null, open: null }
  private mouthManual = 0
  private strandPartners = false
  private gpuPartners = false
  private readonly clothWanted: () => boolean
  /** The cloth binding of the instance `clothOn` (undefined = not bound yet, null = it has no cloth piece). */
  private cloth: ClothBinding | null | undefined
  private clothOn: Object3D | null = null
  private clothShown = false

  constructor(three: Three, opts: FigureRuntimeOptions) {
    this.three = three
    this.root = opts.root
    this.motionNow = opts.motion
    this.collisionPayload = opts.collision ?? null
    this.retired = opts.retired ?? (() => false)
    this.tier = opts.tier
    this.bindRadius = opts.bindRadius
    this.secondaryPosition = new three.Vector3()
    this.secondaryNextPosition = new three.Vector3()
    this.frameScratch = new three.Vector3()
    const motion = this.motionNow()
    this.secondary = createSecondaryMotion(three, this.root, motion, opts.template)
    // Extension-bone tips kept outside the same capsules (CPU, a few tips); inert without a driven link.
    this.secondary.setCollision(opts.collision ?? undefined)
    this.secondaryRev = motion?.rev
    // Garments pushed out of the body's capsules on the GPU. Null (inert) without a garment or capsules.
    // The patched materials are clones owned by THIS runtime; `dispose` frees them.
    const inst = this.instance
    this.garmentCollision = inst ? createGarmentCollision(three, inst, opts.collision) : null
    this.poseShapes = inst ? bindPoseShapes(three, inst) : null
    this.secondaryFar = opts.tier === 'low'
    this.clothWanted = opts.clothMotion ?? (() => false)
  }

  /** The instance shown now (the root's first child). */
  private get instance(): Object3D | null {
    return this.root.children[0] ?? null
  }

  /** Explicit placement reset: the motion starts from the current pose. */
  reset(): void {
    this.secondary.reset()
    this.cloth?.reset()
    this.secondaryPlaced = false
    this.secondaryTime = performance.now()
  }

  /** END OF PHASE A: the pose is final. Configures the motion (a new `rev`, strands on/off), resets it on a root
   *  jump > 2 m, and records the real time for phase B. `realDelta` defaults to the wall clock since the last call. */
  poseStep(options: { frozen?: boolean; far?: boolean; realDelta?: number } = {}): void {
    const now = performance.now()
    // The pose is final: the draped garments take their pose shapes (morphs apply before skinning).
    this.poseShapes?.update()
    const realDelta = options.realDelta ?? (now - this.secondaryTime) / 1000
    this.secondaryTime = now
    // A figure whose hair runs per strand solves no hair chain.
    const base = this.motionNow()
    const motion = this.strandOn ? withoutHairGroups(base) : base
    if (this.secondaryRev !== motion?.rev) {
      this.secondary.configure(motion)
      this.secondaryRev = motion?.rev
    }
    const position = this.root.getWorldPosition(this.secondaryNextPosition)
    // Safety net for owners that replace placement directly: >2 m is a jump.
    if (this.secondaryPlaced && position.distanceTo(this.secondaryPosition) > 2) this.secondary.reset()
    this.secondaryPosition.copy(position)
    this.secondaryPlaced = true
    const pending = this.pendingSecondary
    this.pendingSecondary = {
      realDelta: (pending?.realDelta ?? 0) + realDelta,
      frozen: !!options.frozen,
      far: options.far ?? this.secondaryFar,
    }
  }

  /** PHASE B: the strand hair and the secondary motion on this frame's final pose, against `partners` (snapshot
   *  before any phase B ran; `[]` = none). `interaction`: the running pair interaction this figure is in — a
   *  partner's channel engages only within the same one. A no-op without a pending phase A; frozen still runs it,
   *  frozen. True when it stepped. */
  updateSecondary(partners: readonly PartnerSnapshot[], interaction: { id: string } | null = null): boolean {
    const pending = this.pendingSecondary
    if (!pending) return false
    this.pendingSecondary = null
    if (this.disposed) return false
    if (this.strandOn && this.strand) {
      if (partners.length) {
        this.strand.setPartners(consumerPartnerCapsules('hair', partners))
        this.strandPartners = true
      } else if (this.strandPartners) {
        this.strand.setPartners(null)
        this.strandPartners = false
      }
      this.root.updateMatrixWorld(true)
      this.strand.update(pending.realDelta, { frozen: pending.frozen })
    }
    this.secondary.update(pending.realDelta, { frozen: pending.frozen, far: pending.far, partners, interaction })
    this.applyRootAngle()
    this.stepCloth(pending.realDelta, pending.frozen, pending.far)
    return true
  }

  /** The cloth pieces on this frame's final pose (after the secondary motion and the root angle), full tier only.
   *  A simulated piece leaves the GPU garment push (the cloth keeps itself off the skin). */
  private stepCloth(dt: number, frozen: boolean, far: boolean): void {
    const inst = this.instance
    if (this.clothOn !== inst) {
      this.dropCloth()
      this.clothOn = inst
      this.cloth = undefined
    }
    const on = this.tier === 'full' && !far && this.clothWanted()
    if (this.cloth === undefined) {
      if (!on || !inst || this.retired()) return
      this.cloth = bindClothMotion(this.three, inst, { root: this.root })
    }
    if (!this.cloth) return
    this.root.updateMatrixWorld(true)
    this.cloth.update(dt, { on, frozen })
    if (this.cloth.simulating !== this.clothShown) {
      this.clothShown = this.cloth.simulating
      for (const m of this.cloth.meshes) this.garmentCollision?.excludeMesh(m, this.clothShown)
    }
  }

  private dropCloth(): void {
    if (this.cloth && this.clothShown) for (const m of this.cloth.meshes) this.garmentCollision?.excludeMesh(m, false)
    this.cloth?.dispose()
    this.cloth = undefined
    this.clothShown = false
  }

  /** Ruling A158: the attached part's direct root angle of the clip this figure plays (null / 0 = none). Applied at
   *  the end of every phase B, before anything inspects or bends the chain (`chainBend.ts` THE ROOT ANGLE). */
  setRootAngle(angle: RootAngle | null): void {
    this.rootAngle = angle && (angle.pitchDeg || angle.yawDeg) ? { pitchDeg: angle.pitchDeg, yawDeg: angle.yawDeg } : null
  }

  /** The root turn on this frame's rendered bones: the first chain with a point-target op, about the BODY's side and up
   *  axes (`bodyFrameOf` from the hip joints and the spine; the figure root's +X/+Y when the rig names none). */
  private applyRootAngle(): void {
    const angle = this.rootAngle
    if (!angle || this.disposed) return
    const chains = this.secondary.opChains()
    const ci = chains.findIndex(c => c.segments.length > 0 && POINT_TARGET_OPS.includes(c.op))
    if (ci < 0) return
    const segs = chains[ci].segments
    const points = [...segs.map(seg => seg.a), segs[segs.length - 1].b]
    const got = rootTurnOf(points, this.bodyFrame(), angle)
    if (got) this.secondary.bendChain(ci, [{ joint: 0, q: got.q }])
  }

  private bodyBoneRefs: { on: Object3D | null; bones: Map<string, Object3D> } = { on: null, bones: new Map() }
  /** Ruling A158: the body's side/up axes now (world) — what the root angle turns about; Auto-align models a root-angle
   *  change on its samples with them (`pairAlign.ts` `moveSample`). */
  bodyFrame(): BendFrame {
    const inst = this.instance
    if (inst && this.bodyBoneRefs.on !== inst) {
      const bones = new Map<string, Object3D>()
      const want = new Set(['hips', 'spine', 'leftupleg', 'rightupleg'])
      inst.traverse(o => {
        const k = normBoneName(o.name)
        if (want.has(k) && !bones.has(k)) bones.set(k, o)
      })
      this.bodyBoneRefs = { on: inst, bones }
    }
    const at = (k: string): [number, number, number] | null => {
      const e = this.bodyBoneRefs.bones.get(k)?.matrixWorld.elements
      return e ? [e[12], e[13], e[14]] : null
    }
    const h = at('hips'), sp = at('spine'), l = at('leftupleg'), r = at('rightupleg')
    const f = h && sp && l && r ? bodyFrameOf(h, sp, l, r) : null
    if (f) return f
    const e = this.root.matrixWorld.elements
    const unit = (x: number, y: number, z: number): [number, number, number] => {
      const n = Math.hypot(x, y, z) || 1
      return [x / n, y / n, z / n]
    }
    return { side: unit(e[0], e[1], e[2]), up: unit(e[4], e[5], e[6]) }
  }

  /** What occupies the PARTNERS' channels from this figure's chains, as last rendered (Ruling A102). */
  channelOccupants(): ChannelOccupants {
    return this.disposed ? [] : this.secondary.channelOccupants()
  }

  private dropOpenings(): void {
    for (const binding of this.openings.values()) binding?.dispose()
    this.openings.clear()
    this.openingsOn = null
  }

  /** The open mouth of the instance shown now (bound on first use, again after a model swap). */
  private mouthNow(): MouthOpen | null {
    const inst = this.instance
    if (this.disposed || !inst) return null
    if (this.mouth.on !== inst) {
      this.mouth = { on: inst, open: bindMouthOpen(inst) }
      this.mouth.open?.setManual(this.mouthManual)
    }
    return this.mouth.open
  }

  /** Ruling A203: open the mouth by hand (a preview slider, an expression), 0..1; contact may open it further. */
  setMouthOpen(value: number): void {
    this.mouthManual = Number.isFinite(value) ? Math.min(1, Math.max(0, value)) : 0
    this.mouthNow()?.setManual(this.mouthManual)
  }

  /** The value the mouth is open by now (null = this body has no `mouth_open`). */
  mouthOpenValue(): number | null {
    return this.mouthNow()?.value ?? null
  }

  /** Ruling A203: the chains engaged in this figure's mouth channel open the mouth as far as the thickest of them
   *  needs (`mouthOpenFor` with the built channel's `mouthPassHeight`: its `teeth_gap` when it has teeth, Ruling
   *  A206, else `open_height`) — each by max(w, its approach), so the mouth opens as the part comes at it; none =
   *  back to the manual value. */
  private driveMouth(occupants: readonly { channel: string; w: number; approach?: number; segments: readonly OpeningSegment[] }[]): void {
    const mouth = this.mouthNow()
    if (!mouth) return
    const height = mouthPassHeight(this.collisionPayload?.channels?.find(c => c.id === MOUTH_CHANNEL_ID))
    // Per occupant: engaged, the part's radius × w; approaching (`mouthApproach`), approach × the value the whole part
    // needs — 0 at the approach's outer edge (no margin step), that value at the funnel's start; the larger wins.
    let value = 0, radius = 0
    for (const occ of occupants) {
      if (occ.channel !== MOUTH_CHANNEL_ID) continue
      let r = 0
      for (const seg of occ.segments) r = Math.max(r, seg.r)
      radius = Math.max(radius, r * occ.w)
      value = Math.max(value, mouthOpenFor(r * occ.w, height), (occ.approach ?? 0) * mouthOpenFor(r, height))
    }
    mouth.setContact(value)
  }

  /** THE OPENING (Ruling A102/A102b), after every figure's phase B: the other figures' chains engaged in THIS
   *  figure's channels open its surface — each segment's radius × w. An unoccupied channel is restored; an
   *  occupied one is recomputed only when it `changed`, and only while `budget` lasts (one per recompute/bind). */
  applyChannelOpenings(all: readonly ChannelOccupant[], budget: { left: number } = { left: Infinity }): void {
    if (this.readouts.length) this.readouts = []
    this.driveMouth(all)
    // The surface and the readouts follow the engaged chains only (an approaching one opens the jaw alone).
    const occupants = all.some(o => !(o.w > 0)) ? all.filter(o => o.w > 0) : all
    if (!occupants.length && !this.openings.size) {
      if (this.openingState.size) this.openingState.clear()
      return
    }
    const before = this.openingState
    this.openingState = new Map()
    const inst = this.instance
    const channels = this.partnerChannels
    if (this.disposed || this.retired() || !channels || !inst || (this.openingsOn && this.openingsOn !== inst)) {
      this.dropOpenings()
      if (this.disposed || this.retired() || !channels || !inst) return
    }
    this.openingsOn = inst
    channels.update()
    for (const ch of channels.channels) {
      const segments: OpeningSegment[] = []
      let channelR = ch.r
      for (const occ of occupants) {
        if (occ.channel !== ch.id) continue
        if (occ.w > 0 && occ.channelR !== undefined) channelR = Math.max(channelR, occ.channelR)
        for (const seg of occ.segments) segments.push({ a: seg.a, b: seg.b, r: seg.r * occ.w })
      }
      let binding = this.openings.get(ch.id)
      if (!segments.length) { binding?.restore(); continue }
      // The readout per entering chain, every frame (pure, a few links): the same weighted segments the opening uses,
      // against the channel's REST radius.
      for (const occ of occupants) {
        if (occ.channel !== ch.id || !(occ.w > 0)) continue
        const values = channelReadout(ch, occ.segments.map(seg => ({ a: seg.a, b: seg.b, r: seg.r * occ.w })), occ.k ?? 1)
        if (values) this.readouts.push({ receiver: '', channel: ch.id, entering: occ.from ?? '', w: occ.w, ...values })
      }
      const state: OpeningInspection = { channel: ch.id, radius: Math.max(...segments.map(seg => seg.r)), channelR,
        segments: segments.length, applied: false, maxPush: before.get(ch.id)?.maxPush ?? 0 }
      this.openingState.set(ch.id, state)
      if (binding === undefined) {
        if (!(budget.left > 0)) continue
        budget.left--
        binding = bindChannelOpening(this.three, inst, ch, {}, this.openingGeometries)
        this.openings.set(ch.id, binding)
      }
      // Ruling A161: the opening's band follows the grown radius (the candidates' 8 cm slack covers the growth).
      const grown = channelR === ch.r ? ch : { ...ch, r: channelR }
      if (!binding || !binding.changed(grown, segments) || !(budget.left > 0)) continue
      budget.left--
      state.maxPush = binding.apply(grown, segments).maxPush
      state.applied = true
    }
  }

  /** The channel readouts of this figure's channels after the last opening pass (`channelReadout.ts`), one per
   *  entering chain with w > 0; `receiver` is '' (the caller names this figure). Empty when nothing is engaged. */
  channelReadouts(): readonly ChannelReadout[] {
    return this.disposed ? [] : this.readouts
  }

  /** Read-only view of the cross-person state as the last frame left it (the Library preview's Collision/Channels
   *  overlay, the equality smoke): this figure's partner capsules and channels in the world NOW (recomputed from the
   *  current bones, the ones a partner engages), the chains it has engaged in partners' channels and what the last
   *  opening pass did on its own channels. Null without a bindable collision payload. */
  inspect(): FigureInspection | null {
    const binding = this.boundPartner()
    if (!binding) return null
    const channels = this.partnerChannels
    channels?.update()
    const v = (p: readonly number[]): [number, number, number] => [p[0], p[1], p[2]]
    return {
      capsules: binding.capsules.map(e => ({ id: e.capsule.id, region: e.capsule.region,
        now: { a: v(e.now.a), b: v(e.now.b), r: e.now.r } })),
      // Ruling A161: the wireframe follows the radius the engaged part grew the channel to.
      channels: (channels?.channels ?? []).map(ch => ({ id: ch.id, o: v(ch.o), u: v(ch.u),
        r: Math.max(ch.r, this.openingState.get(ch.id)?.channelR ?? 0), depth: ch.depth,
        funnel: ch.funnel, coneDeg: ch.coneDeg, accepts: [...ch.accepts], suppress: [...ch.suppress] })),
      chains: this.disposed ? [] : this.secondary.opChains().map(c => ({ op: c.op, raised: c.raised, guideRad: c.guideRad,
        segments: c.segments.map(seg => ({ a: v(seg.a), b: v(seg.b), r: seg.r })) })),
      engaged: this.channelOccupants().filter(o => o.w > 0).map(o => ({ partner: o.partner, channel: o.channel, w: o.w,
        radius: o.segments.length ? Math.max(...o.segments.map(seg => seg.r)) : 0 })),
      openings: [...this.openingState.values()].map(o => ({ ...o })),
      mouthOpen: this.mouthOpenValue(),
      readouts: this.readouts.map(r => ({ ...r })),
      targets: this.disposed ? [] : this.targetsNow(),
    }
  }

  /** Ruling A145: bend chain `index` of `inspect().chains` by a `solveChainBend` result (its turns, world, root first) —
   *  this frame's rendered bones only (`SecondaryMotion.bendChain`, which turns the bones as they are NOW, so a turn
   *  after the root angle composes with it: `chainBend.ts` THE ROOT ANGLE). */
  bendChain(index: number, turns: readonly { joint: number; q: readonly number[] }[]): void {
    if (this.disposed || !turns.length) return
    this.secondary.bendChain(index, turns)
  }

  private targetBoneRefs: { on: Object3D | null; bones: Map<keyof TargetBones, Object3D> } = { on: null, bones: new Map() }
  /** Ruling A139: the point targets from the current bones (`contactTarget.ts`; the frame is placed by `boundPartner`). */
  private targetsNow(): TargetFrame[] {
    const inst = this.instance
    if (!inst) return []
    if (this.targetBoneRefs.on !== inst) {
      const bones = new Map<keyof TargetBones, Object3D>()
      const want = new Set<string>(TARGET_BONE_NAMES)
      inst.traverse(o => {
        if (!(o as { isBone?: boolean }).isBone) return
        const k = normBoneName(o.name)
        if (want.has(k) && !bones.has(k as keyof TargetBones)) bones.set(k as keyof TargetBones, o)
      })
      this.targetBoneRefs = { on: inst, bones }
    }
    const tb: TargetBones = {}
    for (const [k, o] of this.targetBoneRefs.bones) {
      const e = o.matrixWorld.elements
      ;(tb as Record<string, [number, number, number]>)[k] = [e[12], e[13], e[14]]
      if (k === 'head') {
        const l = Math.hypot(e[8], e[9], e[10]) || 1
        tb.headZ = [e[8] / l, e[9] / l, e[10] / l]
      }
    }
    return targetFrames(tb)
  }

  /** The partner binding on the instance shown now, its capsules recomputed from the current bones. */
  private boundPartner(update = true): CollisionBinding | null {
    if (this.disposed || this.retired()) {
      this.partnerBinding = null
      this.partnerBoundOn = null
      this.partnerChannels = null
      return null
    }
    if (this.partnerRefused || !this.collisionPayload) return null
    const inst = this.instance
    if (!inst) return null
    if (this.partnerBoundOn !== inst) {
      this.partnerBinding = bindCollision(this.three, inst, this.collisionPayload)
      this.partnerBoundOn = this.partnerBinding ? inst : null
      this.partnerChannels = this.partnerBinding ? bindChannels(this.three, inst, this.collisionPayload) : null
      if (!this.partnerBinding) {
        this.partnerRefused = true
        return null
      }
    }
    // The bones are read in the world: the placement of the frame (owner, root, instance) first.
    this.root.updateWorldMatrix(true, false)
    this.root.updateMatrixWorld(true)
    if (update) this.partnerBinding!.update()
    return this.partnerBinding
  }

  /** This figure for the frame plan (`planPartnerFrame`); null without a bindable collision payload and for a
   *  retired model. `name` / `members` are the owner's. */
  frameFigure(name = '', members: readonly string[] = []): FrameFigure | null {
    const payload = this.collisionPayload
    if (this.disposed || this.retired() || this.partnerRefused || !payload
      || payload.version !== COLLISION_VERSION || !payload.capsules?.length) return null
    const at = this.root.getWorldPosition(this.frameScratch)
    const lever = this.secondary.reach()
    const reader = !!this.pendingSecondary && !this.pendingSecondary.far
      && (lever > 0 || this.strandOn || this.hasHairPush)
    let body: Sphere | null | undefined
    const bodyNow = () => {
      if (body === undefined) {
        const binding = this.boundPartner()
        body = binding ? bodySphere(binding.capsules.map(entry => entry.now)) : null
      }
      return body
    }
    return {
      name, members, reader, lever,
      root: [at.x, at.y, at.z],
      bindRadius: this.bindRadius,
      body: bodyNow,
      reach: () => {
        const b = bodyNow()
        return b ? reachSphere(b, lever, this.hairSpheres()) : null
      },
    }
  }

  /** The GPU-pushed hair meshes' world spheres and the per-strand hair's rows, as last stepped. */
  private hairSpheres(): Sphere[] {
    const spheres: Sphere[] = []
    for (const entry of this.garmentCollision?.entries ?? []) {
      if (entry.sphere && !this.strandRuns(entry.mesh)) spheres.push(entry.sphere)
    }
    if (this.strandOn && this.strand) {
      const rows = this.strand.targets
      const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity]
      for (let i = 0; i + 2 < rows.length; i += 3) {
        for (let d = 0; d < 3; d++) {
          lo[d] = Math.min(lo[d], rows[i + d])
          hi[d] = Math.max(hi[d], rows[i + d])
        }
      }
      if (lo[0] <= hi[0]) {
        const c: [number, number, number] = [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2]
        spheres.push({ c, r: Math.hypot(hi[0] - c[0], hi[1] - c[1], hi[2] - c[2]) })
      }
    }
    return spheres
  }

  /** This figure's capsules and channels as a partner reads them in phase B; null when unbindable. */
  partnerSnapshot(interaction: { id: string; kind: string } | null, name = ''): PartnerSnapshot | null {
    const binding = this.boundPartner(false)
    if (!binding) return null
    const snap = snapshotPartner(name, binding, interaction)
    const channels = this.partnerChannels
    if (!channels) return snap
    channels.update()
    // A copy: the next update puts fresh objects into the binding's slots, this frame's snapshot keeps its own.
    return { ...snap, channels: [...channels.channels] }
  }

  private strandRuns(mesh: Object3D): boolean {
    return this.strandOn && !!this.strand && this.strand.mesh === mesh
  }

  /** The figure's hair meshes are pushed on the GPU (a hair entry the per-strand hair has not taken over). */
  get hasHairPush(): boolean {
    return !!this.garmentCollision?.entries.some(entry => entry.kind === 'hair' && !this.strandRuns(entry.mesh))
  }

  /** The partner capsules the GPU hair push reads at render time; null or `[]` = none. */
  setGpuPartners(capsules: readonly CapsuleNow[] | null): void {
    const any = !!capsules?.length
    if (!any && !this.gpuPartners) return
    this.gpuPartners = any
    this.garmentCollision?.setPartners(any ? capsules : null)
  }

  get strandHair(): StrandHair | null { return this.strand }
  get strandRunning(): boolean { return this.strandOn }
  /** Measured (or estimated) strand ms per frame; the whole budget without a handle. */
  get strandCostMs(): number { return this.strand?.costMs ?? STRAND_LIMITS.budgetMs }

  /** Bind the strand record once it has loaded (the first call starts the download): true when a handle is ready.
   *  False without a record, at the distance tier, or for good when record and mesh do not belong together. */
  prepareStrandHair(): boolean {
    if (this.strand) return true
    if (this.strandRefused || this.tier !== 'full' || !this.loadStrandRecord) return false
    const record = this.loadStrandRecord()
    if (record === undefined) return false
    const inst = this.instance
    const handle = record && inst ? createStrandHair(this.three, inst, record) : null
    if (!handle) {
      this.strandRefused = true
      if (record) {
        console.warn(`[figures] ${record.item_id}: the hair mesh does not carry the strand binding of record`
          + ` ${record.fit_sha256.slice(0, 12)} — the hair stays on its chains`)
      }
      return false
    }
    this.strand = handle
    return true
  }

  /** Strands off for good while `blocked` (a first-person body); switching it on switches the strands off. */
  setStrandBlocked(blocked: boolean): void {
    this.strandBlocked = blocked
    if (blocked) this.setStrandHair(false)
  }

  /** Per-strand hair on/off (on only with a ready handle and not blocked): the hair leaves the GPU push and the
   *  chains while it runs, both come back when it stops. */
  setStrandHair(on: boolean): void {
    const want = on && !!this.strand && !this.strandBlocked
    if (want === this.strandOn || !this.strand) return
    this.strandOn = want
    this.strand.setEnabled(want)
    this.garmentCollision?.excludeMesh(this.strand.mesh, want)
  }

  /** The runtime's own resources: openings, the partner binding, the motion, the strand clone, the garment
   *  material clones. The template's geometry and materials are NOT among them. */
  dispose(): void {
    this.disposed = true
    this.dropOpenings()
    this.pendingSecondary = null
    this.partnerBinding = null
    this.partnerBoundOn = null
    this.partnerChannels = null
    this.secondary.dispose()
    // The cloth copies first: the pieces wear the template's geometry again.
    this.dropCloth()
    // The strand handle first: it puts the template's geometry back and frees its clone; then the materials.
    this.strand?.dispose()
    this.strand = null
    this.strandOn = false
    this.garmentCollision?.dispose()
    this.garmentCollision = null
  }
}

/** Build the runtime for one figure (module docstring). */
export function createFigureRuntime(three: Three, opts: FigureRuntimeOptions): FigureRuntime {
  return new FigureRuntime(three, opts)
}
