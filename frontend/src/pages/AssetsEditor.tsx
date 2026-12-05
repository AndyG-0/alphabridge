import { useRef, useState } from 'react'
import { api, type AssetIn, type AssetKind, type AssetRow, type AssetSale, type Owner } from '../api/client'
import { Badge, Button, Card, Err, Input, pct, usd } from '../components/ui'
import { useAsync } from '../hooks'

export const ASSET_KINDS: Record<AssetKind, string> = {
  PRIMARY_HOME: 'Primary home',
  VACATION_HOME: 'Vacation home',
  RENTAL: 'Rental property',
  LAND: 'Land',
  VEHICLE: 'Vehicle',
  BUSINESS: 'Business stake',
  OTHER: 'Other',
}
const OWNER_LABEL: Record<Owner, string> = { SELF: 'Mine', SPOUSE: "Spouse's", JOINT: 'Joint' }
const BLANK: AssetIn = {
  name: '',
  kind: 'PRIMARY_HOME',
  value: 0,
  owner: 'JOINT',
  appreciation: null,
  cost_basis: 0,
  upkeep_pct: null,
  selling_cost_pct: null,
  liability_id: null,
  sale_year: null,
}
type Rates = { appreciation: string; upkeep_pct: string; selling_cost_pct: string }
const RATE_KEYS = ['appreciation', 'upkeep_pct', 'selling_cost_pct'] as const
const toPct = (v: number | null | undefined) => (v == null ? '' : String(+(v * 100).toFixed(3)))
const fromPct = (s: string) => (s.trim() === '' ? null : Number(s) / 100)

