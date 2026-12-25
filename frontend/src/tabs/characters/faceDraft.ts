/**
 * faceDraft — the one draft of the face settings (FaceSettings) and what its Save sends.
 *
 * Everything but the rigger is a model option and goes in ONE request (POST …/model3d/options), the rigger is an image
 * route of the character (PUT …/outfit-imagegen). Only what was changed is sent.
 */
import type { SaveResult } from '../../lib/useDraft'
import { faceControlsOf, facePhotoOf } from './baseBodyModel'
import type { FaceControls, FacePhoto } from './baseBodyModel'

export interface FaceDraft {
  /** The rigger asked first, '' = the routing chain alone. */
  rigger: string
  source: 'face' | 'front'
  cleanup: boolean
  beforeRig: boolean
  photo: FacePhoto
  controls: FaceControls
}

/** The stored settings (GET …/model3d) as a draft. */
export function faceDraftOf(st: { options?: object; rigger?: { pick: string } | null }): FaceDraft {
  const options = (st.options ?? {}) as Record<string, unknown>
  return {
    rigger: st.rigger?.pick ?? '',
    source: options.face_source === 'front' ? 'front' : 'face',
    cleanup: !!options.face_cleanup,
    beforeRig: !!options.face_before_rig,
    photo: facePhotoOf(options.face_photo as Partial<FacePhoto> | undefined),
    controls: faceControlsOf(options.face_controls as Partial<FaceControls> | undefined),
  }
}

/** Whether a change decides the NEXT model run — such a change waits while one runs. */
export function decidesRun(draft: FaceDraft, stored: FaceDraft): boolean {
  return draft.rigger !== stored.rigger || draft.source !== stored.source || draft.cleanup !== stored.cleanup
    || draft.beforeRig !== stored.beforeRig
}

/** Stores the changed fields. Throws when nothing was stored; a refused rigger after stored options stays unsaved. */
export async function saveFaceDraft(changed: Partial<FaceDraft>,
  send: { options: (body: Record<string, unknown>) => Promise<unknown>; rigger: (name: string) => Promise<unknown> },
): Promise<SaveResult<FaceDraft> & { error?: Error }> {
  const { rigger, source, cleanup, beforeRig, photo, controls } = changed
  const options: Record<string, unknown> = {
    ...(source === undefined ? {} : { face_source: source }),
    ...(cleanup === undefined ? {} : { face_cleanup: cleanup }),
    ...(beforeRig === undefined ? {} : { face_before_rig: beforeRig }),
    ...(photo === undefined ? {} : { face_photo: photo }),
    ...(controls === undefined ? {} : { face_controls: controls }),
  }
  const withOptions = Object.keys(options).length > 0
  if (withOptions) await send.options(options)
  if (rigger === undefined) return {}
  try {
    await send.rigger(rigger)
  } catch (e) {
    if (!withOptions) throw e
    return { failed: ['rigger'], error: e as Error }
  }
  return {}
}
