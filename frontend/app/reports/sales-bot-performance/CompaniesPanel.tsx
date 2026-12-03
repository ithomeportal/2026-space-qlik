"use client"

import { useEffect, useState } from "react"
import {
  fmtInt,
  fmtRevenue,
  filtersQuery,
  useCompanies,
  websiteHref,
  type Filters,
  type Scope,
} from "@/lib/sales-bot-performance-api"
import { useSortable, SortableTh } from "@/components/SortableTable"
import { ErrorBox, Loading, Panel, TD } from "./ui"

const PAGE = 200

const SCOPES: { k: Scope; label: string; hint: string }[] = [
  { k: "contacted", label: "Contacted", hint: "emailed in the period — the Companies Contacted card" },
  { k: "sourced", label: "All sourced", hint: "sourced by the bot in the period, emailed or not" },
]

/** `scope` lives in the URL (`&scope=sourced`) so the Companies Sourced card can open it. */
export function CompaniesPanel({ filters, scope, setScope }: {
  filters: Filters
  scope: Scope
  setScope: (s: Scope) => void
}) {
  const [shown, setShown] = useState(PAGE)
  const { data, error, isLoading, isFetching } = useCompanies(filters, scope)
  const key = filtersQuery(filters)
  useEffect(() => setShown(PAGE), [key])
  const rows = data?.data ?? []
  const sort = useSortable(rows, "salesperson", "asc")
  const visible = sort.sorted.slice(0, shown)

  const toggle = (
    <div className="flex rounded-lg border border-[#E5E7EB] text-xs">
      {SCOPES.map((s) => (
        <button
          key={s.k}
          type="button"
          title={s.hint}
          onClick={() => {
            setScope(s.k)
            setShown(PAGE)
          }}
          className={`px-3 py-1.5 first:rounded-l-lg last:rounded-r-lg ${
            scope === s.k ? "bg-[#0070C0] font-semibold text-white" : "text-[#6B7280] hover:text-[#111827]"
          }`}
        >
          {s.label}
        </button>
      ))}
    </div>
  )

  return (
    <Panel
      title={`Companies${data ? ` (${fmtInt(data.meta.total)})` : ""}`}
      hint={SCOPES.find((s) => s.k === scope)?.hint}
      right={toggle}
    >
      {error ? <ErrorBox error={error} /> : isLoading ? <Loading /> : (
        <div className={`overflow-x-auto ${isFetching ? "opacity-60" : ""}`}>
          <table className="w-full min-w-[1200px] text-xs">
            <thead className="bg-[#0070C0] text-[11px] uppercase text-white">
              <tr>
                <SortableTh label="Company" columnKey="company" state={sort} />
                <SortableTh label="Domain" columnKey="domain" state={sort} />
                <SortableTh label="Industry" columnKey="industry" state={sort} />
                <SortableTh label="Revenue" columnKey="revenue_usd" state={sort} />
                <SortableTh label="Employees" columnKey="employees" state={sort} />
                <SortableTh label="Salesperson" columnKey="salesperson" state={sort} />
                <SortableTh label="State" columnKey="state" state={sort} />
                <SortableTh label="Sourced on" columnKey="sourced_on" state={sort} />
                <SortableTh label="Contacts" columnKey="contacts" state={sort} align="right" />
                <SortableTh label="Emails" columnKey="emails" state={sort} align="right" />
                <SortableTh label="In Pipedrive" columnKey="in_pipedrive" state={sort} />
                <SortableTh label="Stage" columnKey="stage_order" state={sort} />
              </tr>
            </thead>
            <tbody>
              {visible.map((r) => {
                const href = websiteHref(r.domain)
                return (
                  <tr key={r.id} className="hover:bg-[#F9FAFB]">
                    <td className={`${TD} font-medium`}>{r.company}</td>
                    <td className={TD}>
                      {href ? (
                        <a href={href} target="_blank" rel="noopener noreferrer" className="text-[#0070C0] hover:underline">
                          {r.domain}
                        </a>
                      ) : (r.domain ?? "—")}
                    </td>
                    <td className={TD}>{r.industry}</td>
                    <td className={`${TD} whitespace-nowrap`}>{fmtRevenue(r.revenue_usd)}</td>
                    <td className={TD}>{r.employees ?? "—"}</td>
                    <td className={TD}>{r.salesperson}</td>
                    <td className={TD}>{r.state ?? "—"}</td>
                    <td className={`${TD} whitespace-nowrap`}>{r.sourced_on}</td>
                    <td className={`${TD} text-right`}>{r.contacts}</td>
                    <td className={`${TD} text-right`}>{r.emails}</td>
                    <td className={TD}>{r.in_pipedrive ? "yes" : "no"}</td>
                    <td className={TD}>{r.stage}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          {rows.length > shown && (
            <div className="pt-3 text-center">
              <button
                type="button"
                onClick={() => setShown((n) => n + PAGE)}
                className="rounded-md border border-[#D1D5DB] px-4 py-1.5 text-xs text-[#374151] hover:border-[#0070C0]"
              >
                Show more ({fmtInt(shown)} of {fmtInt(rows.length)})
              </button>
            </div>
          )}
        </div>
      )}
    </Panel>
  )
}
