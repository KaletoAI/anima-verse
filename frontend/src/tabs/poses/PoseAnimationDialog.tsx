import { useEffect, useRef, useState } from 'react'
import { Field, Modal } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet, apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { useDiscardGuard } from '../../lib/useDraft'
import { generatorName } from './generatedClip'

/** One model of the pose_animation chain, as GET /poses/animations/backends lists it. */
interface AnimationBackend {
  name: string
  available: boolean
  motion_meta: { generator?: string; license?: string; max_variants?: number }
}

export interface PoseAnimationRequest {
  mode: 'entry' | 'candidate' | 'free'
  entryKey?: string
  rawText?: string
  prompt?: string
  initialText?: string
  initialHint?: string
  /** a retry preselects the model and variant count of the failed run */
  initialModel?: string
  initialVariants?: number
}

export function PoseAnimationDialog({ open, mode, entryKey, rawText, prompt,
  initialText = '', initialHint = '', initialModel = '', initialVariants, onClose, onStarted,
}: PoseAnimationRequest & {
  open: boolean
  onClose: () => void
  onStarted: (taskId: string, request: PoseAnimationRequest) => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [text, setText] = useState(initialText)
  const [hint, setHint] = useState(initialHint)
  const [busy, setBusy] = useState(false)
  const [backends, setBackends] = useState<AnimationBackend[]>([])
  const [model, setModel] = useState(initialModel)
  const [variants, setVariants] = useState(initialVariants || 3)
  const firstField = useRef<HTMLInputElement | HTMLTextAreaElement | null>(null)
  const submitting = useRef(false)
  const title = mode === 'entry' ? t('Generate animation') : t('Generate entry and animation')

  useEffect(() => {
    if (!open) return
    setText(initialText)
    setHint(initialHint)
  }, [open, mode, entryKey, rawText, initialText, initialHint])

  useEffect(() => {
    if (!open) return
    let live = true
    apiGet<{ backends: AnimationBackend[]; default_variants: number }>('/poses/animations/backends')
      .then((result) => {
        if (!live) return
        const listed = result.backends || []
        setBackends(listed)
        // A model that left the chain since the failed run falls back to Auto.
        setModel((current) => (listed.some((b) => b.name === current) ? current : ''))
        setVariants(initialVariants || result.default_variants || 3)
      })
      .catch((error) => { if (live) toast(t('Error') + ': ' + (error as Error).message, 'error') })
    return () => { live = false }
  }, [open, initialVariants, t, toast])

  // Auto runs the first usable chain entry; its limits and licence are what the
  // dialog shows until a model is picked explicitly.
  const chosen = model
    ? backends.find((b) => b.name === model)
    : backends.find((b) => b.available) || backends[0]
  const maxVariants = Math.max(1, Math.min(4, chosen?.motion_meta.max_variants || 4))
  useEffect(() => {
    if (variants > maxVariants) setVariants(maxVariants)
  }, [variants, maxVariants])

  const submit = async () => {
    if (submitting.current || (mode === 'free' && !text.trim())) return
    submitting.current = true
    setBusy(true)
    try {
      const result = await apiPost<{ task_id: string }>('/poses/animations/generate', {
        mode,
        ...(mode === 'entry' ? { key: entryKey } : {}),
        ...(mode === 'candidate' ? { raw_text: rawText } : {}),
        ...(mode === 'free' ? { text: text.trim() } : {}),
        hint: hint.trim(),
        backend: model,
        variants,
      })
      onStarted(result.task_id, { mode, entryKey, rawText, prompt })
    } catch (error) {
      toast(t('Error') + ': ' + (error as Error).message, 'error')
    } finally {
      submitting.current = false
      setBusy(false)
    }
  }

  const { guard, dialog: discardDialog } = useDiscardGuard(open && (text !== initialText || hint !== initialHint))

  if (!open) return null
  return (
    <>
      <Modal title={title} busy={busy} initialFocus={firstField}
        onClose={() => guard(onClose)} onSubmit={() => { void submit() }} style={{ maxWidth: 520 }}
        footer={
          <>
            <button type="button" className="ga-btn ga-btn-sm" disabled={busy} onClick={() => guard(onClose)}>
              {t('Cancel')}
            </button>
            <button type="submit" className="ga-btn ga-btn-sm ga-btn-primary"
              disabled={busy || (mode === 'free' && !text.trim()) || (mode === 'entry' && !entryKey)}>
              {(mode === 'entry' ? t('Generate (+{n} jobs)') : t('Generate entry and animation (+{n} jobs)'))
                .replace('{n}', String(variants))}
            </button>
          </>
        }>
        <div className="ga-form">
          {mode === 'entry' ? <>
            <Field label={t('Key')}>
              <input className="ga-input" aria-label={t('Key')} readOnly value={entryKey || ''} />
            </Field>
            <Field label={t('Pose text')}>
              <textarea className="ga-textarea" aria-label={t('Pose text')} readOnly
                rows={3} value={prompt || ''} />
            </Field>
          </> : mode === 'candidate' ? (
            <Field label={t('Candidate text')}>
              <textarea className="ga-textarea" aria-label={t('Candidate text')} readOnly
                rows={3} value={rawText || ''} />
            </Field>
          ) : (
            <Field label={t('Describe the activity')}>
              <textarea className="ga-textarea" aria-label={t('Describe the activity')}
                ref={(element) => { firstField.current = element }} required disabled={busy}
                rows={4} value={text} onChange={(event) => setText(event.target.value)} />
            </Field>
          )}
          <Field label={t('Additional wish (optional)')}>
            <input className="ga-input" aria-label={t('Additional wish (optional)')}
              ref={(element) => { if (mode !== 'free') firstField.current = element }}
              disabled={busy} value={hint} onChange={(event) => setHint(event.target.value)} />
          </Field>
          <div style={{ display: 'flex', gap: 8 }}>
            <Field label={t('Model')}>
              <select className="ga-input" aria-label={t('Model')} disabled={busy} value={model}
                onChange={(event) => setModel(event.target.value)}>
                <option value="">{t('Auto (routing)')}</option>
                {backends.map((b) => (
                  <option key={b.name} value={b.name} disabled={!b.available}>
                    {b.name}{b.motion_meta.generator ? ` (${generatorName(b.motion_meta.generator)})` : ''}
                    {b.available ? '' : ` — ${t('unavailable')}`}
                  </option>
                ))}
              </select>
            </Field>
            <Field label={t('Variants')}>
              <select className="ga-input" aria-label={t('Variants')} disabled={busy} value={variants}
                onChange={(event) => setVariants(Number(event.target.value))}>
                {Array.from({ length: maxVariants }, (_, i) => i + 1).map((n) => (
                  <option key={n} value={n}>{n}</option>
                ))}
              </select>
            </Field>
          </div>
          <div className="ga-form-hint">
            {chosen
              ? `${generatorName(chosen.motion_meta.generator)} · ${chosen.motion_meta.license || ''} · `
              : ''}
            {t('you pick one variant; the clip goes into the shared library')}
            {' · '}{t('{n} hub jobs (one per variant) + one LLM call for the captions').replace('{n}', String(variants))}
          </div>
        </div>
      </Modal>
      {discardDialog}
    </>
  )
}
