/**
 * How far the start has come — the shapes behind the loading screen.
 *
 * The scene (the native client) measures and publishes them over the HUD bus;
 * `TitleScreen` and `PerfOverlay` only draw. The arithmetic is the scene's
 * (`native/Core/Overview/BootProgress.cs`).
 */

/** One measured checkpoint of the start, in progress order: world, scenes,
 *  tiles, visible, figures, arrival. Completion may be out of order. */
export type BootStage = 'world' | 'scenes' | 'tiles' | 'visible' | 'figures' | 'arrival';

interface BootProgress {
  /** 0…100, one equal step per finished stage */
  percent: number;
  /** the first stage still missing, or `'ready'` when all of them are through */
  label: BootStage | 'ready';
}

/**
 * Something is wrong and the screen has to say so. Carried as a VALUE and not
 * as a finished sentence: the scene has no `t()`, so a
 * string set here would be the one untranslatable line on the screen.
 * `TitleScreen` turns it into words.
 */
export type BootNote =
  /** the server did not answer; the next attempt is in `seconds` */
  | { kind: 'retry'; seconds: number }
  /** the start failed — the page has to be reloaded */
  | { kind: 'failed' }
  | { kind: 'characters' };

export interface BootState extends BootProgress {
  /** what the screen shows below the bar, or `null` while all is well */
  note: BootNote | null;
  stages: readonly BootStage[];
}

export type BootPhase = 'clip:download' | 'clip:parse' | 'clip:fit'
  | 'model:download' | 'model:build' | 'scene:fetch' | 'arrival:mount'
  | 'ground:fetch' | 'ground:build';
export interface LongTaskSummary {
  count: number; totalMs: number; maxMs: number; maxPhase: BootPhase | null;
}
export interface BootReport {
  stages: Record<BootStage, number | null>;
  /** Summed elapsed durations of possibly concurrent runs; not wall-clock boot time. */
  phases: Record<BootPhase, number>;
  longTasks: LongTaskSummary | null;
  longTaskMaxByPhase: Partial<Record<BootPhase, number>>;
  afterVisible: LongTaskSummary | null;
}
