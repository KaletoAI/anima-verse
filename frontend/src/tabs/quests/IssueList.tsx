import { useI18n } from '../../i18n/I18nProvider'
import { issuePathLabel, issueText } from './questsModel'
import type { Issue } from './questsModel'

/** A `<ul>` of quest issues: translated location label (when `path` is set) plus translated text with the raw
 *  server message on `title`. */
export function IssueList({ issues, className }: { issues: Issue[]; className?: string }) {
  const { t } = useI18n()
  return (
    <ul className={className}>
      {issues.map((i, n) => {
        const where = issuePathLabel(i.path, t)
        return (
          <li key={n}>
            {where ? <><strong>{where}</strong>{' '}</> : null}
            <span title={i.message}>{issueText(i, t)}</span>
          </li>
        )
      })}
    </ul>
  )
}
