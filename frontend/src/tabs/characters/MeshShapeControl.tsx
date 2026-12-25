/**
 * MeshShapeControl — Ruling A48d: what the piece's mesh is in the Mesh step. Since A168 "Shell from the body" is its
 * own mode on the item (Wardrobe → Mode), so the shape is only SHOWN here: the shape the mode makes, a fit made as the
 * other shape (due — refits on the CPU, 0 hub jobs) and the shell's numbers. For a shell-mode piece the box keeps the
 * shell's offset from the skin (A166), a field of the dialog's one draft (garmentDraft.ts); once saved, only this piece's
 * fit becomes due. "Take from the body" and "Fill holes up to" (A184) live in the
 * Fit settings box (`FitSettings`).
 */
import type { CSSProperties } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { MESH_SHAPE_LABELS, SHELL_OFFSET_HINT, shellChoiceLabel } from './fitSettingsModel'
import type { FitSettingsInfo } from './fitSettingsModel'
import type { GarmentEdit } from './garmentDraft'

const BOX: CSSProperties = {
  display: 'flex', flexDirection: 'column', gap: 3, padding: '4px 8px', flexBasis: '100%',
  border: '1px solid var(--border, #30363d)', borderRadius: 6, fontSize: '0.85em', minWidth: 0,
}

export function MeshShapeControl({ itemId, info, edit }: {
  itemId: string
  info: FitSettingsInfo
  edit: GarmentEdit
}) {
  const { t } = useI18n()
  const shape = info.mesh_shape
  if (!shape) return null
  const offset = shape.resolved === 'shell' ? shape.offset : null

  const pct = (v: number | null | undefined) => (v != null ? `${(v * 100).toFixed(1)} %` : '–')
  return (
    <div style={BOX} role="group" aria-label={t('Mesh shape')} data-mesh-shape-resolved={shape.resolved}>
      <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
        <strong>{t('Mesh shape')}</strong>
        <span>{t(MESH_SHAPE_LABELS[shape.resolved])}</span>
        <span className="ga-hint">{t('set by the mode in the Wardrobe')}</span>
      </div>
      {offset ? (
        <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }} title={t(SHELL_OFFSET_HINT)}
          data-shell-setting="shell_offset">
          <label htmlFor={`shell_offset-${itemId}`}>{t('Shell offset from the skin')}</label>
          <select id={`shell_offset-${itemId}`} className="ga-input" style={{ padding: '1px 4px' }}
            value={String(edit.draft.shell_offset ?? offset.setting)} disabled={edit.saving}
            onChange={(e) => edit.set({ shell_offset: Number(e.target.value) })}>
            {offset.choices.map((v) => (
              <option key={v} value={String(v)}>{shellChoiceLabel(v, offset.default, 'mm', t)}</option>
            ))}
          </select>
          <span className="ga-hint">
            {offset.made != null && offset.made !== offset.setting
              ? t('the shown shell was made at {value}').replace('{value}', `${offset.made} mm`)
              : t('CPU, 0 hub jobs')}
          </span>
        </div>
      ) : null}
      {shape.due ? (
        <span className="ga-hint" data-mesh-shape-due="" style={{ color: 'var(--warning, #d29922)' }}>
          {`${t('The fit was made as {shape}').replace('{shape}', t(MESH_SHAPE_LABELS[shape.made ?? 'as_generated']))} · ${t('Fit due — refits on the CPU, 0 hub jobs')}`}
        </span>
      ) : null}
      {shape.made === 'shell' && shape.shell ? (
        <span className="ga-hint" data-mesh-shape-shell="">
          {`${t('Shell from the body')}: ${shape.shell.shell_faces?.toLocaleString() ?? '–'} △ · ${t('Share inside the body')} ${pct(shape.shell.inside_share)} · ${t('sides coloured from the views within 2 cm')} ${pct(shape.shell.side_colour_within_2cm)}`}
        </span>
      ) : null}
    </div>
  )
}
