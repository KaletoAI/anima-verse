import { useState } from 'react'
import { Modal } from '@anima/player-ui'
import { ClipPreview } from './ClipPreview'
import { generatorName } from './generatedClip'
import { useI18n } from '../../i18n/I18nProvider'
import { apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { useConfirm } from '../../lib/useConfirm'

/** One variant of a finished generation job, as the job listing carries it. */
export interface AnimationCandidate {
  index: number
  ok: boolean
  reasons: string[]
  frames?: number | null
  duration_s?: number | null
  preview: boolean
}

/** Pick one variant of a job that waits for a choice — or drop them all. Only
 *  the chosen variant becomes the pose's clip and catalog entry. */
export function PoseAnimationChoice({ taskId, poseKey, generator, candidates, onClose, onDecided }: {
  taskId: string
  poseKey?: string | null
  generator?: string | null
  candidates: AnimationCandidate[]
  onClose: () => void
  /** after a successful choice (with the published kind) or discard (kind '') */
  onDecided: (kind: string) => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [busy, setBusy] = useState(false)
  const { ask, dialog: confirmDialog } = useConfirm()

  const choose = async (index: number) => {
    setBusy(true)
    try {
      const result = await apiPost<{ kind: string }>(`/poses/animations/${taskId}/choose`, { index })
      toast(t('Animation ready') + (poseKey ? `: ${poseKey}` : ''))
      onDecided(result.kind)
    } catch (error) {
      toast(t('Error') + ': ' + (error as Error).message, 'error')
    } finally {
      setBusy(false)
    }
  }

  const discard = async () => {
    setBusy(true)
    try {
      await apiPost(`/poses/animations/${taskId}/discard`, {})
      toast(t('Variants discarded'))
      onDecided('')
    } catch (error) {
      toast(t('Error') + ': ' + (error as Error).message, 'error')
    } finally {
      setBusy(false)
    }
  }

  const title = t('Choose a variant') + (poseKey ? `: ${poseKey}` : '')
  return (
    <>
      <Modal title={title + (generator ? ` · ${generatorName(generator)}` : '')} label={title} busy={busy}
        onClose={onClose} style={{ maxWidth: 1100, width: '95vw' }}
        footer={
          <>
            <button type="button" className="ga-btn ga-btn-sm" disabled={busy}
              onClick={() => ask({ title: t('Discard all'), confirmLabel: t('Discard all'), run: discard,
                message: t('Discard every variant of this job?') })}>{t('Discard all')}</button>
            <button type="button" className="ga-btn ga-btn-sm" disabled={busy} onClick={onClose}>
              {t('Close')}
            </button>
          </>
        }>
        <div style={{ display: 'grid', gap: 10,
          gridTemplateColumns: 'repeat(auto-fill, minmax(240px, 1fr))' }}>
          {candidates.map((cand) => (
            <div key={cand.index} style={{ padding: 8, opacity: cand.ok ? 1 : 0.55,
              border: '1px solid var(--border, #30363d)', borderRadius: 6 }}>
              <div style={{ fontWeight: 600, marginBottom: 6 }}>
                {t('Variant {n}').replace('{n}', String(cand.index + 1))}
                {cand.duration_s ? ` · ${cand.duration_s.toFixed(1)} s` : ''}
              </div>
              {cand.ok && cand.preview ? (
                <ClipPreview height={220}
                  urls={{ solo: `/poses/animations/${taskId}/candidates/${cand.index}/clip.fbx` }} />
              ) : (
                <div className="ga-form-hint" style={{ minHeight: 80 }}>
                  {t('Did not pass the check')}: {cand.reasons.join(' ')}
                </div>
              )}
              {cand.ok ? (
                <button type="button" className="ga-btn ga-btn-sm ga-btn-primary"
                  style={{ marginTop: 6 }} disabled={busy} onClick={() => { void choose(cand.index) }}>
                  {t('Use this')}
                </button>
              ) : null}
            </div>
          ))}
        </div>
      </Modal>
      {confirmDialog}
    </>
  )
}
