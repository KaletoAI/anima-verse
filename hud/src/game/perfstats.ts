/**
 * The numbers of the performance readout, as the scene publishes them.
 * Measuring and smoothing are the scene's
 * (`native/Core/Overview/PerfStats.cs`); the overlay only draws.
 */
import type { ModelTier } from '@anima/scene-render';

/** Movement synchronization counters for this page lifetime. */
export interface SyncCounters {
  /** Executed position corrections from world maps, including held snaps. */
  posCorr: number;
  /** Refused position reports (HTTP 409). */
  pos409: number;
  /** Travel arrivals (the `ended` of a travel order). */
  arrive: number;
  /** Placement snaps. */
  place: number;
}

/** One complete readout — what the overlay shows. */
export interface PerfStats {
  /** Movement synchronization readout. */
  sync: SyncCounters;
  /** frames per second, smoothed over the last second */
  fps: number;
  /** Largest raw frame interval since the overlay was enabled/reset. */
  worstFrameMs: number;
  /** triangles DRAWN in the last frame */
  triangles: number;
  /** draw calls of the last frame — the cost centre of scattered props, where
   *  every copy is its own call until instancing lands */
  calls: number;
  /** vertices VISIBLE in the scene graph */
  vertices: number;
  /** geometries/textures held on the GPU */
  geometries: number;
  textures: number;
  /** how many mounted models stand on which resolution tier */
  tiers: TierCounts;
  /** what the ground scatter submits per frame, split into its two render
   *  stages — the figure that says WHICH half of the scatter
   *  a frame is spent in */
  scatter: ScatterCounts;
  /** how long the last 1 Hz scatter/undergrowth LOD pass took, in
   *  milliseconds — the CPU half of the same question (0 while nothing has
   *  been measured yet) */
  scatterLodMs: number;
}

// --- Tier split -----------------------------------------------------------

export type TierCounts = Record<ModelTier, number>;

// --- What the ground scatter submits --------------------------------------
//
// WHY A SPLIT AND NOT ONE NUMBER (perf finding 2026-08-24). Measured on an
// Intel iGPU, hiding the scatter alone (isolation switch 13) moved the picture
// from 34 fps to 46-64 — the scatter is ~11 ms of a 29 ms frame and the single
// dominant cost, while the whole terrain is 6 ms and the shadows 1.6. That
// number says nothing about WHICH of the scatter's two stages spends it: the
// near half draws real prop meshes (thousands of triangles per instance, cheap
// per pixel), the far half draws one alpha-tested billboard per instance (two
// triangles, expensive per pixel). The two are fixed in opposite directions,
// so a readout that adds them up cannot drive a fix.

/** What ONE render stage costs a frame. */
export interface ScatterCost {
  /** draw calls — one per drawable that really submits something */
  calls: number;
  /** instances submitted, summed over those drawables */
  instances: number;
  /** triangles submitted: per-instance triangles times the instance count */
  triangles: number;
}

/** The scatter's two stages side by side — near meshes against far billboards. */
export interface ScatterCounts {
  mesh: ScatterCost;
  impostor: ScatterCost;
}

