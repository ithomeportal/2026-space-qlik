"use client"

// ---------------------------------------------------------------------------
// PDF "space -- Ops Portal Updates" (2026-11-30) R1 — the By Order "Cust Credit"
// tab. McLeod customer master (cashflow_prod.customer_info): active customers
// of the portal's teams, three columns verbatim from the PDF. A small, fully
// fetched set (~470 rows at most), so every column sorts client-side.
//
// A customer billed from both McLeod companies has two rows (TMS + TMS3, the
// MX one at $0 on every row, 2026-11-30); the "MX" badge tells them apart
// without adding a column the PDF did not ask for.
// ---------------------------------------------------------------------------

import {
  fmtUsd,
  type OppCustomerCreditMeta,
  type OppCustomerCreditRow,
} from "@/lib/ops-portal-overview-api"
import { SortableTh, useSortable, type SortDir } from "@/components/SortableTable"

const CREDIT_COLUMNS: {
  label: string
  key: keyof OppCustomerCreditRow
  align: "left" | "right"
}[] = [
  { label: "Customer", key: "customer_name", align: "left" },
  { label: "Available Credit", key: "available_credit", align: "right" },
  { label: "Balance", key: "balance", align: "right" },
]

// Money columns lead with desc (biggest first); Customer asc.
function creditDirForKey(key: string): SortDir {
  return key === "customer_name" ? "asc" : "desc"
}

const MX_COMPANY = "TMS3"

function moneyClass(v: number): string {
  return v < 0 ? "text-[#DC2626]" : ""
}

export default function CustCreditTable({
  rows,
  meta,
  isLoading = false,
}: {
  rows: OppCustomerCreditRow[]
  meta?: OppCustomerCreditMeta
  isLoading?: boolean
}) {
  const { sorted, ...sortState } = useSortable<OppCustomerCreditRow>(
    rows,
    "available_credit",
    "desc",
    creditDirForKey,
  )
  const totals = meta?.totals
  return (
    <table className="w-full text-xs">
      <thead className="sticky top-0 z-10 bg-[#F9FAFB] text-[10px] uppercase text-[#6B7280]">
        <tr className="border-b border-[#E5E7EB]">
          {CREDIT_COLUMNS.map((c) => (
            <SortableTh
              key={c.key}
              label={c.label}
              columnKey={c.key}
              state={sortState}
              align={c.align}
            />
          ))}
        </tr>
        {totals && sorted.length > 0 && (
          <tr className="border-b border-[#E5E7EB] bg-[#EEF2F7] text-[11px] font-semibold normal-case text-[#1B3A5C]">
            <td className="px-2 py-1.5">Total · {sorted.length.toLocaleString()} customers</td>
            <td className={`px-2 py-1.5 text-right tabular-nums ${moneyClass(totals.available_credit)}`}>
              {fmtUsd(totals.available_credit)}
            </td>
            <td className={`px-2 py-1.5 text-right tabular-nums ${moneyClass(totals.balance)}`}>
              {fmtUsd(totals.balance)}
            </td>
          </tr>
        )}
      </thead>
      <tbody>
        {sorted.length === 0 ? (
          <tr>
            <td colSpan={CREDIT_COLUMNS.length} className="px-3 py-6 text-center text-[#9CA3AF]">
              {isLoading ? "Loading customer credit…" : "No active customers for this scope"}
            </td>
          </tr>
        ) : (
          sorted.map((r) => (
            <tr
              key={`${r.company_id}:${r.customer_id}`}
              className="border-b border-[#F3F4F6] hover:bg-[#FAFBFC]"
            >
              <td className="px-2 py-1.5 text-[#374151]">
                {r.customer_name || <span className="text-[#9CA3AF]">—</span>}
                {r.company_id === MX_COMPANY && (
                  <span
                    title="McLeod MX company (TMS3) record"
                    className="ml-1.5 rounded bg-[#F3F4F6] px-1 py-px text-[9px] font-semibold text-[#6B7280]"
                  >
                    MX
                  </span>
                )}
              </td>
              <td className={`px-2 py-1.5 text-right tabular-nums ${moneyClass(r.available_credit)}`}>
                {fmtUsd(r.available_credit)}
              </td>
              <td className={`px-2 py-1.5 text-right tabular-nums ${moneyClass(r.balance)}`}>
                {fmtUsd(r.balance)}
              </td>
            </tr>
          ))
        )}
      </tbody>
    </table>
  )
}

/** "Credit as of Nov 30, 6:01 PM" — McLeod republishes every 6 h. The wire is
 *  CST wall-clock without a zone, so it is formatted from its parts, never
 *  through `new Date()` (which would read it as the browser's local time). */
export function creditAsOfLabel(asOf: string | null | undefined): string {
  if (!asOf) return ""
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(asOf)
  if (!m) return ""
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
  const h = Number(m[4])
  const h12 = h % 12 === 0 ? 12 : h % 12
  return `Credit as of ${months[Number(m[2]) - 1]} ${Number(m[3])}, ${h12}:${m[5]} ${h < 12 ? "AM" : "PM"} CST`
}
