/**
 * HairLiveControls — the settings of a HairDeck or HAAR hairstyle that change its 3D preview, compact BESIDE the
 * viewer (FieldHairstyles passes them as the viewer's toolbar; Task UI4, the user's checklist points 2 and 4).
 * HAAR hair has no placement (its strands are registered on the head; strand-hair spec § 6.3.4): the group is
 * hidden, colour and motion stay.
 *
 * Every slider acts on the preview WHILE it is dragged. The values are part of the hairstyle's one draft
 * (hairstyleDraft.ts; FieldHairstyles owns it, its Save and the preview): nothing is stored here. What a save made due
 * is written in the group (`settingDue`: "Saved, not applied — Re-fit applies it (no hub job)").
 *
 * - Placement: forward shift (mm), up/down (mm, Ruling A85), forward tilt (°; back −15 … forward +30), hair width (×);
 *   each row's Auto makes that value automatic (null), Automatic all four. Hovering a shift slider draws its
 *   centimetre ruler and the shift in the preview (`onRuler('forward' | 'up')`).
 * - Colour: a manual hair colour, Automatic clears it.
 * - Cut (HAAR only, Ruling A71): Length — the whole length, a maximum length (cm) or where the hair ends on the body
 *   (chin / shoulder / shoulder blades / mid back / waist) — and Ends, the soft tip (cm; Auto = the fit's default).
 *   The preview cuts the uncut cards live with the server's rule (`hairCut.ts`); after the Save the fit reads due —
 *   Re-fit cuts on the CPU (no hub job).
 * - Motion: Swing (a fit input) and Stiffness, which acts on the motion only: nothing becomes due. The preview runs the
 *   game's per-strand sim (strand-hair spec § 6.2.5): Stiffness acts on it live while dragged (`setStiffness`); the
 *   group's hint says whether the strands swing (`strandPreviewState`, `STRAND_PREVIEW_HINTS`).
 */
import type { CSSProperties, ReactNode } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { sameValue } from '../../lib/recordDraft'
import { CUT_AT_LABELS, STRAND_PREVIEW_HINTS, cutLabel, jobsLabel, settingDue } from './hairstylesModel'
import type { StepInput, StrandPreviewState } from './hairstylesModel'
import { normaliseCut } from './hairCut'
import type { HaarCutPanel, HairCut } from './hairCut'
import { PLACEMENT_KEYS, automaticKnown, shownColour, shownPlacement } from './hairstyleDraft'
import type { HairstyleDraft, PlacementKey } from './hairstyleDraft'
import type { HairDeckPanel } from './useGarment'
import { Swatch } from './HairstyleParts'

const GROUP: CSSProperties = { display: 'flex', flexDirection: 'column', gap: 2, padding: '4px 8px 6px' }
const BTN_ROW: CSSProperties = { display: 'flex', gap: 4, flexWrap: 'wrap', alignItems: 'center' }
const DUE: CSSProperties = { color: 'var(--warning, #d29922)', fontSize: 10, overflowWrap: 'anywhere' }

function Slider({ label, value, shown, min, max, step, disabled, title, onChange, onFocus, onBlur, onAuto,
  autoLabel = 'Auto', autoTitle }: {
  label: string
  value: number
  shown: string
  min: number
  max: number
  step: number
  disabled: boolean
  title: string
  onChange: (v: number) => void
  onFocus?: () => void
  onBlur?: () => void
  /** The row's own "Auto" (back to automatic for this value only); absent = no button, null = shown disabled. */
  onAuto?: (() => void) | null
  autoLabel?: string
  autoTitle?: string
}) {
  return (
    <label className="ga-model3d-slider" title={title} style={{ gap: 0, fontSize: 10 }}
      onMouseEnter={onFocus} onMouseLeave={onBlur}>
      <span style={{ display: 'flex', justifyContent: 'space-between', gap: 4, alignItems: 'center' }}>
        <span>{label}</span>
        <span style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
          <span style={{ fontVariantNumeric: 'tabular-nums' }}>{shown}</span>
          {onAuto !== undefined ? (
            <button type="button" className="ga-btn ga-btn-sm" disabled={disabled || !onAuto} title={autoTitle}
              style={{ fontSize: 9, padding: '0 4px', lineHeight: '14px' }}
              onClick={(e) => { e.preventDefault(); onAuto?.() }}>{autoLabel}</button>
          ) : null}
        </span>
      </span>
      <input type="range" min={min} max={max} step={step} value={value} disabled={disabled}
        onFocus={onFocus} onBlur={onBlur} onChange={(e) => onChange(Number(e.target.value))} />
    </label>
  )
}

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="ga-fieldset ga-model3d-group" style={GROUP}>
      <span className="ga-fieldset-title" style={{ margin: 0, fontSize: 11 }}>{title}</span>
      {children}
    </div>
  )
}

