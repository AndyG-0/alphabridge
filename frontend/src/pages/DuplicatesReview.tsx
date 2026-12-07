import { useState } from 'react'
import { api, type DupPair, type DupTx } from '../api/client'
import { Button, Err } from '../components/ui'
import { useAsync } from '../hooks'

const usd = (n: number) => `$${Math.abs(n).toFixed(2)}`
const SOURCE = { file: 'CSV', simplefin: 'SimpleFIN' } as const

function Side({ t }: { t: DupTx }) {
  return (
    <div className="min-w-0">
      <span className="text-slate-500">
        {SOURCE[t.source]} · {t.date}
        {t.account ? ` · ${t.account}` : ''}
      </span>
      <p className="truncate">{t.description}</p>
    </div>
  )
}

function Pair({ p, onResolve }: { p: DupPair; onResolve: (action: 'merge' | 'keep') => void }) {
  return (
    <li className="py-2">
      <div className="flex items-center justify-between gap-2">
        <b>{usd(p.transaction.amount)}</b>
        <span className="text-slate-500">{p.reason}</span>
      </div>
      <div className="mt-1 grid grid-cols-2 gap-2">
        {p.original && <Side t={p.original} />}
        <Side t={p.transaction} />
      </div>
      <div className="mt-1 flex gap-2">
        {p.state === 'suspect' ? (
          <>
            <Button variant="ghost" onClick={() => onResolve('merge')} aria-label={`Same purchase: ${p.transaction.description}`}>
              Same purchase, count once
            </Button>
            <Button variant="ghost" onClick={() => onResolve('keep')} aria-label={`Two purchases: ${p.transaction.description}`}>
              Two purchases, keep both
            </Button>
          </>
        ) : (
          <Button variant="ghost" onClick={() => onResolve('keep')} aria-label={`Restore ${p.transaction.description}`}>
            Not a duplicate, restore
          </Button>
        )}
      </div>
    </li>
  )
}

/** Review transactions that look like the same purchase imported twice (bank CSV and SimpleFIN, or two export formats). */
export default function DuplicatesReview({ onChange }: { onChange: () => void }) {
  const dups = useAsync(api.spendingDuplicates, [])
  const [showHidden, setShowHidden] = useState(false)
  const [err, setErr] = useState<unknown>(null)
  const d = dups.data
  if (!d || (d.suspect_count === 0 && d.hidden_count === 0)) return null
  const resolve = async (id: number, action: 'merge' | 'keep') => {
    setErr(null)
    try {
      await api.resolveDuplicate(id, action)
      dups.reload()
      onChange()
    } catch (e) {
      setErr(e)
    }
  }
  const suspects = d.pairs.filter((p) => p.state === 'suspect')
  const hidden = d.pairs.filter((p) => p.state === 'auto' || p.state === 'confirmed')
  return (
    <div className="mt-3 text-sm">
      <Err error={err ?? dups.error} />
      {suspects.length > 0 && (
        <>
          <p className="font-medium text-amber-400">
            {d.suspect_count} possible duplicate{d.suspect_count === 1 ? '' : 's'} ({usd(d.suspect_spend)} counted twice if they are)
          </p>
          <ul className="max-h-72 divide-y divide-slate-800 overflow-y-auto text-xs">
            {suspects.map((p) => (
              <Pair key={p.id} p={p} onResolve={(a) => resolve(p.id, a)} />
            ))}
          </ul>
        </>
      )}
      {d.hidden_count > 0 && (
        <button className="mt-1 text-xs text-slate-400 underline" onClick={() => setShowHidden(!showHidden)}>
          {d.hidden_count} duplicate{d.hidden_count === 1 ? '' : 's'} left out of spending ({showHidden ? 'hide' : 'review'})
        </button>
      )}
      {showHidden && (
        <ul className="max-h-72 divide-y divide-slate-800 overflow-y-auto text-xs">
          {hidden.map((p) => (
            <Pair key={p.id} p={p} onResolve={(a) => resolve(p.id, a)} />
          ))}
        </ul>
      )}
      <p className="mt-1 text-xs text-slate-500">
        Same amount within {d.rules.window_days} days from different imports. Clear one-to-one matches (within {d.rules.auto_window_days} days, similar
        descriptions) are left out automatically; nothing is deleted.
      </p>
    </div>
  )
}
