/**
 * BaseBodyHair — the Base body tab's "Hair" sub-tab (user 2026-12-08: the hair belongs to the plain body, not to the
 * Figure tab, and beside the collision capsules — hair should collide). Only renders what the figure payload already
 * carries (`GET …/figure?plain=1`, the rest of that answer):
 *
 * - a temporary NPC (`free_text`): its hair is the Hair field of the Appearance tab, worn by the plain body —
 *   "Hair (in the plain body): {hair} — …" or "Hair: bald — …", and "Read from the profile picture" (POST
 *   …/hair/npc-from-picture: one vision call, the field SAVED, the NPC re-finished like after a Hair edit);
 * - any other character: the worn hairstyle (`hair`) as one step row — its name, the mode, the state light
 *   (`hairState`) — with ↗ Hairstyles, where hairstyles are worn, made and set, and on a failure ↗ Figure, whose
 *   Build runs it again; without a worn hairstyle a hint and ↗ Hairstyles.
 */
import { useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { HAIR_MODE_LABELS, hairState } from './figureModel'
import type { FigurePayload, HairMode } from './figureModel'
import { StepRowView } from './StepRows'
import { Loading } from '@anima/player-ui'

const BUTTONS = { display: 'flex', gap: 6, flexWrap: 'wrap' as const }

export function BaseBodyHair({ character = '', figure, onOpenHairstyles, onOpenFigure, onChanged }: {
  character?: string
  figure: FigurePayload | null
  onOpenHairstyles?: () => void
  onOpenFigure?: () => void
  /** The NPC's Hair field was saved: reload the payload. */
  onChanged?: () => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [reading, setReading] = useState(false)
  if (!figure) return <Loading small />
  if (figure.free_text) {
    const read = async () => {
      setReading(true)
      try {
        const answer = await apiPost<{ hair: string }>(`/characters/${encodeURIComponent(character)}/hair/npc-from-picture`, {})
        toast(t('Hair saved: {hair}').replace('{hair}', answer.hair), 'success')
        onChanged?.()
      } catch (e) {
        toast(`${t('Error')}: ${e instanceof Error ? e.message : String(e)}`, 'error')
      } finally {
        setReading(false)
      }
    }
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        <div className="ga-hint">{figure.free_text.hair
          ? t('Hair (in the plain body): {hair} — the Hair field of the Appearance tab.').replace('{hair}', figure.free_text.hair)
          : t('Hair: bald — the Hair field of the Appearance tab names none.')}</div>
        {character ? (
          <div style={BUTTONS}>
            <button type="button" className="ga-btn ga-btn-sm" disabled={reading} onClick={() => { void read() }}
              title={t('One vision LLM call reads the hair off the profile picture and saves it in the Hair field; the plain body is built again with it (hub jobs)')}>
              {reading ? t('Reading…') : t('Read from the profile picture')}
            </button>
          </div>
        ) : null}
      </div>
    )
  }
  const hairstyles = onOpenHairstyles ? (
    <button type="button" className="ga-btn ga-btn-sm" onClick={onOpenHairstyles}
      title={t('Hairstyles are worn, made and set in the Hairstyles tab')}>↗ {t('Hairstyles')}</button>
  ) : null
  const hair = figure.hair
  if (!hair) {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        <div className="ga-hint">{t('No hairstyle worn.')}</div>
        {hairstyles ? <div style={BUTTONS}>{hairstyles}</div> : null}
      </div>
    )
  }
  const cell = hairState(hair, t)
  return (
    <StepRowView row={{ name: hair.name || t('Hair'), light: cell.light, state: cell.text, reason: cell.sub || '' }}
      aside={<span className="ga-hint">· {t(HAIR_MODE_LABELS[hair.mode as HairMode] || hair.mode)}</span>}>
      <div style={BUTTONS}>
        {hairstyles}
        {hair.state === 'failed' && onOpenFigure ? (
          <button type="button" className="ga-btn ga-btn-sm" onClick={onOpenFigure}
            title={t('The Build in the Figure tab runs the failed step again')}>↗ {t('Figure')}</button>
        ) : null}
      </div>
    </StepRowView>
  )
}
