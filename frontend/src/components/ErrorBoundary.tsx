import { Component, type ErrorInfo, type ReactNode } from 'react'
import { useI18n } from '../i18n/I18nProvider'
import { isMissingChunk } from '../lib/staleChunk'

/**
 * Catches render-time exceptions in the subtree so a crashing tab never
 * blanks the whole Game-Admin shell. Shows the error and offers a reset
 * (Re-mounts via key bump) so the user can try again or switch tabs
 * without a full page reload. A part that could not be fetched says so and
 * offers the reload, the only thing that helps there.
 */
interface State {
  err: Error | null
}

interface Props {
  children: ReactNode
  /** Another value clears the error (what is shown inside has changed) without re-mounting a healthy subtree. */
  resetKey?: string
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { err: null }

  static getDerivedStateFromError(err: Error): State {
    return { err }
  }

  componentDidCatch(err: Error, info: ErrorInfo) {
    console.error('[game-admin] tab crashed:', err, info)
  }

  componentDidUpdate(before: Props) {
    if (this.state.err && before.resetKey !== this.props.resetKey) this.reset()
  }

  reset = () => this.setState({ err: null })

  render() {
    return this.state.err ? <ErrorNote err={this.state.err} onRetry={this.reset} /> : this.props.children
  }
}

function ErrorNote({ err, onRetry }: { err: Error; onRetry: () => void }) {
  const { t } = useI18n()
  const missing = isMissingChunk(err)
  return (
    <div className="ga-placeholder" style={{ textAlign: 'left', maxWidth: 720, margin: '0 auto' }}>
      <h3 style={{ color: 'var(--danger, #f85149)', margin: '0 0 6px 0' }}>{t('Tab error')}</h3>
      {missing ? (
        <p style={{ margin: '0 0 10px 0' }}>
          {t('This part of the page could not be loaded. Usually Game-Admin was rebuilt since the page was opened. Save what is open, then reload the page.')}
        </p>
      ) : (
        <pre
          style={{
            fontSize: 12,
            background: 'rgba(0,0,0,0.25)',
            padding: 10,
            borderRadius: 6,
            overflow: 'auto',
            margin: '0 0 10px 0',
          }}
        >
          {String(err.stack || err.message || err)}
        </pre>
      )}
      <button type="button" className="ga-btn" onClick={missing ? () => window.location.reload() : onRetry}>
        {missing ? t('Reload page') : t('Retry')}
      </button>
    </div>
  )
}
