/**
 * RigLabel — the rig an uploaded model declares ("mixamo" plays the shared clips, "generic" does not): a draft with its
 * own Save (POST /characters/{c}/model3d/rig), which starts nothing.
 */
import { useMemo } from 'react'
import { DetailToolbar } from '../../components/DetailToolbar'
import { useI18n } from '../../i18n/I18nProvider'
import { apiPost } from '../../lib/api'
import { useRecordDraft } from '../../lib/useDraft'

export function RigLabel({ character, signature, stored: rig, disabled, onSaved }: {
  character: string
  /** The model the label belongs to: another one opens its own draft. */
  signature: string
  stored: string
  disabled: boolean
  onSaved: () => void
}) {
  const { t } = useI18n()
  const { draft, set, dirty, saving, save, discard } = useRecordDraft({
    id: `${character}:${signature}`, stored: useMemo(() => ({ rig }), [rig]),
    save: async (changed) => {
      await apiPost(`/characters/${encodeURIComponent(character)}/model3d/rig`, changed)
      return {}
    },
  })
  return (
    <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
      <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
        <span className="ga-hint" style={{ whiteSpace: 'nowrap' }}>{t('Rig')}</span>
        <select className="ga-input" value={draft.rig} disabled={disabled || saving}
          onChange={(e) => set({ rig: e.target.value })}>
          <option value="mixamo">mixamo</option>
          <option value="generic">generic</option>
        </select>
      </label>
      <DetailToolbar inline dirty={dirty} saving={saving} saveDisabled={disabled} onDiscard={discard}
        onSave={() => { void save().then((ok) => { if (ok) onSaved() }) }} />
    </div>
  )
}
