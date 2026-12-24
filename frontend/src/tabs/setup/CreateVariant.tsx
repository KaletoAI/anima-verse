import { useRef, useState } from 'react'
import { Field } from '@anima/player-ui'
import { useI18n } from '../../i18n/I18nProvider'
import { apiPost } from '../../lib/api'
import { formatBytes } from '../../lib/formatBytes'

interface Made { path: string; files: number; bytes: number; commands: string[]; notes: string[] }

/** Setup → Build export of an ordinary world: a second world that follows this one. Nothing is started; the answer is what to type. */
export function CreateVariant({ onCreated }: { onCreated: () => void }) {
  const { t, lang } = useI18n()
  const [name, setName] = useState('')
  const [target, setTarget] = useState('')
  const [port, setPort] = useState('8001')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [made, setMade] = useState<Made | null>(null)
  const [copied, setCopied] = useState(false)
  const commands = useRef<HTMLTextAreaElement>(null)

  const create = async () => {
    setBusy(true)
    setError('')
    setMade(null)
    setCopied(false)
    try {
      setMade(await apiPost<Made>(`/admin/variant/create?lang=${encodeURIComponent(lang)}`, { name, target, port: Number(port) }))
    } catch (e) {
      setError((e as Error).message)
    }
    onCreated()         // the export was written before
    setBusy(false)
  }

  const copy = async () => {
    commands.current?.select()          // without https there is no clipboard: then the text is at least marked
    try {
      await navigator.clipboard.writeText(made?.commands.join('\n') ?? '')
      setCopied(true)
    } catch { /* marked */ }
  }

  return <section className="ga-fieldset ga-variant-create">
    <div className="ga-fieldset-title">{t('Create variant')}</div>
    <p>
      {t('A variant is a second world with its own server. It takes over what is built here and keeps its own changes and its own play. It starts without users and characters. This world does not change.')}
    </p>
    <p>{t('Surface textures, shared items and animation clips belong to the program, not to a world: a change to them shows in both worlds at once.')}</p>
    <div className="ga-variant-create-fields">
      <Field label={t('Name of the variant')}><input className="ga-input" value={name} disabled={busy} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label={t('Folder on the server')}><input className="ga-input" style={{ width: '60ch', maxWidth: '100%' }} value={target} placeholder="/srv/worlds/winter" spellCheck={false} disabled={busy}
        onChange={(e) => setTarget(e.target.value)} /></Field>
      <Field label={t('Port of its server')}><input className="ga-input" type="number" min={1} max={65535} style={{ width: 110 }} value={port} disabled={busy}
        onChange={(e) => setPort(e.target.value)} /></Field>
    </div>
    <p>{t('The folder is a full path. It must be missing or empty, and lie outside the instance folder and every other world. In the program folder only a folder directly in worlds/ is possible.')}</p>
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 10 }}>
      <button type="button" className="ga-btn" disabled={busy || !name.trim() || !target.trim() || !Number(port)} onClick={() => void create()}>
        {busy ? t('Creating the variant…') : t('Create variant')}
      </button>
      {busy && <span role="status" className="ga-hint">{t('A large world takes a while.')}</span>}
      {error && <span role="alert" className="ga-status-danger">{error}</span>}
    </div>
    {made && <>
      <p role="status" className="ga-status-ok">{t('The variant is created in {path}: {files} files, {size}.').replace('{path}', () => made.path)
        .replace('{files}', made.files.toLocaleString()).replace('{size}', formatBytes(made.bytes) || '0 B')}</p>
      <p>{t('Type these commands on the server to start it. The first three are needed once, the last one for every start.')}</p>
      <textarea ref={commands} className="ga-textarea" readOnly rows={8} spellCheck={false} style={{ fontFamily: 'monospace', fontSize: 12 }}
        aria-label={t('Commands')} value={made.commands.join('\n')} />
      <div><button type="button" className="ga-btn ga-btn-sm" onClick={() => void copy()}>{copied ? t('Copied') : t('Copy')}</button></div>
      <ul style={{ margin: 0, paddingLeft: 18 }}>{made.notes.map((note) => <li key={note}>{note}</li>)}</ul>
    </>}
  </section>
}
