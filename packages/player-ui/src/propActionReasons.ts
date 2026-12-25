import { ApiError } from './api'

/** Player-facing reasons from Core offers/check and their access/departure helpers. */
const REASONS: Record<string, string> = {
  incompatible_prop_dependency: "The furniture setup does not support this action",
  invalid_support_chain: "This furniture needs a stable support",
  partner_required: "Needs a partner",
  partners_missing: "Not enough people here for this action",
  roles_unfit: "The people chosen do not fit this action's roles",
  start_not_walkable: "Step away from the furniture first",
  no_free_slot: "No free place",
  slot_occupied: "This place is occupied",
  invalid_target: "This furniture is unavailable",
  invalid_role: "This action is unavailable",
  unknown_actor: "Your character is unavailable",
  target_not_in_actor_room: "Everyone must be in the same room",
  placement_not_found: "This furniture is no longer here",
  stale_variant: "The furniture changed; try again",
  stale_definition: "The action changed; try again",
  room_geometry_unavailable: "This room is not ready for furniture actions",
  invalid_room_geometry: "The room layout prevents this action",
  departure_not_walkable: "The way out of your current place is blocked",
  missing_actor_position: "Your character has no position yet",
  missing_exit_transition: "You cannot leave your current place yet",
  binding_not_found: "This action has no suitable place",
  binding_not_supported: "This furniture does not support this action",
  no_matching_place: "This action has no matching place",
  missing_role_access: "There is no access for this participant",
  invalid_entry_slot: "This place is unavailable",
  invalid_binding_geometry: "The furniture layout prevents this action",
  access_not_walkable: "The way to this furniture is blocked",
  no_route: "There is no clear path to this furniture",
  no_free_direct_point: "There is no free spot next to this furniture",
  pose_not_for_actor: "This action is not meant for this character",
  follow_error: "The follow-up pose could not start",
  not_partner: "You are not the partner of this action",
  action_not_found: "This action is no longer available",
  action_disabled: "This action is disabled",
  invalid_action_definition: "This action is not ready yet",
  invalid_definition: "This action needs repair",
  unknown_pose: "This pose is unavailable",
  unsupported_pose_capability: "This pose does not support this action",
  sleep_requires_lying_place: "Sleeping needs a place to lie down",
  missing_pair_animation: "This partner action is not ready yet",
  unknown_requirement_reference: "A requirement for this action is unavailable",
  missing_character_stat: "A participant is missing a required attribute",
  requirement_not_met: "The requirements for this action are not met",
  unknown_stat: "An attribute needed by this action is unavailable",
  unknown_condition: "A condition needed by this action is unavailable",
  participant_unavailable: "A participant is unavailable",
  participant_claimed: "A participant is busy with another action",
  participant_claim_lost: "A participant is no longer available",
  participant_asleep: "A participant is asleep",
  journey_already_active: "A participant is already travelling",
  interaction_active: "A participant is already in another interaction",
  presence_not_met: "The people in the room do not meet this action's requirements",
  // Other refusals of a package (``participation.check``) have codes of their own, unknown here: the package
  // sends its words along (`reason_text`); without them the general sentence stands.
  // The clothes in the way of a contact clip (contact_clothing); the server
  // usually sends its own words (`reason_text`), this is the fallback.
  clothing: "Someone involved still wears clothes that are in the way",
  no_capability: "Someone involved does not take part in this",
  slot_claim_lost: "The reserved place is no longer available",
  approach_target_changed: "The furniture access changed; try again",
  access_position_lost: "A participant moved away from the furniture access",
  owned_place_lost: "A participant left the reserved place",
  actor_moved: "A participant moved before the action started; try again",
  write_failed: "The action could not be saved; try again",
  owned_position_lost: "A participant moved away from the reserved place",
  incompatible_pose_marker: "This place does not support the action's pose",
  entry_anchor_outside_location: "This place is outside the location",
  missing_entry_transition: "You cannot enter this place yet",
  entry_transition_mismatch: "This place cannot be reached from its access",
  entry_transition_blocked: "The way into this place is blocked",
  pair_geometry_missing: "This furniture is not ready for two people",
  pair_geometry_marker_mismatch: "There is no suitable place for both participants",
  invalid_partner: "Choose a different available partner",
  invalid_request: "This action selection is incomplete",
  invalid_consent: "Only a pair can start at once",
  world_frozen: "The world is paused",
  request_id_conflict: "This request changed; try again",
  // A second request of the same actor while the first one is still being admitted (409).
  request_in_progress: "Your previous action is still being started",
  not_invitee: "Only the invited person can answer",
  invalid_response: "This invitation can no longer be answered",
  not_participant: "Only participants can stop this action",
  execution_not_found: "This action has already ended",
  effect_phase_not_reached: "This action has not reached that stage yet",
  pair_roles_changed: "The partner roles changed; try again",
  consent_declined: "The invited person declined",
  consent_expired: "The invitation expired",
  partner_resisted: "The partner pushed you away",
  approach_timeout: "It took too long to reach the furniture",
  journey_owner_mismatch: "This journey no longer belongs to the action",
  room_mismatch: "A participant is in a different room",
  // The client's own furniture walk (plan E3 Task 6): no way there, stopped short, an order the server forgot.
  no_path: "There is no way to this furniture from here",
  arrive_too_far: "You did not get close enough to the furniture",
  order_unknown: "This movement is no longer known; try again",
  ended: "The action ended",
  phases_completed: "The action completed successfully",
  awake: "The participant woke up",
  cancelled: "The action was cancelled",
  // The running action's own controls (/hold, /alt).
  not_active: "This action is not running any more",
  unsupported: "This action does not support that",
  invalid: "That choice is not valid",
}

/** Unknown server codes stay inspectable in the caller's title tooltip. `text`: the server's own words for
 *  this refusal, already translated (`reason_text`, e.g. who still wears what) — shown as they are. */
export function propActionReason(reason: string, t: (source: string) => string, text?: string): string {
  if (text) return text
  return t(Object.prototype.hasOwnProperty.call(REASONS, reason) ? REASONS[reason] : 'Not possible right now')
}

/** The text of a failed prop-action call: a refusal code the table knows (the answer's `detail.reason`) as its
 *  sentence, anything else as the error's own message — so an unknown code stays inspectable. */
export function propActionErrorText(e: unknown, t: (source: string) => string): string {
  const detail = e instanceof ApiError ? e.detail : undefined
  const reason = detail && typeof detail === 'object' ? (detail as { reason?: unknown }).reason : undefined
  const text = detail && typeof detail === 'object' ? (detail as { reason_text?: unknown }).reason_text : undefined
  if (typeof text === 'string' && text) return text
  if (typeof reason === 'string' && Object.prototype.hasOwnProperty.call(REASONS, reason)) return propActionReason(reason, t)
  return e instanceof Error ? e.message : String(e)
}
