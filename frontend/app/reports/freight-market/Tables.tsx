import { fmtDay, fmtMonth, fmtMove, fmtRate, type DashboardRow, type FreightMarket } from "@/lib/freight-market-api"
import { Panel, TD, TH } from "./ui"

const asOf = (r: { source: string; date: string | null; monthly?: boolean }) =>
  r.date === null ? `${r.source}, last 4 weeks` : `${r.source}, ${r.monthly ? fmtMonth(r.date) : fmtDay(r.date)}`

function Name({ name, what }: { name: string; what: string }) {
  return <td className={TD}>{name}<span className="block text-xs text-[#6B7280]">{what}</span></td>
}

function Rows({ rows }: { rows: DashboardRow[] }) {
  return rows.map((r) => (
    <tr key={r.key}>
      <Name name={r.name} what={r.what} />
      <td className={`${TD} text-right font-semibold`}>{r.value}</td>
      <td className={`${TD} text-right`}>{fmtMove(r.week, r.unit)}</td>
      <td className={`${TD} text-right`}>{fmtMove(r.month, r.unit)}{r.monthly && r.month !== null ? " **" : ""}</td>
      <td className={`${TD} text-right`}>{fmtMove(r.year, r.unit)}</td>
      <td className={TD}>{asOf(r)}</td>
    </tr>
  ))
}

export function DashboardTable({ data }: { data: FreightMarket }) {
  return (
    <Panel title="Market and UNILINK indicators" hint={data.holiday ?? undefined}>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[720px] text-sm tabular-nums text-[#111827]">
          <thead>
            <tr>
              <th className={`${TH} text-left`}>Indicator</th><th className={`${TH} text-right`}>Latest</th><th className={`${TH} text-right`}>vs last week</th>
              <th className={`${TH} text-right`}>vs 4 weeks ago</th><th className={`${TH} text-right`}>vs last year</th><th className={`${TH} text-left`}>Source, as of</th>
            </tr>
          </thead>
          <tbody><Rows rows={data.dashboard.main} /><Rows rows={data.dashboard.more} /></tbody>
        </table>
      </div>
      <p className="mt-2 text-xs leading-5 text-[#6B7280]">* US loads of 250+ miles. Latest is our average. Changes compare the same state pairs and distances. ** Monthly figure: change vs the month before.</p>
    </Panel>
  )
}

export function AgreementTable({ data }: { data: FreightMarket }) {
  return (
    <Panel title="Do the sources agree?" hint={data.agreement.sentence}>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[640px] text-sm tabular-nums text-[#111827]">
          <thead>
            <tr>
              <th className={`${TH} text-left`}>Price measure</th><th className={`${TH} text-right`}>Latest</th><th className={`${TH} text-right`}>vs 4 weeks ago</th>
              <th className={`${TH} text-right`}>vs last year</th><th className={`${TH} text-left`}>Source, as of</th>
            </tr>
          </thead>
          <tbody>
            {data.agreement.rows.map((r) => (
              <tr key={r.name}>
                <Name name={r.name} what={r.what} />
                <td className={`${TD} text-right font-semibold`}>{r.value === null ? "–" : fmtRate(r.value)}</td>
                <td className={`${TD} text-right`}>{fmtMove(r.month)}{r.monthly && r.month !== null ? " **" : ""}</td>
                <td className={`${TD} text-right`}>{fmtMove(r.year)}</td>
                <td className={TD}>{asOf(r)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  )
}

export function Outlook({ data }: { data: FreightMarket }) {
  if (!data.outlook.length) return null
  return (
    <Panel title="Next 4 weeks">
      <ul className="mt-2 space-y-3 text-sm leading-6 text-[#374151]">
        {data.outlook.map((o) => (
          <li key={o.q}><strong className="text-[#111827]">{o.q}</strong> {o.a} <span className="text-[#6B7280]">Confidence: {o.c.toLowerCase()}. {o.why}</span></li>
        ))}
      </ul>
    </Panel>
  )
}
