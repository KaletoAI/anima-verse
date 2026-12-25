/**
 * "Take from …" (2026-12-25): another character already has this own-mesh piece finished. One button per such
 * character (`garment.take_from`) copies its pictures and mesh here and fits them on this body on the CPU —
 * POST …/garments/{item}/take-from/{character}, 0 hub jobs, only on this click. A refused fit ends in the refit
 * offer (RefitStoppedOffer), never in a new mesh.
 */
import { useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { ROW } from './garmentStyle'
import type { GarmentInfo } from './useGarment'

export function TakeFromOffer({ character, itemId, garment, busy, onChanged }: {
  character: string
  itemId: string
  garment: GarmentInfo | null
  busy: boolean
  onChanged: () => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [posting, setPosting] = useState(false)
  const donors = garment?.take_from ?? []
  if (!donors.length) return null
  const take = async (from: string) => {
    setPosting(true)
    try {
      await apiPost(`/characters/${encodeURIComponent(character)}/garments/${encodeURIComponent(itemId)}/take-from/${encodeURIComponent(from)}`, {})
      toast(t('Taken from {name} — it is fitted on the CPU now.').replace('{name}', from))
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setPosting(false)
      onChanged()
    }
  }
  return (
    <div data-take-from="" style={{ ...ROW, gap: 8, padding: '4px 8px', borderRadius: 6, border: '1px solid var(--accent, #6aa9ff)' }}>
      <span title={t('The same piece, made for another body. Its pictures and mesh are copied and fitted on this body; a poor fit is refused and spends nothing.')}>
        {t('Another character already has this piece finished.')}
      </span>
      {donors.map(({ character: name }) => (
        <button key={name} type="button" className="ga-btn ga-btn-sm" disabled={busy || posting}
          title={t('Copies the pictures and the mesh of {name} and fits them on this body on the CPU. No hub job.').replace('{name}', name)}
          onClick={() => void take(name)}>
          {t('Take from {name} (CPU, 0 hub jobs)').replace('{name}', name)}
        </button>
      ))}
    </div>
  )
}
