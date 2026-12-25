/**
 * ExtensionBonesBox — the "Extension bones" box of ONE stored model: its extension rig's state for the shown tier,
 * then one row per extension group with the model's own switches (Enabled, Flip direction — kept for that model,
 * built by the next rebuild), the Bounce / Weight sliders (live in the viewer while they move) and the group's motion
 * values (character-wide), then the box's one Save for all of it and the rebuild button.
 *
 * Two homes (Ruling A45): the Base body tab, beside the tip panels, acting on the base model — the outfit models
 * built on it take its switches; there the caller passes only the groups WITHOUT a tip panel (`box_groups`): a tip
 * group's light, switch, factors and Rebuild sit in its own tip panel (Ruling A53); and the 3D tab for a character off the base-body pipeline (an animal, a
 * temporary NPC), acting on the served model. The box holds the draft (extensionDraft.ts); the owner sends it.
 */
import type { ExtensionRigDeclaration, SecondaryMotionPayload } from '@anima/scene-render'
import { useEffect, useMemo } from 'react'
import { DetailToolbar } from '../../components/DetailToolbar'
import { useI18n } from '../../i18n/I18nProvider'
import type { Physics } from '../../lib/motionDraft'
import { useDropGoneFields, useRecordDraft } from '../../lib/useDraft'
import { extensionBoxChanges, extensionBoxDraft, motionFieldValid, motionFields, motionValues, needsRebuild, sliderFields } from './extensionDraft'
import type { ExtensionBoxDraft, ExtensionBoxSource, ExtensionChanges } from './extensionDraft'
import { ExtensionMotionFields, MotionSliderRows } from './ExtensionMotionDraft'
import { MotionPreviewHint } from './MotionPreviewHint'
import type { ExtensionRigResult } from './FieldModel3D'
import { StepLight } from './StepRows'
import type { ExtensionGroupLight } from './useBaseBody'

export interface ExtensionBonesBoxProps {
  groups: ExtensionRigDeclaration[]
  /** The extension rig's record of the shown tier. */
  result: ExtensionRigResult | undefined
  tier: 'full' | 'low'
  /** The model the switches belong to; empty = no stored model, the switches rest. */
  signature: string
  /** The model's own switches (`model3d_opts.extension_rig_models[signature]`). */
  switches: Record<string, { enabled?: boolean; flip?: boolean }> | undefined
  /** Switches the model takes from its base model, shown locked (`extension_inherited`). */
  inherited?: Record<string, { enabled: boolean; reason: string }>
  motionDefaults: SecondaryMotionPayload['groups'] | undefined
  motionOverrides: Record<string, Physics> | undefined
  disabled: boolean
  /** A static mesh: the motion values rest. */
  rigless: boolean
  /** Keys the draft to the model, so a model switch starts it afresh. */
  draftKey: string
  /** Stores the changed settings for the model `signature`; throws when nothing was stored. */
  onSave: (changes: ExtensionChanges) => Promise<unknown>
  /** Read the settings again, after a save. */
  onSaved: () => unknown
  /** Given: the Bounce / Weight sliders sit in the box (else beside the viewer, the 3D tab's); it gets the values that
   *  are not stored yet for the viewer, null when there are none. */
  onPreview?: (id: string, values: Physics | null) => void
  /** One light per group (Base body tab, Ruling A49): its build state and the reason in plain words. */
  lights?: Record<string, ExtensionGroupLight>
  /** A line under the state, e.g. "Saved — not built yet …". */
  note?: string
  /** Given: the box is a framed group with this legend, like the tip panels it sits beside (Base body tab); the
   *  state line then starts with the tier. Absent: the section around it carries the title (3D tab). */
  legend?: string
  rebuild?: { label: string; title?: string; disabled: boolean; primary?: boolean; onClick: () => void } | null
}

