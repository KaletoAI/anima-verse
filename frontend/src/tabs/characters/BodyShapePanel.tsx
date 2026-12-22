/**
 * The Base body tab's way "Body from: Sliders" (`docs/superpowers/specs/2026-12-22-body-sliders-design.md`, stage 1).
 *
 * - `BodySourceSwitch`: Picture | Sliders, saved on its own (`PUT …/base-body/shape`); nothing runs — the base model
 *   of the chosen way reads as due when it is not stored yet, and switching back finds the other one again.
 * - `BodyShapePanel`: the sliders by body region, a preset for the build, Reset (the start values of the profile's
 *   gender and age), Discard and Save. The values are a draft the tab holds (`BodyShapePreview` shows it live).
 */
import { useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { SubTabs } from './StepRows'
import { sameValues, shownValue, valueOf, withValue } from './bodyShapeModel'
import type { BodyShapeInfo, ShapeValues } from './bodyShapeModel'

/** What a slider body cannot do yet. */
const LIMITS = 'A body from sliders has one skin colour and wears no clothing or hair yet — in the game the character is shown as this plain body.'

export function BodySourceSwitch({ shape, disabled, onSource }: {
  shape: BodyShapeInfo
  disabled: boolean
  onSource: (source: BodyShapeInfo['source']) => void
}) {
  const { t } = useI18n()
  const sliders = shape.source === 'sliders'
  const choice = (source: BodyShapeInfo['source'], label: string, title: string, off = false) => (
    <button type="button" className={`ga-btn ga-btn-sm${shape.source === source ? ' ga-btn-primary' : ''}`}
      aria-pressed={shape.source === source} disabled={disabled || off} title={title}
      onClick={() => { if (shape.source !== source) onSource(source) }}>{label}</button>
  )
  return (
    <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap', marginBottom: 8 }}>
      <span>{t('Body from')}:</span>
      {choice('picture', t('Picture'), t('Reference picture → four views → mesh → rig (hub jobs)'))}
      {choice('sliders', t('Sliders'), shape.refused ? t(shape.refused)
        : t('A body shaped with sliders: built on this server in seconds, no hub job'), !!shape.refused)}
      {shape.refused ? <span className="ga-hint">{t(shape.refused)}</span>
        : sliders ? <span className="ga-hint">{t(LIMITS)}</span> : null}
    </div>
  )
}

export function BodyShapePanel({ shape, draft, disabled, onDraft, onSave }: {
  shape: BodyShapeInfo
  draft: ShapeValues
  disabled: boolean
  /** null = back to the saved values. */
  onDraft: (values: ShapeValues | null) => void
  onSave: () => void
}) {
  const { t } = useI18n()
  const [group, setGroup] = useState(shape.groups[0]?.id ?? '')
  const changed = !sameValues(draft, shape, shape.sliders)
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
        <select className="ga-input" style={{ width: 'auto' }} value="" disabled={disabled} aria-label={t('Preset')}
          onChange={(e) => {
            const preset = shape.presets.find((p) => p.id === e.target.value)
            if (preset) onDraft({ ...draft, phenotypes: { ...draft.phenotypes, ...preset.phenotypes } })
          }}>
          <option value="" disabled>{t('Preset')}…</option>
          {shape.presets.map((p) => <option key={p.id} value={p.id}>{t(p.label)}</option>)}
        </select>
        <button type="button" className="ga-btn ga-btn-sm" disabled={disabled || sameValues(draft, shape.start, shape.sliders)}
          title={t('All sliders back to the start: gender and age from the profile, everything else average')}
          onClick={() => onDraft(shape.start)}>{t('Reset')}</button>
        <button type="button" className="ga-btn ga-btn-sm" disabled={disabled || !changed}
          onClick={() => onDraft(null)}>{t('Discard')}</button>
        <button type="button" className="ga-btn ga-btn-sm ga-btn-primary" disabled={disabled || !changed}
          onClick={onSave}>{t('Save')}</button>
        <span className="ga-hint">{changed ? t('Not saved yet') : t('Saved — Run all builds the body when it is due')}</span>
      </div>
      <SubTabs tabs={shape.groups.map((g) => ({ id: g.id, label: t(g.label) }))} value={group} onChange={setGroup} />
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(170px, 1fr))', gap: '8px 14px' }}>
        {shape.sliders.filter((s) => s.group === group).map((s) => {
          const value = valueOf(draft, s)
          return (
            <label key={s.key} className="ga-model3d-slider" style={{ gap: 0, fontSize: 12, minWidth: 0 }}
              title={t('Double-click: back to the start value')}
              onDoubleClick={() => { if (!disabled) onDraft(withValue(draft, s, valueOf(shape.start, s))) }}>
              <span style={{ display: 'flex', justifyContent: 'space-between', gap: 4 }}>
                <span>{t(s.label)}</span>
                <span style={{ fontVariantNumeric: 'tabular-nums' }}>{shownValue(s, value)}</span>
              </span>
              <input type="range" min={s.min} max={s.max} step={s.key === 'age' ? 0.001 : 0.01} value={value}
                disabled={disabled} aria-label={t(s.label)}
                onChange={(e) => onDraft(withValue(draft, s, Number(e.target.value)))} />
              <span className="ga-hint" style={{ display: 'flex', justifyContent: 'space-between', gap: 4, fontSize: 10 }}>
                <span>{t(s.low)}</span><span>{t(s.high)}</span>
              </span>
            </label>
          )
        })}
      </div>
      <div className="ga-hint">
        {shape.height_known ? t('Height from the profile') : t('No height in the profile — the default is used')}: {shape.height_cm} cm
      </div>
    </div>
  )
}
