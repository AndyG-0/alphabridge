import { Link } from 'react-router-dom'
import type { AccountFreshness, FreshnessReport, FreshnessStatus } from '../api/client'
import { Badge } from './ui'

const SOURCE: Record<AccountFreshness['source'], string> = {
  simplefin: 'SimpleFIN',
  'file+simplefin': 'File · SimpleFIN-checked',
  file: 'File',
  pdf: 'PDF',
  manual: 'Manual',
}
const TONE: Record<FreshnessStatus, 'slate' | 'green' | 'amber' | 'red'> = {
  fresh: 'green',
  due: 'amber',
  stale: 'red',
  reconnect: 'red',
  drift: 'amber',
  manual: 'slate',
}
const LABEL: Record<FreshnessStatus, string> = {
  fresh: '',
  due: 'due',
  stale: 'stale',
  reconnect: 'reconnect',
  drift: 'drifted',
  manual: '',
}

export const ago = (days: number | null) => (days == null ? '' : days <= 0 ? 'today' : days === 1 ? '1d ago' : `${days}d ago`)

/** Source and age of one account's numbers, colored by whether they need attention. */
export function FreshnessBadge({ f }: { f: AccountFreshness }) {
  const bits = [SOURCE[f.source], ago(f.age_days), LABEL[f.status]].filter(Boolean)
  return (
    <span title={f.reason}>
      <Badge tone={TONE[f.status]}>{bits.join(' · ')}</Badge>
    </span>
  )
}

/** Accounts whose numbers need attention (anything but fresh or manual), with what to do about each. */
export function FreshnessList({ report }: { report: FreshnessReport }) {
  const rows = report.accounts.filter((a) => a.status !== 'fresh' && a.status !== 'manual')
  if (!rows.length) return <p className="text-sm text-slate-400">Every account is up to date.</p>
  return (
    <ul className="divide-y divide-slate-800">
      {rows.map((a) => (
        <li key={a.account_id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
          <div>
            <div className="font-medium">{a.account_name}</div>
            <div className="text-xs text-slate-400">{a.reason}</div>
          </div>
          <div className="flex items-center gap-2">
            <FreshnessBadge f={a} />
            {a.status === 'reconnect' ? (
              <Link to="/settings" className="text-xs text-emerald-400">
                Sync settings
              </Link>
            ) : a.login_url ? (
              <a href={a.login_url} target="_blank" rel="noreferrer" className="text-xs text-emerald-400">
                Log in to export
              </a>
            ) : null}
          </div>
        </li>
      ))}
    </ul>
  )
}
