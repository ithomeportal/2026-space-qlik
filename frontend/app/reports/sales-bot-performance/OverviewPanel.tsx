"use client"

import {
  STAGES,
  fmtCt,
  fmtInt,
  useActionNeeded,
  waitingFor,
  type Filters,
  type IndustryRow,
  type Summary,
} from "@/lib/sales-bot-performance-api"
import { useSortable, SortableTh } from "@/components/SortableTable"
import { ErrorBox, Loading, Panel, TD, TH } from "./ui"

// Won / Lost carry the PDF's green / red headers.
const STAGE_TH: Record<string, string> = { won: "bg-[#16A34A]", lost: "bg-[#DC2626]" }

// Request 2026-12-03: the % sits UNDER its number — side by side ("2 2.0%") read as one figure.
function StageCell({ n, pct }: { n: number; pct: number | null }) {
  if (!n) return <span className="text-[#9CA3AF]">0</span>
  return (
    <span className="inline-flex flex-col items-center leading-tight">
      <span className="font-semibold">{fmtInt(n)}</span>
      {pct != null && <span className="text-[10px] text-[#6B7280]">{pct.toFixed(1)}%</span>}
    </span>
  )
}

function IndustryLine({ r, total = false }: { r: IndustryRow; total?: boolean }) {
  const cls = total ? "bg-[#F9FAFB] font-semibold" : r.pursued ? "" : "text-[#6B7280]"
  return (
    <tr className={cls}>
      <td className={`${TD} whitespace-nowrap`}>{r.industry}</td>
      <td className={`${TD} text-center font-semibold`}>{fmtInt(r.contacted)}</td>
      <td className={`${TD} text-center`}>{fmtInt(r.other)}</td>
      {STAGES.map((s) => (
        <td key={s.k} className={`${TD} text-center`}>
          {s.k === "onhold" ? fmtInt(r.stages.onhold) : <StageCell n={r.stages[s.k]} pct={r.stage_pct[s.k]} />}
        </td>
      ))}
    </tr>
  )
}

export function IndustryTable({ data }: { data: Summary["industry"] }) {
  const pursued = data.rows.filter((r) => r.pursued)
  const others = data.rows.filter((r) => !r.pursued && r.contacted > 0)
  return (
    <Panel
      title="Progress in Pipedrive, by industry"
      hint={
        <>
          Companies contacted in the selected period, and where their Pipedrive deal stands NOW.{" "}
          <b>Other</b> = contacted companies not active in Pipedrive (no deal, deleted, or Deactivated).
          Stage % = companies in that stage ÷ (Contacted − Other). Grey rows: industries the bot contacted
          before Sales narrowed the list — kept so the Total equals Companies Contacted.
        </>
      }
    >
      <div className="overflow-x-auto">
        <table className="w-full min-w-[1100px] text-xs">
          <thead>
            <tr>
              <th className={TH}>Industry</th>
              <th className={`${TH} text-center`}>Contacted</th>
              <th className={`${TH} text-center`}>Other</th>
              {STAGES.map((s) => (
                <th key={s.k} className={`${TH} text-center ${STAGE_TH[s.k] ?? ""}`}>
                  {s.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {pursued.map((r) => <IndustryLine key={r.industry} r={r} />)}
            {others.map((r) => <IndustryLine key={r.industry} r={r} />)}
            <IndustryLine r={data.total} total />
          </tbody>
        </table>
      </div>
    </Panel>
  )
}

export function ActionNeeded({ filters }: { filters: Filters }) {
  const { data, error, isLoading } = useActionNeeded(filters)
  const rows = data?.data ?? []
  const sort = useSortable(rows, "waiting_since", "asc")
  return (
    <Panel
      title={`Action needed${data ? ` (${rows.length})` : ""}`}
      hint="Contacts who replied and are waiting for a response from us: the reply's item is still open in the Sales Console and the deal has not been moved past On Hold. Answer from your mailbox, move the Pipedrive deal, then click “Mark done” in the console. Not limited by the date filter — an open reply stays open."
    >
      {error ? <ErrorBox error={error} /> : isLoading ? <Loading height="h-24" /> : rows.length === 0 ? (
        <p className="py-4 text-center text-xs text-[#6B7280]">Nobody is waiting on us.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[900px] text-xs">
            <thead className="bg-[#0070C0] text-[11px] uppercase text-white">
              <tr>
                <SortableTh label="Division" columnKey="division" state={sort} />
                <SortableTh label="Salesperson" columnKey="salesperson" state={sort} />
                <SortableTh label="Company" columnKey="company" state={sort} />
                <SortableTh label="Industry" columnKey="industry" state={sort} />
                <SortableTh label="Reply to" columnKey="reply_to" state={sort} />
                <SortableTh label="Waiting since (CT)" columnKey="waiting_since" state={sort} />
                <SortableTh label="Replies" columnKey="replies" state={sort} align="right" />
                <SortableTh label="Stage" columnKey="stage" state={sort} />
              </tr>
            </thead>
            <tbody>
              {sort.sorted.map((r) => (
                <tr key={`${r.company}|${r.reply_to}`} className="hover:bg-[#F9FAFB]">
                  <td className={TD}>{r.division}</td>
                  <td className={TD}>{r.salesperson}</td>
                  <td className={`${TD} font-medium`}>{r.company}</td>
                  <td className={TD}>{r.industry ?? "—"}</td>
                  <td className={`${TD} font-mono text-[11px]`}>{r.reply_to}</td>
                  <td className={`${TD} whitespace-nowrap`}>
                    {fmtCt(r.waiting_since)}
                    <span className="ml-1 text-[10px] font-semibold text-[#B45309]">{waitingFor(r.waiting_since)}</span>
                  </td>
                  <td className={`${TD} text-right`}>{r.replies}</td>
                  <td className={TD}>{r.stage}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  )
}
