import { useEffect, useMemo } from 'react'
import { DetailToolbar } from '../../components/DetailToolbar'
import { useI18n } from '../../i18n/I18nProvider'
import type { Physics } from '../../lib/motionDraft'
import { useRecordDraft } from '../../lib/useDraft'
import { controlName, motionFieldValid, motionFields, motionPatch, motionValues, MOTION_FIELD_LABELS, sliderFields } from './extensionDraft'
import type { ExtensionChanges } from './extensionDraft'
import { MotionPreviewHint } from './MotionPreviewHint'

/** One group's motion values as fields of the editor around them (ExtensionBonesBox holds the draft and the Save).
 *  "Reset to default" only fills the fields. */
export function ExtensionMotionFields({ values, defaults, controls, disabled, onChange, onEnter }: {
  values: Record<string, string>
  defaults: Record<string, string>
  controls?: string[] | null
  disabled: boolean
  onChange: (values: Record<string, string>) => void
  onEnter: () => void
}) {
  const { t } = useI18n()
  // Compact: label and a short number input inline.
  const content = <div className="ga-ext-fields">
    {/* The name only (the part before " (" or ";"); the full wording with its scale on mouse-over — keeps a row on
        one line in a half-width column. */}
    {motionFields(controls).map((key) => {
      const label = MOTION_FIELD_LABELS[key]
      const valid = motionFieldValid(key, values[key] ?? '')
      return <label key={key} title={t(label)}>
        <span className="ga-ext-field-name">{t(label).split(/ \(|;/)[0]}</span> <MotionPreviewHint field={controlName(key)} />
        <input className="ga-input" type="text" inputMode="decimal" disabled={disabled}
          value={values[key] ?? ''} aria-invalid={!valid}
          style={!valid ? { borderColor: 'var(--ga-danger, #c44)' } : undefined}
          onChange={event => onChange({ ...values, [key]: event.target.value })}
          onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); onEnter() } }} />
        {!valid && <span role="alert">{t('Enter a valid number within the allowed range.')}</span>}
      </label>
    })}
    <button type="button" className="ga-btn ga-btn-sm" disabled={disabled} onClick={() => onChange(defaults)}
      title={t('Puts the defaults into the fields — Save stores them')}>{t('Reset to default')}</button>
  </div>
  return controls == null ? <details><summary>{t('Advanced')}</summary>{content}</details> : content
}

/** The Bounce / Weight sliders of one group. */
export function MotionSliderRows({ values, controls, disabled, onChange }: {
  values: Record<string, string>
  controls?: string[] | null
  disabled: boolean
  onChange: (values: Record<string, string>) => void
}) {
  const { t } = useI18n()
  return <>
    {sliderFields(controls).map(key => <label key={key} className="ga-model3d-slider">
      <span className="ga-hint">{t(key === 'bounce' ? 'Bounce' : 'Weight')} <MotionPreviewHint field={key} /> · {Number(values[key]).toFixed(2)}</span>
      <input type="range" min={0.5} max={1.5} step={0.05} disabled={disabled}
        value={values[key]} onChange={event => onChange({ ...values, [key]: event.target.value })} />
    </label>)}
  </>
}

/** The same sliders as an editor of their own, beside the 3D tab's viewer: live in it while they move. */
export function ExtensionMotionSliders({ id, group, defaults, overrides, controls, disabled, onPreview, onSave, onSaved }: {
  /** The model and the group: another one starts afresh. */
  id: string
  group: string
  controls?: string[] | null
  defaults: Physics
  overrides: Physics | undefined
  disabled: boolean
  /** null: back to the stored values. */
  onPreview: (group: string, values: Physics | null) => void
  onSave: (changes: ExtensionChanges) => Promise<unknown>
  onSaved: () => unknown
}) {
  const { bounce, weight } = motionValues(defaults, overrides, true)
  const stored = useMemo((): Record<string, string> => ({ bounce, weight }), [bounce, weight])
  const { draft, set, dirty, saving, save, discard } = useRecordDraft({
    id, stored,
    save: async (_, next) => {
      await onSave({ [group]: { motion: motionPatch(next, stored, defaults, overrides, controls) } })
      return {}
    },
  })
  useEffect(() => {
    onPreview(group, draft.bounce === bounce && draft.weight === weight ? null
      : Object.fromEntries(sliderFields(controls).map(key => [key, Number(draft[key])])))
  }, [bounce, controls, draft, group, onPreview, weight])
  useEffect(() => () => onPreview(group, null), [group, onPreview])
  return <>
    <MotionSliderRows values={draft} controls={controls} disabled={disabled || saving} onChange={set} />
    {/* The bar only appears with a change, so idle groups stay two lines. */}
    {dirty ? <DetailToolbar inline dirty saving={saving} disabled={disabled} onDiscard={discard}
      onSave={() => { void save().then((ok) => { if (ok) onSaved() }) }} /> : null}
  </>
}
