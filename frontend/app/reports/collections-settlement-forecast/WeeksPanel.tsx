"use client"

import { AlertTriangle, Loader2 } from "lucide-react"
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts"
import {
  fmtDay,
  fmtUsd,
  fmtUsdCompact,
  useWeeks,
  type WeekRow,
  type WeeksMeta,
} from "@/lib/collections-settlement-forecast-api"
import { CashflowTable } from "./CashflowTable"
import { ErrorBox } from "./ThisWeekPanel"

function Chart({ rows }: { rows: WeekRow[] }) {
  const data = rows.map((r) => ({
    label: fmtDay(r.week_end),
    in: r.cash_in,
    out: r.cash_out === null ? null : -r.cash_out,
    cumulative: r.cumulative,
  }))
  return (
    <div className="h-72 rounded-xl border border-[#E5E7EB] bg-white p-3 shadow-sm">
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart data={data} margin={{ top: 8, right: 16, bottom: 0, left: 8 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#F3F4F6" />
          <XAxis dataKey="label" tick={{ fontSize: 11 }} />
          <YAxis tickFormatter={(v: number) => fmtUsdCompact(v)} tick={{ fontSize: 11 }} width={70} />
          <Tooltip formatter={(v) => fmtUsd(typeof v === "number" ? Math.abs(v) : null)} />
          <Legend wrapperStyle={{ fontSize: 11 }} />
          <Bar dataKey="in" name="Cash in" fill="#10B981" />
          <Bar dataKey="out" name="Cash out" fill="#F87171" />
          <Line dataKey="cumulative" name="Cumulative net" stroke="#1B3A5C" strokeWidth={2} dot={false} />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  )
}

function Gaps({ gaps }: { gaps: string[] }) {
  if (!gaps.length) return null
  return (
    <div className="rounded-lg border border-[#FDE68A] bg-[#FFFBEB] p-3 text-xs text-[#92400E]">
      <div className="mb-1 flex items-center gap-1 font-semibold">
        <AlertTriangle className="h-3.5 w-3.5" /> Some figures are unknown (shown as —, never $0)
      </div>
      <ul className="list-disc space-y-0.5 pl-5">{gaps.map((g) => <li key={g}>{g}</li>)}</ul>
    </div>
  )
}

function Notes({ m }: { m: WeeksMeta }) {
  return (
    <div className="space-y-1 text-[11px] text-[#6B7280]">
      <p>
        <b>Cash In</b> = Promise to Pay + Other Incomes + Other Cash In. <b>Cash Out</b> = Settlements + Accounts
        Payable + Payroll + Loans + Shareholder Distribution + SEEK Loan + Analysis Charge + Allie &amp; Ollie + Other
        Cash Out. <b>Net</b> = Cash In − Cash Out; <b>Cumulative</b> = running Net from this week.
        <b> Projected</b> (everything paid on its due date) is a reference column and never enters Net.
      </p>
      <p>
        Every Monday the week&apos;s Projected, Promise to Pay, Settlements and AP are locked (lock icon) and no longer move as
        invoices are paid; locked past weeks are listed above this week. P&amp;L Sandbox lines use the month&apos;s
        Sdb; a month without a Sandbox entry yet carries the last entered month (<sup>c</sup>). AP excludes vendors
        projected from the Sandbox ({m.ap_excluded_vendor_codes.join(", ")}). Settlements McLeod schedules beyond
        its weekly buckets ({fmtUsd(m.settlements_unplaced)}) are not placed in a week. This week&apos;s committed
        basis (Daniela) is {fmtUsd(m.this_week_committed_in)}; typical collected week {fmtUsd(m.typical_week)}.
      </p>
    </div>
  )
}

export function WeeksPanel() {
  const { data, isLoading, error } = useWeeks()
  if (error) return <ErrorBox error={error} />
  if (isLoading || !data) {
    return (
      <div className="flex h-48 items-center justify-center">
        <Loader2 className="h-5 w-5 animate-spin text-[#6B7280]" />
      </div>
    )
  }
  const rows = data.data
  const m = data.meta
  return (
    <div className="space-y-4">
      <Chart rows={rows.filter((r) => !r.history)} />
      <Gaps gaps={m.gaps ?? []} />
      <CashflowTable rows={rows} adjustableFrom={m.adjustable_from} adjustableTo={m.adjustable_to} />
      <Notes m={m} />
    </div>
  )
}
