import { apiGet } from './api'

/** How a tracked background job ended, from its row in GET /queue/status `recent_tasks`: '' = completed, otherwise the
 *  error. `undefined` while it runs, or once it left that list. */
export async function trackResult(trackId: string): Promise<string | undefined> {
  const q = await apiGet<{ recent_tasks?: { task_id?: string; status?: string; error?: string }[] }>('/queue/status')
  const row = (q.recent_tasks || []).find((r) => r.task_id === trackId)
  if (!row) return undefined
  return row.status === 'completed' ? '' : (row.error || row.status || 'failed')
}
