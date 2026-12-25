/**
 * GalleryAccess — which other characters may browse this character's gallery in the player UI: one checkbox each,
 * stored as the config field `gallery_allowed_viewers`. A field of the character sheet like any other, so the sheet
 * holds the value and its Save stores it.
 */
import { useEffect, useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { loadCharacters } from '../../lib/refs'

export function GalleryAccess({ character, viewers, onChange }: {
  character: string
  viewers: string[]
  onChange: (viewers: string[]) => void
}) {
  const { t } = useI18n()
  /** null = not read yet; 'failed' = could not be read. Neither says anything about who exists. */
  const [read, setRead] = useState<string[] | 'failed' | null>(null)

  useEffect(() => {
    let cancelled = false
    setRead(null)
    loadCharacters()
      .then((list) => { if (!cancelled) setRead(list.map((c) => c.name).filter((n) => n && n !== character)) })
      .catch(() => { if (!cancelled) setRead('failed') })
    return () => { cancelled = true }
  }, [character])

  const known = Array.isArray(read)
  const roster = known ? read : []
  const said = read === null ? t('Loading…') : read === 'failed' ? t('Failed to load') : roster.length ? '' : t('No other characters.')
  // A stored name that is no longer in the roster stays visible, so it can be unticked.
  const gone = viewers.filter((v) => !roster.includes(v))
  return (
    <div className="ga-fieldset">
      <div className="ga-fieldset-title">{t('Gallery access')}</div>
      <p className="ga-sched-muted" style={{ margin: '0 0 8px' }}>
        {t('Other characters allowed to browse this character’s gallery in the player UI. None checked = only the character itself.')}
      </p>
      <div className="ga-gallery-access">
        {said ? <span className="ga-sched-muted">{said}</span> : null}
        {[...roster, ...gone].map((name) => {
          const on = viewers.includes(name)
          return (
            <label key={name} className="ga-check-row">
              <input
                type="checkbox"
                checked={on}
                onChange={() => onChange(on ? viewers.filter((x) => x !== name) : [...viewers, name])}
              />
              <span>
                {name}
                {!known || roster.includes(name) ? null : <span className="ga-sched-muted"> ({t('not in roster')})</span>}
              </span>
            </label>
          )
        })}
      </div>
    </div>
  )
}
