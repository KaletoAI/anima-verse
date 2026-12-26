/**
 * Loading — the one way to say that something is on its way: a turning ring and its text, told to a screen reader too.
 *
 * Alone in its place it is the centred line of a pane; `small` is a hint line inside a form, `inline` stands in a
 * sentence, a list row or a button. Another text (`Detecting water…`) goes in as `text`.
 */
import type { CSSProperties } from 'react'
import { useI18n } from './I18nProvider'

export function Loading({ text, small, inline, style }: {
  text?: string
  small?: boolean
  inline?: boolean
  style?: CSSProperties
}) {
  const { t } = useI18n()
  const Tag = inline ? 'span' : 'div'
  return (
    <Tag className={inline ? 'ga-loading-inline' : small ? 'ga-hint' : 'ga-loading'} role="status" style={style}>
      <span className="ga-spinner" aria-hidden="true" /> {text ?? t('Loading…')}
    </Tag>
  )
}
