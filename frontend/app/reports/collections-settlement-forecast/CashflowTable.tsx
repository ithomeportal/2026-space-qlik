"use client"

import { Lock } from "lucide-react"
import {
  fmtUsd,
  signTone,
  weekLabel,
  type PnlColumn,
  type WeekRow,
} from "@/lib/collections-settlement-forecast-api"
import { AdjustmentCell } from "./AdjustmentCell"

// The Cash Flow table (Finance PDF "Cashflow Nov 30", request 2026-12-07).
// Column order and grouping follow the PDF; every number comes from /weeks.

const IN_COLS: { key: PnlColumn; label: string; tip: string }[] = [
  { key: "ramp_rewards", label: "Ramp Rewards", tip: "P&L Sandbox 7000-04, vendor RAMP REW — week of the 1st" },
  { key: "cd_interest", label: "CD Interest (Seek)", tip: "P&L Sandbox 7000-16 — quarterly, week of the 15th of the quarter-end month" },
  { key: "aircraft", label: "Aircraft Income", tip: "P&L Sandbox 7000-18 — the week the Sandbox entry was saved" },
  { key: "sweep", label: "Sweep Account", tip: "P&L Sandbox 7000-24 — week of the last day of the month" },
]

const OUT_COLS: { key: PnlColumn; label: string; tip: string }[] = [
  { key: "payroll", label: "Payroll – Emp. Benefits", tip: "P&L Sandbox 6100-xx (excl. ALLIEOTX rows) — bi-weekly halves on the 15th + month end; monthly lines at month end; Aguinaldo Dec 15" },
  { key: "loans", label: "Loans", tip: "P&L Sandbox 2100-23/24/31/44/45/47 — each on its own day of the month" },
  { key: "shareholder_distribution", label: "Shareholder Distribution", tip: "P&L Sandbox 3000-03 (MENDOZAI, SECURITX) — week of the 1st" },
  { key: "seek_loan", label: "SEEK Equipment Loan", tip: "P&L Sandbox 1800-04 — last week of the month" },
  { key: "analysis_charge", label: "Analysis Service Charge", tip: "P&L Sandbox 6110-05 (PROSPETX) — week of the 10th" },
  { key: "allie_ollie", label: "Allie & Ollie", tip: "Prior month: Sandbox A&O share of TEAM-DFW margin − ALLIEOTX deductions — week of the 15th" },
]

const TH = "px-2 py-1.5 text-right font-medium whitespace-nowrap"
const TD = "px-2 py-1.5 text-right tabular-nums whitespace-nowrap"

function pnlTitle(r: WeekRow, key: PnlColumn): string {
  const items = r.detail?.[key]?.items ?? []
  if (!items.length) return "Nothing scheduled this week"
  return items.map((i) =>
    `${i.date}  ${fmtUsd(i.amount)}  ${i.concept}${i.carried ? ` (carried — no ${i.basis} Sandbox entry yet)` : ` (Sdb ${i.basis})`}`,
  ).join("\n")
}

function PnlCell({ r, k }: { r: WeekRow; k: PnlColumn }) {
  const carried = r.detail?.[k]?.carried
  return (
    <td className={TD} title={r.history ? undefined : pnlTitle(r, k)}>
      {fmtUsd(r[k])}
      {carried && <sup className="ml-0.5 text-[9px] text-[#B45309]" title="Carried forward from the last entered month">c</sup>}
    </td>
  )
}

function WeekCell({ r }: { r: WeekRow }) {
  return (
    <td className="sticky left-0 z-10 bg-inherit px-2 py-1.5 whitespace-nowrap">
      {weekLabel(r.week_start, r.week_end)}
      {r.week_offset === 0 && !r.history && <span className="ml-1 text-[10px] text-[#1D4ED8]">this week</span>}
      {r.locked && (
        <span title={`Locked ${r.locked_at ?? ""} — Projected, Promise to Pay, Settlements and AP are fixed`}>
          <Lock className="ml-1 inline h-3 w-3 text-[#6B7280]" />
        </span>
      )}
    </td>
  )
}

