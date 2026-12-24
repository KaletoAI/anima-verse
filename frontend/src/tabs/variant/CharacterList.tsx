import { useEffect, useState } from 'react'
import { ConfirmDialog } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet } from '../../lib/api'
import type { BaseCharacter } from './types'

export type CharacterStep = 'release' | 'withdraw' | 'exclude' | 'include' | 'own' | 'seen' | 'delete'
type Asked = Exclude<CharacterStep, 'include' | 'seen'>

const TITLES: Record<Asked, string> = { release: 'Release', withdraw: 'Take back', exclude: 'Exclude', own: 'Continue as own', delete: 'Delete here' }

/**
 * Every character of the base: where it stands, why not, and what an admin can do about it. All of it takes effect at once, but a character that is
 * not here yet comes with a sync.
 */
export function CharacterList({ state, given, blocked, onStep }: {
  /** Loaded again whenever this changes. */
  state: string
  /** For how many objects the next sync takes the base, which "Release and sync" does too. */
  given: number
  blocked: boolean
  onStep: (step: CharacterStep, one: BaseCharacter, sync: boolean) => void
}) {
  const { t, lang } = useI18n()
  const [rows, setRows] = useState<BaseCharacter[] | null>(null)
  const [error, setError] = useState('')
  const [asking, setAsking] = useState<{ step: Asked; one: BaseCharacter } | null>(null)
  const [sync, setSync] = useState(true)

  useEffect(() => {
    const abort = new AbortController()
    apiGet<{ characters: BaseCharacter[] }>(`/admin/variant/characters?lang=${encodeURIComponent(lang)}`, { signal: abort.signal })
      .then((said) => { setRows(said.characters); setError('') })
      .catch((e: Error) => { if (!abort.signal.aborted) setError(e.message) })
    return () => abort.abort()
  }, [state, lang])

  const fill = (text: string, name: string) => t(text).replace(/\{name\}/g, () => name)

  /** Where it stands, in one sentence. */
  const stands = (one: BaseCharacter): string => {
    const reason = t(one.blocked)
    if (one.state === 'own') return one.blocked ? `${t('Belongs to this world now, and is retired')}: ${reason}` : t('Belongs to this world now and does not follow the base.')
    if (one.state === 'excluded') return t(one.here ? 'Excluded. It is here and retired.' : 'Excluded')
    if (one.state === 'arrived') {
      if (!one.here) return t(one.in_base ? 'Deleted in this variant. It stays away.' : 'Deleted here and in the base. Its name stays taken until you exclude it.')
      return one.blocked ? `${t('Here, but retired')}: ${reason}` : t('Here. It follows the base.')
    }
    if (one.state === 'released') return one.blocked ? `${t('Released, but cannot come')}: ${reason}` : t('Released. It comes with the next sync.')
    if (one.refusal) return `${t('Cannot be released')}: ${t(one.refusal)}`
    return one.can_release ? t('Waits for your decision') : one.why_not
  }

  const askFor = (step: Asked, one: BaseCharacter) => { setSync(true); setAsking({ step, one }) }

  const message = ({ step, one }: { step: Asked; one: BaseCharacter }): string => {
    const others = one.here && (rows ?? []).some((other) => other.linked_to === one.name && other.here)
    const family = others ? ' ' + t('Its other bodies go with it.') : ''
    const chats = t('Its chats, memories and things stay.')
    if (step === 'release') {
      if (one.here) return fill('{name} is here already and takes part again at once, with its chats and everything it has.', one.name)
      return [
        t('Comes, and follows the base from then on: profile, personality, looks, pictures and models.'),
        t('Comes once and belongs to this world then: clothes, inventory, outfits, home, daily schedule, goals, voice and settings.'),
        t('Does not come: chats, memories, relationships, diaries and secrets. Nothing of this world goes back to the base.'),
        ...(sync ? [t('The sync takes over everything else that is new in the base too.')] : [t('It comes with the next sync.')]),
        ...(sync && given ? [t('For {count} objects you chose “Take the base”. What this variant has of its own there is replaced or deleted. “Undo last sync” brings it back until the next sync.').replace('{count}', String(given))] : []),
      ].join('\n\n')
    }
    if (step === 'withdraw') return one.here
      ? `${fill('{name} leaves this world at once and is retired.', one.name)}${family} ${chats} ${t('A new release brings it back.')}`
      : fill('{name} does not come with the next sync and waits for your decision again.', one.name)
    if (step === 'exclude') {
      if (one.here) return `${fill('{name} leaves this world at once, is retired and is not offered any more.', one.name)}${family} ${chats} ${t('“Include again” takes that back.')}`
      return `${fill('{name} is not offered any more, and the name is free for a character of this world.', one.name)} ${t('“Include again” takes that back.')}`
    }
    if (step === 'own') return `${fill('{name} belongs to this world from now on and follows the base no more. With an accepted age it takes part again at once.', one.name)} ${chats}`
    return fill('{name} is deleted in this variant for good, with chats, pictures and memories. This cannot be undone.', one.name)
  }

  if (!rows) return error ? <p role="alert" className="ga-status-danger">{error}</p> : <p>{t('Loading…')}</p>
  return <div className="ga-variant-list">
    <ConfirmDialog open={asking !== null} danger={asking?.step !== 'release' && asking?.step !== 'own'} title={asking ? `${t(TITLES[asking.step])}: ${asking.one.name}` : ''}
      confirmLabel={asking ? t(asking.step === 'release' && !asking.one.here && sync ? 'Release and sync' : TITLES[asking.step]) : ''} message={asking ? message(asking) : ''}
      onConfirm={() => { if (asking) onStep(asking.step, asking.one, asking.step === 'release' && !asking.one.here && sync); setAsking(null) }} onClose={() => setAsking(null)}>
      {asking?.step === 'release' && !asking.one.here && <label className="ga-check-row" style={{ marginTop: 10 }}>
        <input type="checkbox" checked={sync} onChange={(e) => setSync(e.target.checked)} />{t('Sync right away')}</label>}
    </ConfirmDialog>
    {error && <p role="alert" className="ga-status-danger">{error}</p>}
    {rows.length === 0 ? <p className="ga-hint">{t('The base has no characters.')}</p>
      : <table className="ga-sched-table"><thead><tr><th>{t('Name')}</th><th>{t('State')}</th><th>{t('Decision')}</th></tr></thead>
        <tbody>{rows.map((one) => {
          const does = (step: CharacterStep) => () => { if (step === 'include' || step === 'seen') onStep(step, one, false); else askFor(step, one) }
          const button = (step: CharacterStep, label: string, look = '') =>
            <button key={step} type="button" className={`ga-btn ga-btn-sm${look}`} disabled={blocked} onClick={does(step)}>{t(label)}</button>
          const nowhere = one.state === 'own' || one.state === 'excluded'
          return <tr key={one.name} data-character={one.name}>
            <td className="ga-variant-name">{one.name}</td>
            <td className="ga-variant-what">
              <div>{stands(one)}</div>
              {one.linked_to && (one.state !== 'waiting' || one.can_release || one.refusal) && <div className="ga-sched-muted">{t('Another body of {name}').replace('{name}', () => one.linked_to)}</div>}
              {one.secrets > 0 && one.state !== 'own' && !one.linked_to && <div className="ga-sched-muted">{one.secrets === 1 ? t('1 secret stays in the base') : t('{count} secrets stay in the base').replace('{count}', String(one.secrets))}</div>}
              {one.missing.length > 0 && <div className="ga-field-warn">
                {t('Came without')}: {one.missing.map((thing) => `${thing.name} (${t('deleted here')})`).join(', ')}{' '}
                <button type="button" className="ga-btn ga-btn-sm" disabled={blocked} onClick={does('seen')}>{t('Seen')}</button>
              </div>}
            </td>
            <td><div className="ga-variant-choice ga-variant-steps">
              {one.can_release && button('release', 'Release', ' ga-btn-primary')}
              {one.gone && [button('own', 'Continue as own'), button('delete', 'Delete here', ' ga-btn-danger')]}
              {one.released && !one.gone && (one.here || one.state === 'released') && button('withdraw', 'Take back')}
              {!nowhere && button('exclude', 'Exclude')}
              {one.state === 'excluded' && button('include', 'Include again')}
            </div></td>
          </tr>
        })}</tbody></table>}
  </div>
}
