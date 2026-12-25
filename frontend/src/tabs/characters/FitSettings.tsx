/**
 * FitSettings — Ruling A47: the fit settings of an own-mesh clothing piece beside its 3D preview in the piece
 * dialog (GarmentPieceDialog): the arm light of the shown fit (skin seen inside the sleeves, front + back), per side
 * "Sleeves: Auto | As generated | Wider | Fitted to the arm" with what Auto chose and why, (Ruling A122, a piece on
 * the feet and the legs only) "Shaft: Keep (shoe + leg part) | Cut off at the shoe top" with what the shown fit made, (Ruling A83) "Trunk: Auto |
 * As generated | Fitted to the body" with what Auto chose and why, "Width allowance: Auto |
 * +0 | +3 | +6 | +10 %" with the numbers it acts on and (Ruling A68) "Depth allowance: +0 | +3 | +6 | +10 %" — room
 * in front of and behind the trunk, no Auto. The selects edit the dialog's one draft (garmentDraft.ts); its Save stores
 * them and runs nothing here; a fit made with other settings reads "Fit due — refits on the CPU, 0 hub jobs" with its
 * Re-fit beside it (the Figure tab: the next Build refits it), which rests while something is unsaved. A217: the placement
 * correction (turn / shift) is shown as one line; it is set beside the Mesh view, where it previews live.
 */
import { Fragment } from 'react'
import type { CSSProperties } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { useClockSettings } from '../../lib/clockFormat'
import { RunButton } from './GarmentSteps'
import { TRANSFORM_KEYS, transformOf, transformText } from './fitWiden'
import type { RunFeedback } from './useGarment'
import type { GarmentRunBody } from './garmentStyle'
import type { GarmentEdit } from './garmentDraft'
import { StepLight } from './StepRows'
import { stampLabel } from './freshnessText'
import {
  ALLOWANCE_CHOICES, ALLOWANCE_HINT, DEPTH_CHOICES, DEPTH_HINT, SLEEVE_CHOICES, SLEEVE_HINTS, SLEEVE_LABELS,
  SHAFT_LABELS, OVERLAP_HINT, overlapChoices, BODY_OVERLAP_HINT, bodyOverlapChoices, TRUNK_CHOICES, TRUNK_HINTS, TRUNK_LABELS, allowanceLabel, shaftHint, shaftReason, allowanceNumbers, allowanceReason, armLightColour,
  armLightText, depthLabel, SHELL_FILL_HINT, SHELL_MARGIN_HINT, SHELL_SIDES_HINT, shellChoiceLabel, depthReason, sleeveReason, trunkReason, manualFitChanges, RESET_FIT, RESET_FIT_HINT,
} from './fitSettingsModel'
import type {
  AllowanceChoice, DepthChoice, FitSettingsInfo, FitSettingsValues, ShaftChoice, SleeveChoice, SleeveSideKey,
  TrunkChoice,
} from './fitSettingsModel'

const PANEL: CSSProperties = {
  display: 'grid', gridTemplateColumns: 'auto minmax(150px, 190px) 1fr', gap: '4px 8px', alignItems: 'center',
  padding: '6px 8px', border: '1px solid var(--border, #30363d)', borderRadius: 6, fontSize: '0.85em',
}
const SPAN: CSSProperties = { gridColumn: '1 / -1', display: 'flex', gap: 8, alignItems: 'center' }
const REASON: CSSProperties = { minWidth: 0, overflowWrap: 'anywhere' }
const SELECT: CSSProperties = { width: '100%', padding: '1px 4px', fontSize: '1em' }