export function SaleSummary({ s }: { s: AssetSale }) {
  return (
    <span className="text-xs text-slate-400">
      Sell in {s.sale_year}: {usd(s.sale_price)} − {usd(s.selling_costs)} costs − {usd(s.loan_payoff)} loan − {usd(s.tax)} tax ={' '}
      <b className={s.net_proceeds >= 0 ? 'text-emerald-400' : 'text-red-400'}>{usd(s.net_proceeds)}</b> (today's $)
    </span>
  )
}

/** Homes, rentals, vehicles and other large assets: counted in net worth; a planned sale year feeds its net proceeds into the plan. */
export default function AssetsEditor({ act }: { act: (fn: () => Promise<unknown>, ok: string) => Promise<void> }) {
  const list = useAsync(api.assets)
  const loans = useAsync(api.liabilities)
  const [f, setF] = useState<AssetIn>(BLANK)
  const [rates, setRates] = useState<Rates>({ appreciation: '', upkeep_pct: '', selling_cost_pct: '' })
  const [editId, setEditId] = useState<number | null>(null)
  const [err, setErr] = useState<unknown>(null)
  const [preview, setPreview] = useState<AssetSale | null>(null)
  const formRef = useRef<HTMLDivElement>(null)
  const kd = list.data?.defaults.kinds[f.kind]

  const reset = () => {
    setF(BLANK)
    setRates({ appreciation: '', upkeep_pct: '', selling_cost_pct: '' })
    setEditId(null)
    setErr(null)
    setPreview(null)
  }
  const startEdit = (a: AssetRow) => {
    const next = Object.fromEntries(Object.keys(BLANK).map((k) => [k, a[k as keyof AssetIn]])) as unknown as AssetIn
    setF(next)
    setRates({ appreciation: toPct(a.appreciation), upkeep_pct: toPct(a.upkeep_pct), selling_cost_pct: toPct(a.selling_cost_pct) })
    setEditId(a.id)
    setErr(null)
    setPreview(a.sale)
    formRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
  const body = (): AssetIn => ({ ...f, ...Object.fromEntries(RATE_KEYS.map((k) => [k, fromPct(rates[k])])) })
  const save = async () => {
    setErr(null)
    try {
      if (editId === null) await api.addAsset(body())
      else await api.saveAsset(editId, body())
      reset()
      list.reload()
    } catch (e) {
      setErr(e)
    }
  }
  const rate = (k: keyof Rates, label: string, hint: string) => (
    <Input
      label={label}
      type="number"
      step="0.1"
      value={rates[k]}
      placeholder={kd ? toPct(kd[k]) : ''}
      onChange={(e) => setRates({ ...rates, [k]: e.target.value })}
      hint={`${hint} Empty = ${kd ? toPct(kd[k]) : '—'}% (default for this kind).`}
    />
  )
  const d = list.data
  return (
    <Card title="Homes & other assets">
      <p className="mb-3 text-xs text-slate-500">
        Large things you own: they count in net worth. Set a sale year and the plan adds what the sale leaves after selling costs, the linked loan and
        capital-gains tax (the primary home gets the $250k/$500k exclusion). Without a sale year an asset is kept, and only its upkeep is in the plan.
      </p>
      {d && d.assets.length > 0 && (
        <p className="mb-2 text-sm text-slate-300">
          Total {usd(d.total_value)} · equity after loans {usd(d.total_equity)}
        </p>
      )}
      <ul className="mb-4 space-y-1 text-sm">
        {(d?.assets ?? []).map((a) => (
          <li
            key={a.id}
            className={`flex flex-wrap items-center justify-between gap-2 rounded-lg px-2 py-1 ${editId === a.id ? 'border border-emerald-500 bg-emerald-950/30' : ''}`}
          >
            <span className="flex flex-col">
              <span>
                <b>{a.name}</b>{' '}
                <span className="text-slate-400">
                  {ASSET_KINDS[a.kind]} · {usd(a.value)} · {pct(a.appreciation)}/yr
                  {a.loan_balance ? ` · loan ${usd(a.loan_balance)}` : ''} · {OWNER_LABEL[a.owner]}
                </span>{' '}
                {a.sale_year ? <Badge tone="green">sell {a.sale_year}</Badge> : null}
              </span>
              {a.sale && <SaleSummary s={a.sale} />}
            </span>
            <span className="flex shrink-0 gap-1">
              <Button variant="ghost" onClick={() => startEdit(a)}>
                Edit
              </Button>
              <Button
                variant="ghost"
                onClick={() =>
                  act(async () => {
                    await api.deleteAsset(a.id)
                    if (editId === a.id) reset()
                    list.reload()
                  }, 'Asset removed')
                }
              >
                Delete
              </Button>
            </span>
          </li>
        ))}
        {d?.assets.length === 0 && <li className="text-slate-500">No assets entered.</li>}
      </ul>
      <div ref={formRef} className="scroll-mt-4">
        {editId !== null && <p className="mb-2 text-sm text-emerald-400">Editing {d?.assets.find((a) => a.id === editId)?.name ?? 'asset'}</p>}
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        <Input label="Name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
        <label className="block text-sm text-slate-300">
          Kind
          <select
            aria-label="Kind"
            className="mt-1 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2"
            value={f.kind}
            onChange={(e) => setF({ ...f, kind: e.target.value as AssetKind })}
          >
            {(Object.keys(ASSET_KINDS) as AssetKind[]).map((k) => (
              <option key={k} value={k}>
                {ASSET_KINDS[k]}
              </option>
            ))}
          </select>
        </label>
        <Input label="Value today ($)" type="number" value={f.value || ''} onChange={(e) => setF({ ...f, value: Number(e.target.value) })} />
        <Input
          label="Cost basis ($, optional)"
          type="number"
          value={f.cost_basis || ''}
          onChange={(e) => setF({ ...f, cost_basis: Number(e.target.value) })}
          hint="What you paid plus improvements. Empty = today's value, so only future growth is taxed."
        />
        {rate('appreciation', 'Growth (%/yr)', 'Nominal; negative for a car.')}
        {rate('upkeep_pct', 'Upkeep (% of value/yr)', 'Repairs and maintenance in retirement, until sold.')}
        {rate('selling_cost_pct', 'Selling costs (% of price)', 'Agent, closing and transfer costs.')}
        <label className="block text-sm text-slate-300">
          Linked loan
          <select
            aria-label="Linked loan"
            className="mt-1 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2"
            value={f.liability_id ?? ''}
            onChange={(e) => setF({ ...f, liability_id: e.target.value ? Number(e.target.value) : null })}
          >
            <option value="">None</option>
            {(loans.data ?? []).map((l) => (
              <option key={l.id} value={l.id}>
                {l.name} ({usd(l.balance)})
              </option>
            ))}
          </select>
        </label>
        <label className="block text-sm text-slate-300">
          Whose
          <select
            aria-label="Whose"
            className="mt-1 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2"
            value={f.owner}
            onChange={(e) => setF({ ...f, owner: e.target.value as Owner })}
          >
            {(Object.keys(OWNER_LABEL) as Owner[]).map((o) => (
              <option key={o} value={o}>
                {OWNER_LABEL[o]}
              </option>
            ))}
          </select>
        </label>
        <Input
          label="Sale year (optional)"
          type="number"
          value={f.sale_year ?? ''}
          onChange={(e) => setF({ ...f, sale_year: e.target.value ? Number(e.target.value) : null })}
          hint="The year you plan to sell. The plan adds the net proceeds that year and stops the linked loan and upkeep."
        />
      </div>
      {preview && (
        <p className="mt-2">
          <SaleSummary s={preview} />
        </p>
      )}
      <Err error={err} />
      <div className="mt-3 flex flex-wrap gap-2">
        <Button disabled={!f.name} onClick={save}>
          {editId === null ? 'Add asset' : 'Save changes'}
        </Button>
        {editId !== null && f.sale_year && (
          <Button variant="ghost" onClick={() => act(async () => setPreview(await api.assetSalePreview(editId, f.sale_year ?? undefined)), 'Sale previewed')}>
            Preview sale
          </Button>
        )}
        {editId !== null && (
          <Button variant="ghost" onClick={reset}>
            Cancel
          </Button>
        )}
      </div>
      {d && !d.defaults.verified && <p className="mt-2 text-xs text-slate-500">Default rates are planning assumptions, not market data.</p>}
    </Card>
  )
}