export function HairLiveControls({ mode = 'hairdeck', hd, draft, stored, onChange, info, busy, previewSwings, strandIssue,
  cutPanel = null, cutLive = false, onRuler }: {
  /** The hairstyle's mode: HAAR hides the placement and names its own colour sources. */
  mode?: 'hairdeck' | 'haar'
  hd: HairDeckPanel
  draft: HairstyleDraft
  stored: HairstyleDraft
  onChange: (patch: Partial<HairstyleDraft>) => void
  /** The hair GET: what a save made due. */
  info: StepInput
  /** A hair step runs or a save is in flight: nothing is edited meanwhile. */
  busy: boolean
  /** `swings`: the preview runs every strand, the Stiffness drag acts on it; `swing_off`: Swing is off, the hair
   *  stays still; `no_preview`: there is no fitted hair to preview yet (`strandPreviewState`). */
  previewSwings: StrandPreviewState
  /** Why the strands do not swing although they should (no record for this fit, loading) — shown instead of
   *  the `swings` hint; null otherwise. */
  strandIssue?: string | null
  /** HAAR: the Cut control's block of the hair GET (`haar.cut`); null hides the group. */
  cutPanel?: HaarCutPanel | null
  /** The preview can cut live (the uncut cards of the shown fit are loaded). */
  cutLive?: boolean
  /** A shift ruler is wanted in the preview (its slider is hovered or focused): forward, up/down or none. */
  onRuler: (which: 'forward' | 'up' | null) => void
}) {
  const { t } = useI18n()
  const p = hd.placement
  const chains = hd.chains
  const edited = (...keys: Array<keyof HairstyleDraft>) => keys.some((key) => !sameValue(draft[key], stored[key]))
  const cur = shownPlacement(draft, p)
  const lim = p.limits
  /** A row's Auto; null when the row is automatic. */
  const autoOf = (key: PlacementKey) => (draft[key] === null ? null : () => onChange({ [key]: null }))
  const autoTitle = t('This value back to automatic')
  const autoLabel = t('Auto')
  /** The value beside a slider; "auto" alone while the automatic value is only found by the next fit. */
  const shownAs = (key: PlacementKey, text: string) => (draft[key] !== null ? text
    : automaticKnown(key, p) ? `${text} ${t('auto')}` : t('auto'))
  const placementDue = settingDue('placement', info, t)
  const colourDue = settingDue('colour', info, t)
  const swingDue = settingDue('swing', info, t)
  const cutDue = settingDue('cut', info, t)
  const cutCur = draft.cut
  const cutLimits = cutPanel?.limits ?? { max_cm: [3, 150] as [number, number], ends_cm: [0.5, 12] as [number, number] }
  const autoEnds = cutPanel?.auto_ends_cm ?? 3
  const cutMode = cutCur.at ? `at:${cutCur.at}` : cutCur.max_cm != null ? 'max' : 'full'
  const editCut = (patch: HairCut, drop?: 'max_cm' | 'at' | 'ends_cm') => {
    const next: HairCut = { ...cutCur, ...patch }
    if (drop) delete next[drop]
    onChange({ cut: normaliseCut(next) })
  }
  const landmarkTitle = (at: string) => {
    const y = cutPanel?.landmarks?.[at]
    return y != null ? `${t(CUT_AT_LABELS[at] ?? at)} · ${Math.round(y * 100)} cm` : t(CUT_AT_LABELS[at] ?? at)
  }
  const mm = (m: number) => `${m >= 0 ? '+' : ''}${(m * 1000).toFixed(0)} mm`
  const haar = mode === 'haar'
  const inUse = hd.colour.target ? `${t('Manual')} ${hd.colour.target}`
    : hd.colour.profile ? `${t('Profile colour')} (${hd.colour.profile.name})`
      : haar ? t('None named — the cards stay plain') : t("HairDeck's own")

  return (
    <>
      {haar ? null : (
        <Group title={t('Placement')}>
          <Slider label={t('Forward shift')} value={Math.round(cur.forward_m * 1000)}
            shown={shownAs('forward_m', mm(cur.forward_m))}
            min={-Math.round(lim.forward_m * 1000)} max={Math.round(lim.forward_m * 1000)} step={1} disabled={busy}
            title={t('Moves the hair forward (+) or back (−). The cyan line in the preview is this shift, the ruler beside it has a tick per centimetre.')}
            onChange={(v) => onChange({ forward_m: v / 1000 })} onFocus={() => onRuler('forward')} onBlur={() => onRuler(null)}
            onAuto={autoOf('forward_m')} autoLabel={autoLabel} autoTitle={autoTitle} />
          <Slider label={t('Up / down')} value={Math.round(cur.up_m * 1000)}
            shown={shownAs('up_m', mm(cur.up_m))}
            min={-Math.round(lim.up_m * 1000)} max={Math.round(lim.up_m * 1000)} step={1} disabled={busy}
            title={t('Moves the hair up (+) or down (−). The cyan line in the preview is this shift, the ruler beside it has a tick per centimetre. Automatic = no shift.')}
            onChange={(v) => onChange({ up_m: v / 1000 })} onFocus={() => onRuler('up')} onBlur={() => onRuler(null)}
            onAuto={autoOf('up_m')} autoLabel={autoLabel} autoTitle={autoTitle} />
          <Slider label={t('Forward tilt')} value={cur.tilt_deg}
            shown={shownAs('tilt_deg', `${cur.tilt_deg.toFixed(1)}°`)}
            min={lim.tilt_deg[0]} max={lim.tilt_deg[1]} step={0.5} disabled={busy}
            title={t('Pitches the hair forward (+, up to 30°) or back (−, up to 15°) about the point the fit turned it about. Automatic brings the front hairline to the brow line.')}
            onChange={(v) => onChange({ tilt_deg: v })} onAuto={autoOf('tilt_deg')} autoLabel={autoLabel} autoTitle={autoTitle} />
          <Slider label={t('Hair width')} value={cur.width_scale}
            shown={shownAs('width_scale', `${cur.width_scale.toFixed(2)}×`)}
            min={lim.width_scale[0]} max={lim.width_scale[1]} step={0.05} disabled={busy}
            title={t('Scales how far the hair reaches out beyond the sides of the head; 1 = as generated. The hairline stays.')}
            onChange={(v) => onChange({ width_scale: v })} onAuto={autoOf('width_scale')} autoLabel={autoLabel} autoTitle={autoTitle} />
          <div style={BTN_ROW}>
            <button type="button" className="ga-btn ga-btn-sm" disabled={busy || PLACEMENT_KEYS.every((key) => draft[key] === null)}
              title={t('All four values back to automatic')}
              onClick={() => onChange({ forward_m: null, tilt_deg: null, width_scale: null, up_m: null })}>
              {t('Automatic')}
            </button>
          </div>
          {edited(...PLACEMENT_KEYS) ? <span className="ga-hint" style={{ fontSize: 10 }}>
            {t('Preview only (without the push-out) — Save stores it, Re-fit applies it ({cost})')
              .replace('{cost}', jobsLabel(info.step_jobs?.fit ?? 0, t))}</span>
            : placementDue ? <span style={DUE}>{placementDue}</span> : null}
        </Group>
      )}

      <Group title={t('Colour')}>
        <div style={BTN_ROW}>
          <input type="color" value={shownColour(draft.colour, hd)} disabled={busy} aria-label={t('Hair colour')}
            style={{ width: 34, height: 22, padding: 0, border: 'none', background: 'none' }}
            onChange={(e) => onChange({ colour: e.target.value.toLowerCase() })} />
          <button type="button" className="ga-btn ga-btn-sm" disabled={busy || !draft.colour}
            title={t('Back to automatic')} onClick={() => onChange({ colour: '' })}>
            {t('Automatic')}
          </button>
        </div>
        <span className="ga-hint" style={{ fontSize: 10 }}
          title={!haar && hd.colour.auto ? `${t("HairDeck's own")} ${hd.colour.auto}` : undefined}>
          {t('In use')}: {hd.colour.target ? <Swatch hex={hd.colour.target} /> : null} {inUse}
        </span>
        {edited('colour') ? <span className="ga-hint" style={{ fontSize: 10 }}>{t('Preview only — Save keeps it')}</span>
          : colourDue ? <span style={DUE}>{colourDue}</span> : null}
      </Group>

      {haar && cutPanel ? (
        <Group title={t('Cut')}>
          <label className="ga-model3d-slider" style={{ gap: 0, fontSize: 10 }}
            title={t('Where every strand ends: the whole length, a maximum length from the root, or a height on the body. The preview cuts live; Save keeps it, Re-fit applies it (no hub job).')}>
            <span>{t('Length')}</span>
            <select className="ga-input" value={cutMode} disabled={busy} aria-label={t('Length')}
              style={{ fontSize: 11, padding: '1px 2px' }}
              onChange={(e) => {
                const v = e.target.value
                if (v === 'full') editCut({}, 'max_cm')
                else if (v === 'max') {
                  const fallback = Math.min(cutLimits.max_cm[1], Math.max(cutLimits.max_cm[0], 40))
                  onChange({ cut: normaliseCut({ max_cm: cutCur.max_cm ?? fallback, ends_cm: cutCur.ends_cm }) })
                } else onChange({ cut: normaliseCut({ at: v.slice(3), ends_cm: cutCur.ends_cm }) })
              }}>
              <option value="full">{t('Full length')}</option>
              <option value="max">{t('Max length')}</option>
              <optgroup label={t('Ends at')}>
                {(cutPanel.at ?? []).map((at) => (
                  <option key={at} value={`at:${at}`}>{landmarkTitle(at)}</option>
                ))}
              </optgroup>
            </select>
          </label>
          {cutMode === 'max' ? (
            <Slider label={t('Max length')} value={cutCur.max_cm ?? 40} shown={`${cutCur.max_cm ?? 40} cm`}
              min={cutLimits.max_cm[0]} max={cutLimits.max_cm[1]} step={1} disabled={busy}
              title={t('Every strand is cut at this length from its root (along the strand); shorter strands stay.')}
              onChange={(v) => editCut({ max_cm: v })} />
          ) : null}
          <Slider label={t('Ends')} value={cutCur.ends_cm ?? autoEnds}
            shown={`${cutCur.ends_cm ?? autoEnds} cm` + (cutCur.ends_cm == null ? ` ${t('auto')}` : '')}
            min={cutLimits.ends_cm[0]} max={cutLimits.ends_cm[1]} step={0.5} disabled={busy}
            title={t('How long the soft tip of each strand is: shorter removes more of the thin tail (a blunter cut), longer keeps wispier ends. Auto = {n} cm.').replace('{n}', String(autoEnds))}
            onChange={(v) => editCut({ ends_cm: v })} />
          <div style={BTN_ROW}>
            <button type="button" className="ga-btn ga-btn-sm" disabled={busy || !Object.keys(cutCur).length}
              title={t('Back to automatic')} onClick={() => onChange({ cut: {} })}>
              {t('Automatic')}
            </button>
          </div>
          <span className="ga-hint" style={{ fontSize: 10 }}>
            {t('In use')}: {cutPanel.built ? cutLabel(cutPanel.built, autoEnds, t) : t('not cut yet — the next fit cuts it')}
          </span>
          {edited('cut')
            ? <span className="ga-hint" style={{ fontSize: 10 }}>{cutLive ? t('Preview only — Save keeps it')
              : t('No live preview for this fit — Save, then Re-fit shows it')}</span>
            : cutDue ? <span style={DUE}>{cutDue}</span> : null}
        </Group>
      ) : null}

      {chains ? (
        <Group title={t('Motion')}>
          <label style={{ display: 'flex', gap: 6, alignItems: 'center', fontSize: 11, cursor: 'pointer' }}
            title={haar ? t('Swing on: every strand swings with motion. Nothing is due after the save.')
              : t('Swing on: the hair swings with motion but may touch the shoulders more. After the save, Re-fit binds the hair to its spring chains (no hub job).')}>
            <input type="checkbox" checked={draft.swing}
              disabled={busy || (!haar && chains.fitted && chains.count === 0 && !draft.swing)}
              onChange={(e) => onChange({ swing: e.target.checked })} />
            {t('Swing')}
            {haar ? null : (
              <span className="ga-hint" style={{ fontSize: 10 }}>
                {chains.fitted ? (chains.count ? t('{n} spring chains').replace('{n}', String(chains.count))
                  : t('no spring chains')) : t('chains after the next fit')}
              </span>
            )}
          </label>
          {swingDue && !edited('swing') ? <span style={DUE}>{swingDue}</span> : null}
          <Slider label={t('Stiffness')} value={draft.stiffness}
            shown={`${draft.stiffness.toFixed(1)}×`} min={chains.limits[0]} max={chains.limits[1]}
            step={0.1} disabled={busy || !draft.swing}
            title={t('Higher stiffness springs back faster. It changes the motion only — nothing is re-fitted.')}
            onChange={(v) => onChange({ stiffness: v })} />
          <div style={BTN_ROW}>
            <button type="button" className="ga-btn ga-btn-sm" disabled={busy || draft.stiffness === 1}
              onClick={() => onChange({ stiffness: 1 })}>
              {t('Reset')}
            </button>
          </div>
          <span className="ga-hint" style={{ fontSize: 10 }}>
            {previewSwings === 'swings' && strandIssue ? strandIssue : t(STRAND_PREVIEW_HINTS[previewSwings])}
          </span>
        </Group>
      ) : null}
    </>
  )
}
