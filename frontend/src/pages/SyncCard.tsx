import { useState } from 'react'
import { api, type Owner, type SyncLink, type SyncMode, type SyncStatus } from '../api/client'
import { Badge, Button, Card, Err, Input, pct, usd } from '../components/ui'
import { useAsync } from '../hooks'
import { Link } from 'react-router-dom'
import { ownerLabels } from '../lib/owners'

const MODES: { id: SyncMode; label: string }[] = [
  { id: 'cash', label: 'Cash balance (banks)' },
  { id: 'drift_check', label: 'Compare with holdings' },
  { id: 'holdings', label: 'Positions if sent' },
  { id: 'liability', label: 'Debt (card, loan)' },
  { id: 'ignore', label: 'Ignore' },
]
const TONE = { ok: 'green', stale: 'amber', drift: 'amber', skipped: 'slate', new: 'slate' } as const
const SELECT = 'mt-1 w-full rounded-xl border border-slate-700 bg-slate-950 px-2 py-1 text-sm'

type AccountChoice = { id: number; name: string; owner: Owner }
type DebtChoice = { id: number; name: string }
type LinkPatch = Parameters<typeof api.syncLink>[1]

function LinkRow({
  link,
  accounts,
  debts,
  owners,
  onSave,
}: {
  link: SyncLink
  accounts: AccountChoice[]
  debts: DebtChoice[]
  owners: Record<Owner, string>
  onSave: (b: LinkPatch) => void
}) {
  return (
    <li className="rounded-xl border border-slate-800 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-medium">{link.display_name}</span>
        <span className="flex items-center gap-2 text-sm text-slate-400">
          {usd(link.last_balance)}
          {link.drift_pct != null && <span>({pct(link.drift_pct)} vs holdings)</span>}
          <Badge tone={TONE[link.status]}>{link.status}</Badge>
        </span>
      </div>
      {link.message && <p className="mt-1 text-xs text-slate-400">{link.message}</p>}
      {link.ambiguous && (
        <p className="mt-1 text-xs text-amber-400">
          Another SimpleFIN account has the same name. Set whose each account is on{' '}
          <Link className="underline" to="/portfolio">
            Portfolio
          </Link>
          .
        </p>
      )}
      <p className="text-xs text-slate-500">Balance date {link.balance_date ? new Date(link.balance_date + 'Z').toLocaleDateString() : '—'}</p>
      <div className="mt-2 grid gap-2 sm:grid-cols-3">
        {link.mode === 'liability' ? (
          <label className="text-xs text-slate-400">
            Debt
            <select
              aria-label={`Debt for ${link.display_name}`}
              className={SELECT}
              value={link.liability_id ?? ''}
              onChange={(e) => onSave({ liability_id: e.target.value === 'new' ? 'new' : e.target.value ? Number(e.target.value) : null })}
            >
              <option value="">Not linked</option>
              <option value="new">Create from this balance</option>
              {debts.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </select>
          </label>
        ) : (
          <label className="text-xs text-slate-400">
            Account
            <select
              aria-label={`Account for ${link.display_name}`}
              className={SELECT}
              value={link.account_id ?? ''}
              onChange={(e) => onSave({ account_id: e.target.value ? Number(e.target.value) : null })}
            >
              <option value="">{link.mode === 'cash' ? 'Match by name / create' : 'Not linked'}</option>
              {(['SELF', 'SPOUSE', 'JOINT'] as Owner[]).map((o) => {
                const mine = accounts.filter((a) => a.owner === o)
                return mine.length ? (
                  <optgroup key={o} label={owners[o]}>
                    {mine.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.name} ({owners[o]})
                      </option>
                    ))}
                  </optgroup>
                ) : null
              })}
            </select>
          </label>
        )}
        <label className="text-xs text-slate-400">
          Sync as
          <select
            aria-label={`Mode for ${link.display_name}`}
            className={SELECT}
            value={link.mode}
            onChange={(e) => onSave({ mode: e.target.value as SyncMode })}
          >
            {MODES.map((m) => (
              <option key={m.id} value={m.id}>
                {m.label}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-2 self-end text-xs text-slate-400">
          <input type="checkbox" checked={link.import_transactions} onChange={(e) => onSave({ import_transactions: e.target.checked })} />
          Import transactions (cash and card accounts)
        </label>
      </div>
    </li>
  )
}

/** Server times are naive UTC. */
const when = (iso: string | null) => (iso ? new Date(iso.endsWith('Z') || iso.includes('+') ? iso : iso + 'Z').toLocaleString() : 'never')

function Schedule({ s }: { s: SyncStatus }) {
  const b = s.budget
  return (
    <div className="space-y-1 text-sm text-slate-400">
      <p>
        Last sync {when(s.last_sync)}
        {s.last_sync_by && s.last_sync_by !== s.instance ? ` by ${s.last_sync_by}` : ''} · {s.last_status || '—'}
      </p>
      <p>
        {s.next_scheduled
          ? `Syncs automatically ${b.syncs_per_day}× a day; next ${when(s.next_scheduled)}.`
          : `Automatic sync is off on this instance (${s.instance}); set ENABLE_SCHEDULER=1 on the one copy that should sync.`}{' '}
        {b.used_24h} of {b.limit_24h} requests used in the last 24 hours (SimpleFIN allows about {b.bridge_limit_24h} a day per token).
      </p>
      {b.paused_until && (
        <p className="text-amber-400">
          Paused until {when(b.paused_until)}: {b.pause_reason}
        </p>
      )}
      {!b.paused_until && b.next_allowed && <p className="text-xs">Next manual sync allowed {when(b.next_allowed)}.</p>}
    </div>
  )
}

export default function SyncCard() {
  const st = useAsync(api.syncStatus)
  const portfolio = useAsync(api.portfolio)
  const profile = useAsync(api.profile)
  const liabilities = useAsync(api.liabilities)
  const [token, setToken] = useState('')
  const [err, setErr] = useState<unknown>(null)
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const act = async (fn: () => Promise<string | void>) => {
    setErr(null)
    setMsg('')
    setBusy(true)
    try {
      setMsg((await fn()) || '')
      st.reload()
      liabilities.reload()
    } catch (e) {
      setErr(e)
    } finally {
      setBusy(false)
    }
  }
  const s = st.data
  const waiting = !!s?.budget?.next_allowed && new Date(s.budget.next_allowed + 'Z') > new Date()
  const accounts = (portfolio.data?.accounts ?? []).map((a) => ({ id: a.id, name: a.name, owner: a.owner ?? 'SELF' }))
  const owners = ownerLabels(profile.data)
  return (
    <Card title="Automatic account sync (SimpleFIN)">
      <Err error={err || st.error} />
      {!s ? (
        <p className="text-sm text-slate-500">Loading…</p>
      ) : !s.connected ? (
        <div className="space-y-2">
          <p className="text-sm text-slate-400">
            Connect your banks and brokerages at{' '}
            <a className="underline" href="https://bridge.simplefin.org/" target="_blank" rel="noreferrer">
              SimpleFIN Bridge
            </a>
            , create a setup token for AlphaBridge, and paste it here. The token is single-use.
          </p>
          <Input label="Setup token" value={token} onChange={(e) => setToken(e.target.value)} />
          <Button
            disabled={busy || !token.trim()}
            onClick={() =>
              act(async () => {
                await api.syncConnect(token.trim())
                setToken('')
                return 'Connected. Run a sync, then link each account below.'
              })
            }
          >
            Connect
          </Button>
        </div>
      ) : (
        <div className="space-y-2">
          <Schedule s={s} />
          <div className="flex flex-wrap items-center gap-2">
            <Button
              disabled={busy || waiting}
              title={waiting ? `Next sync allowed ${when(s.budget.next_allowed)}` : undefined}
              onClick={() =>
                act(async () => {
                  const r = await api.syncNow()
                  const parts = [`${r.transactions.added} new transactions`]
                  if (r.attention.length) parts.push(`${r.attention.length} account(s) need attention`)
                  return [`Synced: ${parts.join(', ')}.`, ...r.warnings].join(' ')
                })
              }
            >
              Sync now
            </Button>
            <Button
              variant="ghost"
              disabled={busy}
              onClick={() =>
                act(async () => {
                  await api.syncDisconnect()
                  return 'Disconnected. Account links are kept for a reconnect.'
                })
              }
            >
              Disconnect
            </Button>
          </div>
        </div>
      )}
      {msg && <p className="mt-2 text-xs text-slate-400">{msg}</p>}
      {s && s.links.length > 0 && (
        <ul className="mt-3 space-y-2">
          {s.links.map((l) => (
            <LinkRow
              key={l.id}
              link={l}
              accounts={accounts}
              debts={(liabilities.data ?? []).map((d) => ({ id: d.id, name: d.name }))}
              owners={owners}
              onSave={(b) => act(async () => void (await api.syncLink(l.id, b)))}
            />
          ))}
        </ul>
      )}
      {s && (
        <p className="mt-2 text-xs text-slate-500">
          Investment and 401(k) accounts default to “Compare with holdings”: positions still come from your file imports, and you are alerted when SimpleFIN’s
          total drifts more than {pct(s.thresholds.drift_pct, 0)} from them. Cards and loans sync as debts: the amount owed keeps the matching debt on the Plan
          page current, and its rate and payment stay as you entered them. A balance older than {s.thresholds.stale_days} days, or an investment balance frozen
          for {s.thresholds.unchanged_days} days, is flagged stale (usually a login waiting for re-authentication).
        </p>
      )}
    </Card>
  )
}