function Row({ r, adjustableFrom, adjustableTo }: { r: WeekRow; adjustableFrom: string; adjustableTo: string }) {
  const editable = r.week_start >= adjustableFrom && r.week_start <= adjustableTo
  const tone = r.history ? "bg-[#F9FAFB] text-[#6B7280]" : r.week_offset === 0 ? "bg-[#EFF6FF]" : "bg-white"
  return (
    <tr className={`border-t border-[#F3F4F6] ${tone}`}>
      <WeekCell r={r} />
      <td className={`${TD} text-[#9CA3AF]`}>{fmtUsd(r.projected)}</td>
      <td className={TD}>{fmtUsd(r.promise_to_pay)}</td>
      {IN_COLS.map((c) => <PnlCell key={c.key} r={r} k={c.key} />)}
      <td className={TD}>
        <AdjustmentCell weekStart={r.week_start} weekEnd={r.week_end} direction="in"
          total={r.manual_in} items={r.manual_in_items} editable={editable} />
      </td>
      <td className={`${TD} bg-[#ECFDF5] font-semibold`}>{fmtUsd(r.cash_in)}</td>
      <td className={TD} title={r.out_basis ?? undefined}>
        {fmtUsd(r.settlements)}
        {r.out_basis === "run-rate" && <sup className="ml-0.5 text-[9px] text-[#B45309]" title="After McLeod's last scheduled pay run — 3-week average">rr</sup>}
      </td>
      <td className={TD}>{fmtUsd(r.ap)}</td>
      {OUT_COLS.map((c) => <PnlCell key={c.key} r={r} k={c.key} />)}
      <td className={TD}>
        <AdjustmentCell weekStart={r.week_start} weekEnd={r.week_end} direction="out"
          total={r.manual_out} items={r.manual_out_items} editable={editable} />
      </td>
      <td className={`${TD} bg-[#FEF2F2] font-semibold`}>{fmtUsd(r.cash_out)}</td>
      <td className={`${TD} font-semibold ${signTone(r.net)}`}>{fmtUsd(r.net)}</td>
      <td className={`${TD} ${signTone(r.cumulative)}`}>{r.history ? "" : fmtUsd(r.cumulative)}</td>
    </tr>
  )
}

export function CashflowTable({ rows, adjustableFrom, adjustableTo }: {
  rows: WeekRow[]
  adjustableFrom: string
  adjustableTo: string
}) {
  const group = "px-2 py-1 text-center text-[10px] font-semibold uppercase tracking-wider"
  return (
    <div className="overflow-x-auto rounded-xl border border-[#E5E7EB] bg-white shadow-sm">
      <table className="w-full text-xs">
        <thead className="bg-[#F9FAFB] text-[#6B7280]">
          <tr>
            <th className="sticky left-0 z-10 bg-[#F9FAFB]" />
            <th className={group} colSpan={2}>AR Collections</th>
            <th className={`${group} text-[#047857]`} colSpan={4}>Other Incomes</th>
            <th className={group}>Manual</th>
            <th className={group} />
            <th className={group} colSpan={2}>Operational</th>
            <th className={`${group} text-[#B91C1C]`} colSpan={6}>P&amp;L Sandbox</th>
            <th className={group}>Manual</th>
            <th className={group} colSpan={3} />
          </tr>
          <tr>
            <th className="sticky left-0 z-10 bg-[#F9FAFB] px-2 py-1.5 text-left font-medium">Week (Sat – Fri)</th>
            <th className={TH} title="Reference only — if every customer paid on the invoice due date. NOT in Cash In or Net.">Projected (ref.)</th>
            <th className={TH} title="Open balance of orders with a confirmed customer payment date (AR Collections follow-ups)">Promise to Pay</th>
            {IN_COLS.map((c) => <th key={c.key} className={TH} title={c.tip}>{c.label}</th>)}
            <th className={TH} title="Other Cash In entered by Finance — click a cell to add or remove lines">Other Cash In</th>
            <th className={`${TH} text-[#047857]`} title="Promise to Pay + Other Incomes + Manual">Cash In</th>
            <th className={TH} title="Settlement Projections – payments schedule (McLeod)">Settlements</th>
            <th className={TH} title="Accounts Payable – Projected Payments, excluding vendors projected from the Sandbox">Accounts Payable</th>
            {OUT_COLS.map((c) => <th key={c.key} className={TH} title={c.tip}>{c.label}</th>)}
            <th className={TH} title="Other Cash Out entered by Finance — click a cell to add or remove lines">Other Cash Out</th>
            <th className={`${TH} text-[#B91C1C]`}>Cash Out</th>
            <th className={TH}>Net</th>
            <th className={TH}>Cumulative</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <Row key={`${r.history ? "h" : "f"}-${r.week_start}`} r={r}
              adjustableFrom={adjustableFrom} adjustableTo={adjustableTo} />
          ))}
        </tbody>
      </table>
    </div>
  )
}
