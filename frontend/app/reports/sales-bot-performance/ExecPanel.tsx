"use client"

import { fmtInt, fmtPct, type ExecRow, type Summary } from "@/lib/sales-bot-performance-api"
import { useSortable, SortableTh } from "@/components/SortableTable"
import { Panel, TD } from "./ui"

function Line({ r, total = false }: { r: ExecRow; total?: boolean }) {
  return (
    <tr className={total ? "bg-[#F9FAFB] font-semibold" : "hover:bg-[#F9FAFB]"}>
      <td className={TD}>{r.division}</td>
      <td className={TD}>{r.salesperson}</td>
      <td className={`${TD} text-right`}>{fmtInt(r.contacted)}</td>
      <td className={`${TD} text-right`}>{fmtInt(r.emails)}</td>
      <td className={`${TD} text-right`}>{fmtInt(r.active)}</td>
      <td className={`${TD} text-right`}>{fmtInt(r.engaged)}</td>
      <td className={`${TD} text-right`}>{fmtPct(r.reply_rate)}</td>
      <td className={`${TD} text-right`}>{fmtInt(r.dm)}</td>
      <td className={`${TD} text-right`}>{fmtPct(r.dm_rate)}</td>
    </tr>
  )
}

export function ExecPanel({ data }: { data: Summary["by_exec"] }) {
  const sort = useSortable(data.rows, null)
  return (
    <Panel
      title="Performance by Sales Exec"
      hint="Companies each rep's bot contacted in the selected period. Reply rate = Engaged (New Lead … Won/Lost) ÷ In Pipedrive. Success rate = Reached DM … Won/Lost ÷ In Pipedrive. Stages are where the deals stand now."
    >
      <div className="overflow-x-auto">
        <table className="w-full min-w-[820px] text-xs">
          <thead className="bg-[#0070C0] text-[11px] uppercase text-white">
            <tr>
              <SortableTh label="Division" columnKey="division" state={sort} />
              <SortableTh label="Salesperson" columnKey="salesperson" state={sort} />
              <SortableTh label="Companies contacted" columnKey="contacted" state={sort} align="right" />
              <SortableTh label="Emails sent" columnKey="emails" state={sort} align="right" />
              <SortableTh label="In Pipedrive" columnKey="active" state={sort} align="right" />
              <SortableTh label="Engaged accounts" columnKey="engaged" state={sort} align="right" />
              <SortableTh label="Reply rate %" columnKey="reply_rate" state={sort} align="right" />
              <SortableTh label="Reached DM+" columnKey="dm" state={sort} align="right" />
              <SortableTh label="Success rate %" columnKey="dm_rate" state={sort} align="right" />
            </tr>
          </thead>
          <tbody>
            {sort.sorted.map((r) => <Line key={r.rep} r={r} />)}
            <Line r={data.total} total />
          </tbody>
        </table>
      </div>
    </Panel>
  )
}
