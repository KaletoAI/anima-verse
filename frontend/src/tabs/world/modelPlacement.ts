/**
 * How a stored model file stands: the draft of the building panel and of the room strip, and its one write
 * (`…/model3d/placement`). The server's rules for the fields: `location_model3d.placed_meta`.
 *
 * All fields go in one request, so a room's walking surface is baked at most once for a Save.
 */
import { useEffect } from 'react'
import { apiPost } from '../../lib/api'
import { changedFields, sameValue } from '../../lib/recordDraft'

export type Axis = 'x' | 'y' | 'z'
export const AXES: Axis[] = ['x', 'y', 'z']

/** What the server stores of it; an absent `walk_y` is undeclared, 0 is the model's lower edge. */
export interface PlacedModel {
  rotation?: Partial<Record<Axis, number>>
  offset_x?: number
  offset_y?: number
  offset_z?: number
  walk_y?: number | null
  width_m?: number
}

/** null = the field is empty. Only a building has offsets: a room's height offset lies in the floor plan. */
export type PlacementDraft = {
  rotation: Record<Axis, number | null>
  width_m: number | null
  walk_y: number | null
  offset_x?: number | null
  offset_y?: number | null
  offset_z?: number | null
}

export function placementOf(model: PlacedModel | null | undefined, room: boolean): PlacementDraft {
  const turn = model?.rotation || {}
  return {
    rotation: { x: turn.x || 0, y: turn.y || 0, z: turn.z || 0 },
    width_m: model?.width_m || null,
    walk_y: model?.walk_y ?? null,
    ...(room ? {} : { offset_x: model?.offset_x || 0, offset_y: model?.offset_y || 0, offset_z: model?.offset_z || 0 }),
  }
}

/** The rotation as numbers, for a viewer. */
export function turnOf(draft: PlacementDraft): Record<Axis, number> {
  return { x: draft.rotation.x || 0, y: draft.rotation.y || 0, z: draft.rotation.z || 0 }
}

const FIELDS: (keyof PlacementDraft)[] = ['rotation', 'width_m', 'walk_y', 'offset_x', 'offset_y', 'offset_z']

/** The placement fields among the changed ones, as the server takes them; null = none is changed. */
export function placementChanges(changed: Partial<PlacementDraft>): Partial<PlacementDraft> | null {
  const out: Partial<PlacementDraft> = {}
  for (const key of FIELDS) if (key in changed) Object.assign(out, { [key]: changed[key] ?? null })
  return Object.keys(out).length ? out : null
}

/** Does storing this bake the walking surface of a ROOM model again? Its lattice depends on the rotation and the width. */
export function bakesSurface(stored: PlacementDraft, draft: PlacementDraft): boolean {
  return !sameValue(turnOf(stored), turnOf(draft)) || stored.width_m !== draft.width_m
}

/** `subject`: the place, or place/rooms/room, as in the path. Answers whether the walking surface is baked again. */
export async function savePlacement(subject: string, file: string, changes: Partial<PlacementDraft>): Promise<boolean> {
  const answer = await apiPost<{ surface_requested?: boolean }>(
    `/world/locations/${subject}/model3d/placement`, { ...changes, file })
  return !!answer.surface_requested
}

/** Hands the unsaved placement to the owner of the scene preview, so that the preview shows it; null = nothing is unsaved. */
export function useShownPlacement(stored: PlacementDraft, draft: PlacementDraft,
  show?: (changes: Partial<PlacementDraft> | null) => void) {
  const changes = JSON.stringify(placementChanges(changedFields({ base: stored, draft })))
  useEffect(() => { show?.(JSON.parse(changes)) }, [changes, show])
  useEffect(() => () => show?.(null), [show])
}