export function FitSettings({ info, edit, busy, feedback, onRun, noRunAll = false,
  numbersOf = '', refitOn = '' }: {
  info: FitSettingsInfo
  edit: GarmentEdit
  /** The run buttons rest (a run, or something unsaved). */
  busy: boolean
  feedback?: RunFeedback
  onRun: (body: GarmentRunBody, slot?: string) => void
  /** Opened from the Figure tab: no run buttons there (its Build refits). */
  noRunAll?: boolean
  /** Ruling A50: the body the shown numbers belong to ("Base body" while a body switch is shown; "" = unnamed). */
  numbersOf?: string
  /** Ruling A50: the body shape the Re-fit fits on ("" = the plain body); the button names it. */
  refitOn?: string
}) {
  const { t } = useI18n()
  useClockSettings()
  const { set, saving } = edit
  const values: FitSettingsValues = { ...info.settings, ...edit.draft }
  // A166: what differs from the automatic fit — the reset puts exactly those back.
  const manual = manualFitChanges(values)

  const sleeveRow = (side: SleeveSideKey) => {
    const key = side === 'left' ? 'sleeves_left' : 'sleeves_right'
    const report = info.sleeves?.[side]
    const value = values[key]
    const autoTo = value === 'auto' && report?.applied ? ` (→ ${t(SLEEVE_LABELS[report.applied])})` : ''
    return (
      <>
        <label htmlFor={`fit-sleeve-${side}`}>{t(side === 'left' ? 'Left sleeve' : 'Right sleeve')}</label>
        <select id={`fit-sleeve-${side}`} className="ga-input" style={SELECT} value={value} disabled={saving}
          title={t(SLEEVE_HINTS[value])}
          onChange={(e) => { set({ [key]: e.target.value as SleeveChoice }) }}>
          {SLEEVE_CHOICES.map((c) => (
            <option key={c} value={c} title={t(SLEEVE_HINTS[c])}>
              {t(SLEEVE_LABELS[c])}{c === value ? autoTo : ''}
            </option>
          ))}
        </select>
        <span className="ga-hint" style={REASON}
          title={report?.numbers ? `${t('Offset from the arm')} ${(report.numbers.offset_max_m * 100).toFixed(1)} cm · ${
            t('Room around the arm')} ${(report.numbers.clear_p50_m * 100).toFixed(1)} cm · ${t('Inside the arm')} ${
            Math.round(report.numbers.inside_share * 100)} %` : undefined}>
          {!info.recorded ? t('Decided at the first fit')
            : `${info.recorded[key] !== value ? `${t('Shown fit')}: ` : ''}${sleeveReason(report, t)}`}
        </span>
      </>
    )
  }

  const light = info.arm_light
  const built = stampLabel(info.built_at)
  return (
    <div style={PANEL} role="group" aria-label={t('Fit settings')}>
      <div style={SPAN}>
        <StepLight light={armLightColour(light)} />
        <span style={{ ...REASON, flex: '1 1 0' }}
          title={t('Measured on the shown fit: skin of the arm visible through the sleeve outline, front and back view; green none, yellow below 30 cm², red from 30 cm²')}>
          {numbersOf ? `${numbersOf}: ` : ''}{armLightText(light, info.numbers, t)}
        </span>
        {built ? <span className="ga-hint">{t('Built')} {built}</span> : null}
      </div>
      {info.mesh_shape?.resolved === 'shell' ? ([
        // A184: how much the shell takes from the body around the piece's outline, and the gaps it closes
        { key: 'shell_margin', id: 'fit-shell-margin', label: 'Take from the body', hint: SHELL_MARGIN_HINT, unit: 'mm',
          choice: info.mesh_shape.margin },
        { key: 'shell_fill', id: 'fit-shell-fill', label: 'Fill holes up to', hint: SHELL_FILL_HINT, unit: 'cm²',
          choice: info.mesh_shape.fill },
      ] as const).map(({ key, id, label, hint, unit, choice }) => choice ? (
        <Fragment key={key}>
          <label htmlFor={id} title={t(hint)}>{t(label)}</label>
          <select id={id} className="ga-input" style={SELECT} value={String(values[key] ?? choice.setting)}
            disabled={saving} title={t(hint)}
            onChange={(e) => { set({ [key]: Number(e.target.value) }) }}>
            {choice.choices.map((v) => (
              <option key={v} value={String(v)}>{shellChoiceLabel(v, choice.default, unit, t)}</option>
            ))}
          </select>
          <span className="ga-hint" style={REASON} title={t(hint)}>
            {choice.made != null && choice.made !== choice.setting
              ? t('the shown shell was made at {value}').replace('{value}', `${choice.made} ${unit}`)
              : t('CPU, 0 hub jobs')}
          </span>
        </Fragment>
      ) : null) : null}
      {info.mesh_shape?.resolved === 'shell' && info.mesh_shape.sides ? (() => {
        // A185: "Side views for the shell" — left / right piece-only views, read by the shell beside front / back
        const sides = info.mesh_shape.sides
        const on = values.shell_sides ?? sides.setting
        return (
          <>
            <label htmlFor="fit-shell-sides" title={t(SHELL_SIDES_HINT)}>{t('Side views for the shell')}</label>
            <select id="fit-shell-sides" className="ga-input" style={SELECT} value={on ? 'on' : 'off'}
              disabled={saving} title={t(SHELL_SIDES_HINT)}
              onChange={(e) => { set({ shell_sides: e.target.value === 'on' }) }}>
              <option value="off">{t('Off (default)')}</option>
              <option value="on">{t('On — left and right piece-only views')}</option>
            </select>
            <span className="ga-hint" style={REASON} title={t(SHELL_SIDES_HINT)}>
              {sides.made != null && sides.made !== on
                ? t(sides.made ? 'the shown shell was made with side views' : 'the shown shell was made without side views')
                : on ? t('the shell reads 4 views') : t('front and back only')}
            </span>
          </>
        )
      })() : null}
      {sleeveRow('left')}
      {sleeveRow('right')}
      <label htmlFor="fit-trunk">{t('Trunk')}</label>
      <select id="fit-trunk" className="ga-input" style={SELECT} value={values.trunk ?? 'auto'}
        disabled={saving} title={t(TRUNK_HINTS[values.trunk ?? 'auto'])}
        onChange={(e) => { set({ trunk: e.target.value as TrunkChoice }) }}>
        {TRUNK_CHOICES.map((c) => (
          <option key={c} value={c} title={t(TRUNK_HINTS[c])}>
            {t(TRUNK_LABELS[c])}{c === (values.trunk ?? 'auto') && c === 'auto' && info.trunk?.applied
              ? ` (→ ${t(TRUNK_LABELS[info.trunk.applied])})` : ''}
          </option>
        ))}
      </select>
      <span className="ga-hint" style={REASON} title={t(TRUNK_HINTS[values.trunk ?? 'auto'])}>
        {!info.recorded ? t('Decided at the first fit')
          : `${info.recorded.trunk !== values.trunk ? `${t('Shown fit')}: ` : ''}${trunkReason(info, t)}${
            info.recorded.trunk !== values.trunk ? ` · ${t('Re-fit applies it (no hub job)')}` : ''}`}
      </span>
      {info.shaft ? (() => {
        const shaft = info.shaft
        const value: ShaftChoice = values.shaft ?? shaft.setting
        return (
          <>
            <label htmlFor="fit-shaft">{t('Shaft')}</label>
            <select id="fit-shaft" className="ga-input" style={SELECT} value={value}
              disabled={saving} title={shaftHint(value, shaft, t)}
              onChange={(e) => { set({ shaft: e.target.value as ShaftChoice }) }}>
              {shaft.choices.map((c) => (
                <option key={c} value={c} title={shaftHint(c, shaft, t)}>{t(SHAFT_LABELS[c])}</option>
              ))}
            </select>
            <span className="ga-hint" style={REASON} title={shaftHint(value, shaft, t)}>
              {shaft.made && shaft.made.mode === value ? shaftReason(shaft, t)
                : `${shaftReason(shaft, t)}${shaft.made ? ` · ${t('Re-fit applies it (no hub job)')}` : ''}`}
            </span>
            {value === 'split' ? (() => {
              const overlap = values.shaft_overlap ?? shaft.overlap_cm ?? 10
              const made = shaft.made?.mode === 'split' ? shaft.made.overlap_mm : undefined
              return (
                <>
                  <label htmlFor="fit-shaft-overlap">{t('Overlap with the shoe')}</label>
                  <select id="fit-shaft-overlap" className="ga-input" style={SELECT} value={String(overlap)}
                    disabled={saving} title={t(OVERLAP_HINT)}
                    onChange={(e) => { set({ shaft_overlap: Number(e.target.value) }) }}>
                    {overlapChoices(shaft, overlap).map((c) => (
                      <option key={c} value={String(c)}>{c} cm{c === 10 ? ` (${t('default')})` : ''}</option>
                    ))}
                  </select>
                  <span className="ga-hint" style={REASON} title={t(OVERLAP_HINT)}>
                    {made === undefined ? t('Re-fit applies it (no hub job)')
                      : Math.round(made / 10) === overlap ? `${t('Shown fit')}: ${Math.round(made / 10)} cm`
                        : `${t('Shown fit')}: ${Math.round(made / 10)} cm · ${t('Re-fit applies it (no hub job)')}`}
                  </span>
                </>
              )
            })() : null}
            {value === 'whole' ? (() => {
              const overlap = values.body_overlap ?? shaft.body_overlap_cm ?? 20
              const made = shaft.made?.mode === 'whole' ? shaft.made.body_overlap_mm : undefined
              return (
                <>
                  <label htmlFor="fit-body-overlap">{t('Overlap inside the boot')}</label>
                  <select id="fit-body-overlap" className="ga-input" style={SELECT} value={String(overlap)}
                    disabled={saving} title={t(BODY_OVERLAP_HINT)}
                    onChange={(e) => { set({ body_overlap: Number(e.target.value) }) }}>
                    {bodyOverlapChoices(shaft, overlap).map((c) => (
                      <option key={c} value={String(c)}>{c} cm{c === 20 ? ` (${t('default')})` : ''}</option>
                    ))}
                  </select>
                  <span className="ga-hint" style={REASON} title={t(BODY_OVERLAP_HINT)}>
                    {made === undefined ? t('Re-fit applies it (no hub job)')
                      : Math.round(made / 10) === overlap ? `${t('Shown fit')}: ${Math.round(made / 10)} cm`
                        : `${t('Shown fit')}: ${Math.round(made / 10)} cm · ${t('Re-fit applies it (no hub job)')}`}
                  </span>
                </>
              )
            })() : null}
          </>
        )
      })() : null}
      <label htmlFor="fit-allowance">{t('Width allowance')}</label>
      <select id="fit-allowance" className="ga-input" style={SELECT} value={String(values.allowance)}
        disabled={saving} title={t(ALLOWANCE_HINT)}
        onChange={(e) => {
          const raw = e.target.value
          set({ allowance: (raw === 'auto' ? 'auto' : Number(raw)) as AllowanceChoice })
        }}>
        {ALLOWANCE_CHOICES.map((c) => (
          <option key={String(c)} value={String(c)}>{allowanceLabel(c, t)}</option>
        ))}
      </select>
      <span className="ga-hint" style={REASON} title={t(ALLOWANCE_HINT)}>
        {info.recorded ? allowanceReason(info, t) : t('Decided at the first fit')}
      </span>
      <label htmlFor="fit-depth">{t('Depth allowance')}</label>
      <select id="fit-depth" className="ga-input" style={SELECT} value={String(values.depth ?? 0)}
        disabled={saving} title={t(DEPTH_HINT)}
        onChange={(e) => { set({ depth: Number(e.target.value) as DepthChoice }) }}>
        {DEPTH_CHOICES.map((c) => (
          <option key={c} value={String(c)}>{depthLabel(c, info.depth?.half_depth_mm)}</option>
        ))}
      </select>
      <span className="ga-hint" style={REASON} title={t(DEPTH_HINT)}>
        {info.recorded ? depthReason(info, t) : t('Auto never adds depth')}
      </span>
      {info.transform && info.mesh_shape?.resolved !== 'shell' ? (() => {
        // A217: the placement correction is set beside the Mesh view (its sliders preview it live); shown here
        const now = transformOf(values)
        const made = info.recorded ? transformOf(info.recorded) : null
        const differs = made && TRANSFORM_KEYS.some((k) => made[k] !== now[k])
        return (
          <>
            <span>{t('Placement')}</span>
            <span style={{ fontVariantNumeric: 'tabular-nums' }}>{transformText(now, t('none'))}</span>
            <span className="ga-hint" style={REASON}>
              {differs ? `${t('Shown fit')}: ${transformText(made, t('none'))} · ${t('Re-fit applies it (no hub job)')}`
                : t('Set in the Mesh view (Body on): turn and shift, previewed live')}
            </span>
          </>
        )
      })() : null}
      {Object.keys(manual).length ? (
        <div style={SPAN}>
          <button type="button" className="ga-btn ga-btn-sm" disabled={saving}
            title={t(RESET_FIT_HINT)} onClick={() => { set(manual) }}>↺ {t(RESET_FIT)}</button>
          <span className="ga-hint">{t('Manual settings: {n}').replace('{n}', String(Object.keys(manual).length))}</span>
        </div>
      ) : null}
      {info.recorded ? (
        <div style={SPAN} className="ga-hint" title={t(ALLOWANCE_HINT)}>
          {numbersOf ? `${numbersOf}: ` : ''}{allowanceNumbers(info, t)}
        </div>
      ) : null}
      {info.due || info.mesh_shape?.due ? (
        <div style={SPAN}>
          <StepLight light="yellow" />
          <span>{t('Fit due — refits on the CPU, 0 hub jobs')}</span>
          {noRunAll ? <span className="ga-hint">{t('The next Build refits it.')}</span> : (
            <RunButton feedback={feedback} slot="fitsettings" disabled={busy}
              title={t('Fits the piece again with these settings on the CPU — 0 hub jobs; the shown fit stays in use until then')}
              label={refitOn ? `${t('Re-fit (0 hub jobs)')} · ${refitOn}` : t('Re-fit (0 hub jobs)')}
              onClick={() => onRun({ step: 'fit', force: true }, 'fitsettings')} />
          )}
        </div>
      ) : noRunAll || !info.recorded ? null : (
        <div style={SPAN}>
          {/* A191: a fit made with these settings can still be fitted again on demand (it was hidden while nothing
              was due, so a changed setting already applied looked like it could not be re-fitted) */}
          <RunButton feedback={feedback} slot="fitsettings" disabled={busy}
            title={t('Fits the piece again with the same settings on the CPU — 0 hub jobs; the figure is assembled again from it')}
            label={refitOn ? `${t('Re-fit (0 hub jobs)')} · ${refitOn}` : t('Re-fit (0 hub jobs)')}
            onClick={() => onRun({ step: 'fit', force: true }, 'fitsettings')} />
        </div>
      )}
    </div>
  )
}
