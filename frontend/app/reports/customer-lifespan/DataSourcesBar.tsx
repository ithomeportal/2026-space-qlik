"use client"

import { useState } from "react"
import { ChevronDown, ChevronUp } from "lucide-react"
import {
  fmtDate,
  fmtInt,
  fmtUsd,
  useFreshness,
  type Reconciliation,
} from "@/lib/customer-lifespan-api"

function parseRecon(raw: string | null): Reconciliation | null {
  if (!raw) return null
  try {
    return JSON.parse(raw) as Reconciliation
  } catch {
    return null
  }
}

function fmtStamp(ts: string | null | undefined): string {
  if (!ts) return "—"
  return new Date(ts).toLocaleString("en-US", {
    month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZone: "America/Chicago",
  }) + " CT"
}

/** "Data as of" + where the rows come from + the workbook-vs-datalake check (§54).
 *  Since 2026-12-02 the datalake (TMS + TMS3, hourly) is the record from 2021 — the same
 *  orders as Sales – Attrition to OPs; the workbook only fills 2016-2020. */
export function DataSourcesBar({ asOf }: { asOf: string | undefined }) {
  const { data } = useFreshness()
  const [open, setOpen] = useState(false)
  const f = data?.data
  const recon = parseRecon(f?.reconciliation ?? null)
  const excel = f?.sources.find((s) => s.source === "excel")
  const v4 = f?.sources.find((s) => s.source === "v4")
  const failed = f?.last_sync?.status === "failed"
  // ~115 of 207,800 workbook orders are not in the mirror for good (2026-12-02: person-code teams
  // Attrition to OPs also leaves out, a few never in v4): judge the share, not zero.
  const reconOk = recon !== null && recon.missing_in_datalake <= Math.max(10, recon.excel_orders * 0.001)
  return (
    <div className="rounded-lg border border-[#E5E7EB] bg-white px-3 py-2 text-[11px] text-[#6B7280]">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-medium text-[#111827]">Data as of {fmtDate(asOf)}</span>
        <span>· 2016 → {fmtDate(f?.excel_last_ship)} from the 2016-2026 workbook</span>
        <span>
          · McLeod datalake (TMS + TMS3) since {fmtDate(f?.cutover)}, synced {fmtStamp(f?.last_ok_sync_at)} —
          same orders as Sales – Attrition to OPs
        </span>
        {recon && (
          <span className={`rounded-full px-2 py-0.5 ${reconOk ? "bg-[#D1FAE5] text-[#065F46]" : "bg-[#FEF3C7] text-[#92400E]"}`}>
            workbook check: {fmtInt(recon.matched)}/{fmtInt(recon.excel_orders)} orders in the datalake
          </span>
        )}
        {f?.owners_refresh && (
          <span>· Sales Exec. from Pipedrive, read {fmtStamp(f.owners_refresh.last_ok_at)}</span>
        )}
        {f?.owners_refresh?.last_status === "failed" && (
          <span className="rounded-full bg-[#FEF3C7] px-2 py-0.5 text-[#92400E]">last Pipedrive read failed</span>
        )}
        {failed && (
          <span className="rounded-full bg-[#FEE2E2] px-2 py-0.5 text-[#991B1B]">last sync failed</span>
        )}
        <button onClick={() => setOpen((o) => !o)} className="ml-auto flex items-center gap-1 text-[#1B3A5C]">
          Data sources {open ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
        </button>
      </div>
      {open && f && (
        <div className="mt-2 grid gap-2 border-t border-[#F3F4F6] pt-2 md:grid-cols-3">
          <div>
            <div className="font-semibold text-[#111827]">Workbook (Excel)</div>
            {fmtInt(excel?.orders)} orders used · {fmtDate(excel?.first_ship)} → {fmtDate(excel?.last_ship)}
            <br />363,028 movements summed per order; customers keyed by McLeod ID. Its 2021 →{" "}
            {fmtDate(f.workbook_last_ship)} rows are replaced by the datalake.
          </div>
          <div>
            <div className="font-semibold text-[#111827]">Datalake (mcleod_gld_budget_report_v4)</div>
            {fmtInt(v4?.orders)} orders · {fmtDate(v4?.first_ship)} → {fmtDate(v4?.last_ship)}
            <br />TMS + TMS3 (Unilink MX), delivered + in progress, ship date = origin departure. A load is
            an order with revenue; Unilink and Oiltex are not customers. Re-read every hour at :35 CT.
            {f.last_sync?.error && <><br /><span className="text-[#991B1B]">{f.last_sync.error}</span></>}
          </div>
          {recon && (
            <div>
              <div className="font-semibold text-[#111827]">
                Workbook vs datalake · {fmtDate(recon.window[0])} → {fmtDate(recon.window[1])}
              </div>
              {fmtInt(recon.matched)} of {fmtInt(recon.excel_orders)} workbook orders found in the datalake
              {recon.missing_in_datalake > 0 && `, ${fmtInt(recon.missing_in_datalake)} missing`}
              {recon.voided_in_datalake > 0 && `, ${fmtInt(recon.voided_in_datalake)} voided since`}.
              <br />Revenue {fmtUsd(recon.excel_revenue)} vs {fmtUsd(recon.datalake_revenue)}
              {" "}(Δ {fmtUsd(recon.revenue_diff)}; the datalake stores whole dollars).
              <br />{fmtInt(recon.gap_fill_orders)} datalake orders the workbook does not hold
              ({fmtUsd(recon.gap_fill_revenue)}); the report counts the datalake.
            </div>
          )}
        </div>
      )}
    </div>
  )
}
