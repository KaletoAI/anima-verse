import { useEffect, useState } from 'react'
import { ConfirmDialog } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet } from '../../lib/api'
import type { BaseCharacter } from './types'

export type CharacterStep = 'release' | 'withdraw' | 'exclude' | 'include' | 'own' | 'seen' | 'delete'
type Asked = Exclude<CharacterStep, 'include' | 'seen'>

const TITLES: Record<Asked, string> = { release: 'Release', withdraw: 'Take back', exclude: 'Exclude', own: 'Continue as own', delete: 'Delete here' }
const NAMESAKE = 'This world has a character of its own with this name.'
/** Reasons of the server: whose name the base has again after it deleted it, and a body that cannot come without its leader. */
const AGAIN = 'in the base again: release it again', LEADER_DELETED = 'its leader was deleted here'
/** As core.variant_release says it. */
const MOST_YEARS = 100_000
/** It came and was deleted here: a release brings it once more. */
const back = (one: BaseCharacter) => one.state === 'arrived' && !one.came
const titleOf = (step: Asked, one: BaseCharacter) => step === 'release' && back(one) ? 'Bring back' : TITLES[step]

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
  /** `age`: only for "own" of one that is no other body here. */
  onStep: (step: CharacterStep, one: BaseCharacter, sync: boolean, age?: number) => void
}) {
  const { t, lang } = useI18n()
  const [rows, setRows] = useState<BaseCharacter[] | null>(null)
  const [error, setError] = useState('')
  const [asking, setAsking] = useState<{ step: Asked; one: BaseCharacter } | null>(null)
  const [sync, setSync] = useState(true)
  const [age, setAge] = useState('')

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
    if (one.state === 'excluded') return one.here && !one.came ? `${t('Excluded.')} ${t(NAMESAKE)}` : t(one.came ? 'Excluded. It is here and retired.' : 'Excluded')
    if (one.state === 'arrived') {
      if (!one.came) return one.in_base ? `${t('Deleted in this variant. It stays away.')}${one.can_release ? '' : ` ${one.why_not}`}` : t('Deleted here and in the base. Its name stays taken until you exclude it.')
      return one.blocked ? `${t('Here, but retired')}: ${reason}` : t('Here. It follows the base.')
    }
    if (one.state === 'released' && one.blocked === LEADER_DELETED) return one.why_not
    if (one.state === 'released') return one.blocked ? `${t('Released, but cannot come')}: ${reason}` : t('Released. It comes with the next sync.')
    if (one.refusal) return `${t('Cannot be released')}: ${t(one.refusal)}`
    if (one.here && !one.came) return t(NAMESAKE)
    return one.can_release ? t('Waits for your decision') : one.why_not
  }

  const askFor = (step: Asked, one: BaseCharacter) => { setSync(true); setAge(''); setAsking({ step, one }) }
  /** Nobody but the admin can say how old one of this world is; the server judges it again. */
  const asksAge = asking?.step === 'own' && !asking.one.body_of
  const years = /^\d+$/.test(age.trim()) ? Number(age) : 0
  const isAge = years >= 18 && years <= MOST_YEARS

  const message = ({ step, one }: { step: Asked; one: BaseCharacter }): string => {
    const others = one.came && (rows ?? []).some((other) => other.linked_to === one.name && other.came)
    const family = others ? ' ' + t('Its other bodies go with it.') : ''
    const chats = t('Its chats, memories and things stay.')
    if (step === 'release') {
      if (one.came) return fill('{name} is here already and takes part again at once, with its chats and everything it has.', one.name)
        + (one.blocked === AGAIN ? ' ' + t('The base deleted this character and has one of this name again. The one here follows that one from now on: its age, looks and texts come with the next sync, also when it is somebody else.') : '')
      return [
        ...(back(one) ? [fill('{name} was deleted in this variant and comes like a new one. What it had here, its chats among it, does not come back.', one.name)] : []),
        t('Comes, and follows the base from then on: profile, personality, looks, pictures and models.'),
        t('Comes once and belongs to this world then: clothes, inventory, outfits, home, daily schedule, goals, voice and settings.'),
        t('Of the places here it knows only its home and those of its daily schedule.'),
        t('Does not come: chats, memories, relationships, diaries and secrets. Nothing of this world goes back to the base.'),
        ...(sync ? [t('The sync takes over everything else that is new in the base too.')] : [t('It comes with the next sync.')]),
        ...(sync && given ? [t('For {count} objects you chose “Take the base”. What this variant has of its own there is replaced or deleted. “Undo last sync” brings it back until the next sync.').replace('{count}', String(given))] : []),
      ].join('\n\n')
    }
    if (step === 'withdraw') return one.came
      ? `${fill('{name} leaves this world at once and is retired.', one.name)}${family} ${chats} ${t('A new release brings it back.')}`
      : fill('{name} does not come with the next sync and waits for your decision again.', one.name)
    if (step === 'exclude') {
      if (one.came) return `${fill('{name} leaves this world at once, is retired and is not offered any more.', one.name)}${family} ${chats} ${t('“Include again” takes that back.')}`
      if (one.here) return `${fill('{name} of the base is not offered any more.', one.name)} ${t('The character of this world with that name stays as it is.')} ${t('“Include again” takes that back.')}`
      return `${fill('{name} is not offered any more, and the name is free for a character of this world.', one.name)} ${t('“Include again” takes that back.')}`
    }
    if (step === 'own') return one.body_of
      ? `${fill('{name} belongs to this world from now on and follows the base no more. It stays another body of {leader}: it has the age of that one and takes part when that one does.', one.name).replace('{leader}', () => one.body_of)} ${chats}`
      : `${fill('{name} belongs to this world from now on, follows the base no more and takes part again at once.', one.name)} ${chats}\n\n${t('Nobody vouches for the age any more once the character no longer follows the base.')} ${t('So say how old it is in this world.')}`
    return fill('{name} is deleted in this variant for good, with chats, pictures and memories. This cannot be undone.', one.name)
  }

  if (!rows) return error ? <p role="alert" className="ga-status-danger">{error}</p> : <p>{t('Loading…')}</p>
  return <div className="ga-variant-list">
    <ConfirmDialog open={asking !== null} danger={asking?.step !== 'release' && asking?.step !== 'own'} title={asking ? `${t(titleOf(asking.step, asking.one))}: ${asking.one.name}` : ''}
      confirmLabel={asking ? t(asking.step === 'release' && !asking.one.came && sync ? back(asking.one) ? 'Bring back and sync' : 'Release and sync' : titleOf(asking.step, asking.one)) : ''} message={asking ? message(asking) : ''}
      confirmDisabled={asksAge && !isAge}
      onConfirm={() => { if (asking) onStep(asking.step, asking.one, asking.step === 'release' && !asking.one.came && sync, asksAge ? Number(age) : undefined); setAsking(null) }} onClose={() => setAsking(null)}>
      {asking?.step === 'release' && !asking.one.came && <label className="ga-check-row" style={{ marginTop: 10 }}>
        <input type="checkbox" checked={sync} onChange={(e) => setSync(e.target.checked)} />{t('Sync right away')}</label>}
      {asksAge && <label className="ga-check-row" style={{ marginTop: 10 }}>
        {t('Age (18 or more)')}<input className="ga-input" style={{ width: '6em' }} type="text" inputMode="numeric" maxLength={6} autoComplete="off" value={age} onChange={(e) => setAge(e.target.value)} /></label>}
      {asksAge && years > MOST_YEARS && <p role="alert" className="ga-status-danger">{fill('{name} cannot be older than {most} years in this world.', asking.one.name).replace('{most}', String(MOST_YEARS))}</p>}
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
              {one.can_release && button('release', titleOf('release', one), ' ga-btn-primary')}
              {one.gone && [button('own', 'Continue as own'), button('delete', 'Delete here', ' ga-btn-danger')]}
              {one.released && !one.gone && (one.came || one.state === 'released') && button('withdraw', 'Take back')}
              {!nowhere && button('exclude', 'Exclude')}
              {one.state === 'excluded' && button('include', 'Include again')}
            </div></td>
          </tr>
        })}</tbody></table>}
  </div>
}
