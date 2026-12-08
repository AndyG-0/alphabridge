import { api, type RecurringItem } from '../api/client'
import { useAsync } from '../hooks'

const usd = (n: number) => `$${Math.round(n).toLocaleString()}`
const cents = (n: number) => `$${n.toFixed(2)}`

function Row({ x }: { x: RecurringItem }) {
  const tags = [
    x.flags.new && 'new',
    x.flags.price_increase && `up from ${cents(x.previous_typical)}`,
    x.flags.missed_income && `${x.days_overdue} days late`,
    x.status === 'late' && !x.flags.missed_income && 'late',
  ].filter(Boolean)
  return (
    <li className="flex items-center justify-between gap-2 py-1">
      <span className="truncate" title={x.description}>
        {x.payee} <span className="text-slate-500">· {x.cadence}</span>
        {tags.map((t) => (
          <span key={String(t)} className="ml-1 rounded bg-amber-900/40 px-1 text-amber-300">
            {t}
          </span>
        ))}
      </span>
      <span className="whitespace-nowrap text-slate-300">
        {cents(x.last_amount)} · next {x.next_expected}
      </span>
    </li>
  )
}

/** Recurring charges and income detected from imported transactions (D14). Refreshes when `version` changes. */
export default function RecurringList({ version }: { version: number }) {
  const rep = useAsync(api.spendingRecurring, [version])
  const r = rep.data
  if (!r || r.items.length === 0) return null
  const live = r.items.filter((x) => x.status !== 'ended')
  const income = live.filter((x) => x.kind === 'income')
  const charges = live.filter((x) => x.kind === 'charge')
  const sv = r.savings
  return (
    <section className="mt-3 text-sm" aria-label="Recurring and income">
      <p className="font-medium">Recurring &amp; income</p>
      <p className="text-xs text-slate-400">
        {r.totals.count_charges} recurring charges: <b>{usd(r.totals.charges_monthly)}</b>/mo ({usd(r.totals.charges_annual)}/yr)
        {r.totals.count_income > 0 && (
          <>
            {' '}
            · recurring income <b>{usd(r.totals.income_monthly)}</b>/mo
          </>
        )}
      </p>
      {sv.savings_rate !== null && (
        <p className="text-xs text-slate-400">
          Saving <b>{usd(sv.saved_monthly_avg)}</b>/mo ({Math.round(sv.savings_rate * 100)}% of income seen) over {sv.months.length} full months
          {sv.plan_monthly_contribution > 0 && <> vs plan contribution {usd(sv.plan_monthly_contribution)}/mo</>}.
        </p>
      )}
      <ul className="mt-1 max-h-56 divide-y divide-slate-800 overflow-y-auto text-xs">
        {[...income, ...charges].map((x) => (
          <Row key={`${x.kind}:${x.payee}`} x={x} />
        ))}
      </ul>
      <p className="text-xs text-slate-500">{sv.note}</p>
    </section>
  )
}