export function ExtensionBonesBox({ groups, result, tier, signature, switches, inherited,
  motionDefaults, motionOverrides, disabled, rigless, draftKey, onSave, onSaved, onPreview, lights, note,
  legend, rebuild }: ExtensionBonesBoxProps) {
  const { t } = useI18n()
  const sliders = !!onPreview
  const source: ExtensionBoxSource = { groups, switches, motionDefaults, motionOverrides, sliders }
  // A poll brings new objects with the same values.
  const storedKey = JSON.stringify(extensionBoxDraft(source))
  const stored = useMemo(() => JSON.parse(storedKey) as ExtensionBoxDraft, [storedKey])
  const { draft, set, dirty, saving, save, discard } = useRecordDraft({
    id: draftKey, stored,
    save: async (changed) => {
      const changes = extensionBoxChanges(changed, stored, source)
      if (Object.keys(changes).length) await onSave(changes)
      return needsRebuild(changes) ? { message: t('Saved — takes effect after the extension bones are rebuilt') } : {}
    },
  })
  useDropGoneFields(draft, stored, set)
  const motionOf = (id: string) => draft['motion:' + id] as Record<string, string> | undefined
  const invalid = groups.some((group) => {
    const values = motionOf(group.id)
    return !!values && motionFields(group.controls).some((key) => !motionFieldValid(key, values[key] ?? ''))
  })
  const resting = disabled || saving
  const store = () => { if (!invalid && !resting) void save().then((ok) => { if (ok) onSaved() }) }
  const sliderKeys = JSON.stringify(Object.fromEntries(groups.map((group) => [group.id, sliderFields(group.controls)])))
  useEffect(() => {
    for (const [id, keys] of Object.entries(JSON.parse(sliderKeys) as Record<string, string[]>)) {
      const now = draft['motion:' + id] as Record<string, string> | undefined
      const was = stored['motion:' + id] as Record<string, string> | undefined
      onPreview?.(id, now && was && keys.some((key) => now[key] !== was[key])
        ? Object.fromEntries(keys.map((key) => [key, Number(now[key])])) : null)
    }
  }, [draft, onPreview, sliderKeys, stored])
  useEffect(() => () => { for (const id of Object.keys(JSON.parse(sliderKeys) as object)) onPreview?.(id, null) }, [onPreview, sliderKeys])
  const tierLabel = tier === 'low' ? t('Distance') : t('Full')
  if (!groups.length) return <div className="ga-hint">{t('No extension bones on this model.')}</div>
  return (
    <fieldset className={`ga-form ga-ext-panel${legend ? ' ga-model3d-group' : ''}`}>
      {legend ? <legend>{legend}</legend> : null}
      <div className="ga-hint" aria-live="polite">
        <strong>{legend ? tierLabel : `${t('Extension bones')} · ${tierLabel}`}: </strong>
        {t(result?.status === 'applied' ? 'Applied'
          : result?.status === 'failed' ? 'Failed'
          : result?.status === 'not_found' ? 'Geometry not found'
          : result?.status === 'none_applicable' ? 'No applicable groups'
          : 'Not processed')}
        {result?.reason ? ` · ${result.reason}` : ''}
        {result?.metrics ? (
          <details>
            <summary>{t('Metrics')}</summary>
            <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
              {JSON.stringify(result.metrics, null, 2)}
            </pre>
          </details>
        ) : null}
      </div>
      {note ? <div className="ga-hint">{note}</div> : null}

      {groups.map((group) => {
        // An outfit model on the base body: a group the base switched off
        // is off here too, whatever this model's own switch says.
        const locked = inherited?.[group.id]
        const motion = motionOf(group.id)
        const defaults = motionDefaults?.[group.id] as unknown as Physics | undefined
        const setMotion = (values: Record<string, string>) => set({ ['motion:' + group.id]: values })
        const light = lights?.[group.id]
        return (
          <div key={group.id} className="ga-ext-row">
            <strong>{group.id}</strong>
            {light ? (
              <span className="ga-ext-light" data-light={light.light}
                title={light.detail ? `${t('Build record')}: ${light.detail}` : undefined}>
                <StepLight light={light.light} /> <strong>{t(light.state)}</strong>
                {light.reason ? <> — {t(light.reason)}</> : null}
                {light.detail && light.light === 'red' ? <span className="ga-hint"> ({light.detail})</span> : null}
              </span>
            ) : null}
            <label title={locked ? t(locked.reason) : undefined}>
              <input type="checkbox" disabled={resting || !signature || !!locked}
                checked={!locked && draft['enabled:' + group.id] !== false}
                onChange={(event) => set({ ['enabled:' + group.id]: event.target.checked })} />
              {' '}{t('Enabled')} <MotionPreviewHint field="enabled" />
              {locked ? <span className="ga-hint" style={{ marginLeft: 4 }}>{t(locked.reason)}</span> : null}
            </label>
            {group.op === 'appendage_chain' ? (
              <label>
                <input type="checkbox" disabled={resting || !signature}
                  checked={draft['flip:' + group.id] === true}
                  onChange={(event) => set({ ['flip:' + group.id]: event.target.checked })} />
                {' '}{t('Flip direction')} <MotionPreviewHint field="flip" />
              </label>
            ) : null}
            {sliders && motion && sliderFields(group.controls).length ? (
              <div className="ga-ext-sliders">
                <MotionSliderRows values={motion} controls={group.controls} disabled={resting || rigless} onChange={setMotion} />
              </div>
            ) : null}
            {motion && defaults ? <ExtensionMotionFields values={motion} defaults={motionValues(defaults, undefined, sliders)}
              controls={group.controls} disabled={resting || rigless} onChange={setMotion} onEnter={store} /> : null}
          </div>
        )
      })}
      <DetailToolbar inline dirty={dirty} saving={saving} disabled={disabled} saveDisabled={invalid}
        onSave={store} onDiscard={discard} />
      <div className="ga-ext-row">
        {rebuild ? (
          <button type="button" className={`ga-btn ga-btn-sm${rebuild.primary ? ' ga-btn-primary' : ''}`}
            disabled={rebuild.disabled || dirty} title={dirty ? t('Save or discard your edits first') : rebuild.title} onClick={rebuild.onClick}>{rebuild.label}</button>
        ) : null}
        <span className="ga-hint">{t('Enabled and flip belong to this model; they take effect after rebuilding its extension bones.')}</span>
      </div>
    </fieldset>
  )
}
