import { ApiError } from './api'
import { propActionErrorText } from './propActionReasons'

/** A refusal of `POST /play/self/activity` as a sentence: the endpoint's own codes and the prop-action refusal
 *  codes get words, anything else is the server's message as it came. */
export function activityRefusalText(e: unknown, t: (source: string) => string): string {
  const detail = e instanceof ApiError ? e.detail : undefined
  const code = detail && typeof detail === 'object' ? (detail as { reason?: unknown }).reason : detail
  if (code === 'no_free_place') return t('There is no free place for that here.')
  if (code === 'pair_pose') return t('That takes two — use the action chips on their card.')
  if (code === 'pose_inactive') return t('That pose is not available in this world.')
  return propActionErrorText(e, t)
}
