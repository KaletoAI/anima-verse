import { useI18n } from '../../i18n/I18nProvider'
import { useConfirm } from '../../lib/useConfirm'
import type { CleanupFile, ExpressionCleanup } from './useExpressionCleanup'

export function ExpressionCleanupButton({ cleanup }: { cleanup: ExpressionCleanup }) {
  const { t } = useI18n()
  return <button type="button" className="ga-btn ga-btn-sm" disabled={cleanup.busy}
    title={t('Preview does not change files. Unverified files and valid images of other outfits are retained.')}
    onClick={() => void cleanup.load()}>{t('Preview expression cleanup')}</button>
}

export function ExpressionCleanupPreview({ cleanup }: { cleanup: ExpressionCleanup }) {
  const { t } = useI18n()
  const { ask, dialog: confirmDialog } = useConfirm()
  const { base, preview, setPreview, busy, error, result, apply } = cleanup
  const labels: Record<CleanupFile['action'], string> = { keep: t('Keep'), adopt: t('Adopt'), remove: t('Remove'), review: t('Manual review') }
  // Nothing to show until a preview, an error or a result exists — an empty
  // section with its hint used to stand between the header and the images.
  if (!preview && !error && !result) return null
  return <section className="ga-section" style={{ marginBottom: 12 }}>
    {preview && <p className="ga-field-hint">{t('Preview does not change files. Unverified files and valid images of other outfits are retained.')}</p>}
    {error && <p role="alert" style={{ color: 'var(--error)' }}>{error}</p>}
    {result && <p role="status">{result}</p>}
    {preview && <>
      <p>{Object.entries(preview.counts).map(([action, n]) => `${labels[action as CleanupFile['action']]}: ${n}`).join(' · ')}</p>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(140px, 1fr))', gap: 10, maxHeight: 380, overflow: 'auto' }}>
        {preview.files.map(row => <div key={row.file} style={{ border: '1px solid var(--border)', borderRadius: 6, padding: 6 }}>
          {/\.(png|jpe?g|webp)$/i.test(row.file) && <img loading="lazy" src={`${base}/expressions/${encodeURIComponent(row.file)}?v=${preview.revision}`}
            alt={row.file} style={{ width: '100%', height: 100, objectFit: 'contain' }} />}
          <strong>{labels[row.action]}</strong>
          <div style={{ fontSize: '0.75em', overflowWrap: 'anywhere' }}>{row.file}</div>
          <p style={{ fontSize: '0.8em' }}>{row.reason}</p>
          {row.target && row.target !== row.file && <code style={{ fontSize: '0.7em', overflowWrap: 'anywhere' }}>{row.target}</code>}
        </div>)}
      </div>
      <button type="button" className="ga-btn ga-btn-danger" style={{ marginTop: 10 }} disabled={busy || !(preview.counts.adopt + preview.counts.remove)}
        onClick={() => ask({ title: t('Apply previewed cleanup'), confirmLabel: t('Confirm cleanup'), run: apply,
          message: t('Apply exactly these adoption and removal actions?') + ' '
            + (['adopt', 'remove'] as const).map(action => `${labels[action]}: ${preview.counts[action]}`).join(' · ') })}>
        {t('Apply previewed cleanup')}
      </button>
      <button type="button" className="ga-btn" style={{ marginLeft: 8 }} disabled={busy} onClick={() => setPreview(null)}>{t('Close preview')}</button>
    </>}
    {confirmDialog}
  </section>
}
