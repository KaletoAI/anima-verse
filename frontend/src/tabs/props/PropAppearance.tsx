import { Field } from '@anima/player-ui'
import { PropAreasPanel } from './PropAreasPanel'
import { WaterPanel } from './WaterPanel'
import { LIGHT_PRESETS } from './usePropWorkspace'
import type { PropLight } from './propTypes'
import type { PropWorkspace } from './usePropWorkspace'

export function PropAppearance({ workspace }: { workspace: PropWorkspace }) {
  const { shownVariant, t, lightPreset, setPlacing, queueVariant, variant, light,
    editLight, placing, shownHasMesh, previewFile, drawKind, armPlacing,
    variants, waterController, setDrawKind, prop, serverVariants, variantMax,
    reloadKey, variantAreas, areasFailed, areaTools, meshesChanged,
    beforeImmediate, prepareVariantOperation, setMobilePane, dirtyCount } = workspace
  return <div className="ga-form prop-area-content">
    <h3>{t("Appearance")}</h3>
    <p className="ga-hint">{t("Light belongs to the shared draft. Surfaces and water apply immediately.")}</p>
          {shownVariant && <fieldset className="prop-editor-fields" disabled={!!previewFile}>
            <div className="ga-form-section-label">{t('Prop light')}</div>
            <Field label={t('Light preset')}>
              <select className="ga-input" value={lightPreset} onChange={(e) => {
                const preset = LIGHT_PRESETS.find((p) => p.name === e.target.value)
                setPlacing(null)
                queueVariant(variant, { light: e.target.value === '' ? null : {
                  ...(preset?.light || light || LIGHT_PRESETS[0].light),
                  points: light?.points || [[0.5, 0.9, 0.5]],
                } })
              }}>
                <option value="">{t('None')}</option>
                {LIGHT_PRESETS.map((p) => <option key={p.name} value={p.name}>{t(p.name)}</option>)}
                <option value="Custom">{t('Custom')}</option>
              </select>
            </Field>
            {light && <>
              <div className="ga-form-row">
                <Field label={t('Color')}><input type="color" value={light.color}
                  onChange={(e) => editLight({ color: e.target.value })} /></Field>
                {([
                  ['intensity', 'Intensity', 0.05, 100, 0.05],
                  ['range_m', 'Range (m)', 0.5, 40, 0.1],
                  ['glow_m', 'Halo size (m)', 0, 2, 0.01],
                ] as const).map(([key, label, min, max, step]) => <Field key={key} label={t(label)}>
                  <input className="ga-input" type="number" min={min} max={max} step={step} value={light[key]}
                    onChange={(e) => { if (e.target.value !== '' && Number.isFinite(e.target.valueAsNumber))
                      editLight({ [key]: Math.min(max, Math.max(min, e.target.valueAsNumber)) }) }} />
                </Field>)}
              </div>
              <div className="ga-form-row">
                <Field label={t('Flicker')}><select className="ga-input" value={light.flicker}
                  onChange={(e) => editLight({ flicker: e.target.value as PropLight['flicker'] })}>
                  <option value="none">{t('None')}</option><option value="candle">{t('Candle')}</option><option value="fire">{t('Fire')}</option>
                  <option value="neon">{t('Neon')}</option><option value="pulse">{t('Pulse')}</option><option value="buzz">{t('Failing tube')}</option>
                </select></Field>
                <Field label={t('When')}><select className="ga-input" value={light.when}
                  onChange={(e) => editLight({ when: e.target.value as PropLight['when'] })}>
                  <option value="always">{t('Always')}</option><option value="night">{t('Night')}</option>
                </select></Field>
              </div>
              <div className="ga-form-row">
                <Field label={t('Kind')}><select className="ga-input" value={light.kind ?? 'omni'}
                  onChange={(e) => {
                    if (e.target.value === 'spot') editLight({ kind: 'spot', dir_deg: light.dir_deg ?? 0, pitch_deg: light.pitch_deg ?? -90, cone_deg: light.cone_deg ?? 60 })
                    else editLight({ kind: 'omni', dir_deg: undefined, pitch_deg: undefined, cone_deg: undefined })
                  }}>
                  <option value="omni">{t('All around')}</option><option value="spot">{t('Spot')}</option>
                </select></Field>
                <Field label={t('Lamps')}><input className="ga-input" type="number" min={1} max={Math.min(3, light.points.length)} step={1}
                  value={light.lamps ?? 1} title={t('Real lights the points are split into (needs as many points)')}
                  onChange={(e) => { if (Number.isFinite(e.target.valueAsNumber))
                    editLight({ lamps: Math.min(3, light.points.length, Math.max(1, Math.round(e.target.valueAsNumber))) }) }} /></Field>
                {light.kind === 'spot' && ([
                  ['dir_deg', 'Direction (°)', 0, 359, 1],
                  ['pitch_deg', 'Pitch (°)', -90, 90, 1],
                  ['cone_deg', 'Cone (°)', 10, 120, 1],
                ] as const).map(([key, label, min, max, step]) => <Field key={key} label={t(label)}>
                  <input className="ga-input" type="number" min={min} max={max} step={step} value={light[key] ?? (key === 'cone_deg' ? 60 : key === 'pitch_deg' ? -90 : 0)}
                    onChange={(e) => { if (e.target.value !== '' && Number.isFinite(e.target.valueAsNumber))
                      editLight({ [key]: Math.min(max, Math.max(min, e.target.valueAsNumber)) }) }} />
                </Field>)}
              </div>
              {light.kind === 'spot' && <p className="ga-hint">{t('Direction is relative to the prop: 0° = its front, 90° = its right side. Pitch −90° shines straight down.')}</p>}
              <div className="ga-form-section-label">{t('Light points')} ({light.points.length})</div>
              {light.points.map((point, idx) => <div key={idx} style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                <span style={{ minWidth: '1.5em' }}>{idx + 1}</span>
                {(['u', 'v', 'w'] as const).map((axis, i) => <input key={axis} className="ga-input" style={{ width: '6em' }}
                  type="number" min={-0.5} max={2} step={0.01} value={point[i]}
                  aria-label={`${t('Light points')} ${idx + 1} ${axis}`} title={axis}
                  onChange={(e) => {
                    if (e.target.value === '' || !Number.isFinite(e.target.valueAsNumber)) return
                    const next = [...point] as PropLight['points'][number]
                    next[i] = Math.min(2, Math.max(-0.5, e.target.valueAsNumber))
                    editLight({ points: light.points.map((p, j) => (j === idx ? next : p)) })
                  }} />)}
                <button type="button" className={`ga-btn ga-btn-sm${placing === `light:${idx}` ? ' ga-btn-primary' : ''}`}
                  disabled={!shownHasMesh || !!previewFile || !!drawKind}
                  onClick={() => armPlacing(`light:${idx}`)}>{placing === `light:${idx}` ? t('Click the model…') : t('Place in viewer')}</button>
                <button type="button" className="ga-btn ga-btn-sm" disabled={light.points.length < 2}
                  onClick={() => { setPlacing(null); const points = light.points.filter((_, j) => j !== idx)
                    editLight({ points, ...(light.lamps && light.lamps > points.length ? { lamps: points.length } : {}) }) }}>{t('Remove')}</button>
              </div>)}
              <button type="button" className="ga-btn ga-btn-sm" disabled={light.points.length >= 24}
                onClick={() => {
                  const n = light.points.length
                  editLight({ points: [...light.points, [0.5, 0.9, 0.5]] })
                  if (shownHasMesh && !previewFile && !drawKind) armPlacing(`light:${n}`)
                }}>+ {t('Add light point')}</button>
            </>}
            <button type="button" className="ga-btn ga-btn-sm" onClick={() => {
              for (const v of variants) queueVariant(v.index, { light: light ? { ...light, points: light.points.map((p) => [...p] as PropLight['points'][number]) } : null })
            }}>{t('Apply to all variants')}</button>
          </fieldset>}
    {previewFile && <p role="status" className="ga-hint">{t("Historical mesh preview: light, surface and water editing are locked. Return to the published model in the preview.")}</p>}
    <fieldset className="prop-editor-fields" disabled={!!previewFile}>

    {dirtyCount > 0 && <button type="button" className="ga-btn" onClick={async () => {
      if (await beforeImmediate(t("Use water tools"))) await meshesChanged()
    }}>{t("Save draft & use water tools")}</button>}
    <fieldset className="prop-editor-fields" disabled={dirtyCount > 0}>
          {shownVariant && shownHasMesh && <WaterPanel controller={waterController} onPlace={() => {
            setPlacing(null)
            setDrawKind('')
            setMobilePane('preview')
          }} />}
    </fieldset>
          {shownHasMesh ? (
            <PropAreasPanel
              prop={prop}
              variant={variant}
              variants={serverVariants}
              variantMax={variantMax}
              reloadKey={reloadKey}
              // The areas of the OPEN variant, read once above — the panel
              // lists and splits exactly the file the preview shows.
              info={variantAreas}
              infoFailed={areasFailed}
              // The one 3D view (V11): the panel has none of its own, it
              // switches the preview in the column beside it and shares its
              // call lock.
              tools={areaTools}
              prepareVariantOperation={prepareVariantOperation}
              onVariantsChanged={() => { void meshesChanged() }}
            />
          ) : null}
    </fieldset>
    {!shownHasMesh && <p className="ga-hint">{t("Surfaces and water require a model of this variant.")}</p>}
  </div>
}
