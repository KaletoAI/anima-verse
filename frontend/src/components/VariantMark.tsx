import { useI18n } from '../i18n/I18nProvider'
import { askMarks, markWord, openVariantList, useVariantMarks, type Mark } from '../lib/variantMarks'

const MEANS: Record<Mark, string> = {
  own: 'Changed in this variant and not as in the base. A sync leaves it as it is.',
  only_here: 'Added in this variant; the base does not have it.',
  part: 'The same as in the base, but something in it is changed, added or deleted in this variant.',
}

/** A small word behind the name of an object that is not as the base built it. Nothing without a mark, so nothing in an ordinary world. */
export function VariantMark({ mark, word }: { mark?: Mark; word?: string }) {
  const { t } = useI18n()
  return mark ? <span className="ga-variant-mark" title={t(MEANS[mark])}>{word ?? markWord(mark, t)}</span> : null
}

/** One line for a view: how many of these kinds are deleted here and still in the base, and the way to where they are brought back.
 *  `second`: another line of the same view says when the marks could not be asked. */
export function HiddenHere({ kinds, second }: { kinds: string[]; second?: boolean }) {
  const { t } = useI18n()
  const all = useVariantMarks()
  const count = kinds.reduce((sum, kind) => sum + (all?.hidden?.[kind] ?? 0), 0)
  if (all?.failed) return second ? null : <div className="ga-variant-hidden" role="status">
    <span>{t('What is own here could not be asked.')}</span>
    <button type="button" className="ga-btn ga-btn-sm" onClick={askMarks}>{t('Try again')}</button>
  </div>
  if (!count) return null
  return <div className="ga-variant-hidden">
    <span>{t('{count} hidden here').replace('{count}', String(count))}</span>
    <button type="button" className="ga-btn ga-btn-sm" title={t('Deleted in this variant, but still in the base. The tab Variant lists them and brings them back.')}
      onClick={() => openVariantList('hidden')}>{t('Show in Variant')}</button>
  </div>
}
