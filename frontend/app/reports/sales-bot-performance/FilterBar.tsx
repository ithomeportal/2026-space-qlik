"use client"

import { useEffect, useState } from "react"
import { CollapsibleFilterBar } from "@/components/CollapsibleFilterBar"
import { DEFAULT_FILTERS, RANGES, filtersQuery, type Filters, type Status } from "@/lib/sales-bot-performance-api"

const LABEL = "mb-0.5 block text-[10px] font-semibold uppercase tracking-wide text-[#6B7280]"
const INPUT = "h-8 rounded-md border border-[#D1D5DB] bg-white px-2 text-xs text-[#111827] focus:border-[#0070C0] focus:outline-none"

/**
 * (1) date presets apply at once; (2) the search filters are a DRAFT until Apply
 * (PDF: Apply / Clear). Typing a From/To date makes the window custom.
 */
export function FilterBar({ value, options, onChange }: {
  value: Filters
  options: Status["options"] | undefined | null
  onChange: (next: Filters) => void
}) {
  const [draft, setDraft] = useState<Filters>(value)
  // Reset the draft only when the COMMITTED filters change — a tab switch rewrites the
  // URL (new object, same filters) and must not wipe what the user typed but not applied.
  const committed = filtersQuery(value)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => setDraft(value), [committed])

  const set = (patch: Partial<Filters>) => setDraft((d) => ({ ...d, ...patch }))
  const apply = () => {
    const custom = Boolean(draft.start || draft.end)
    onChange({ ...draft, range: custom ? "custom" : draft.range === "custom" ? "all" : draft.range })
  }
  const reps = (options?.reps ?? []).filter((r) => !draft.division || r.division === draft.division)

  return (
    <CollapsibleFilterBar>
      <div className="mx-auto w-full max-w-[1600px] space-y-2 px-6 py-3">
        <div className="flex flex-wrap gap-2">
          {RANGES.map((r) => (
            <button
              key={r.k}
              type="button"
              onClick={() => onChange({ ...value, range: r.k, start: "", end: "" })}
              className={`rounded-md border px-4 py-1.5 text-xs ${
                value.range === r.k
                  ? "border-[#0070C0] bg-[#0070C0] font-semibold text-white"
                  : "border-[#E5E7EB] bg-white text-[#374151] hover:border-[#0070C0]"
              }`}
            >
              {r.label}
            </button>
          ))}
          {value.range === "custom" && (
            <span className="self-center rounded-full bg-[#DBEAFE] px-2 py-0.5 text-[11px] text-[#1D4ED8]">
              Custom: {value.start || "…"} → {value.end || "…"}
            </span>
          )}
        </div>
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            apply()
          }}
        >
          <label className="min-w-[220px] flex-1">
            <span className={LABEL}>Search</span>
            <input
              className={`${INPUT} w-full`}
              placeholder="Name, domain, industry, salesperson, state…"
              maxLength={100}
              value={draft.search}
              onChange={(e) => set({ search: e.target.value })}
            />
          </label>
          <label>
            <span className={LABEL}>From</span>
            <input type="date" className={INPUT} value={draft.start} max={draft.end || undefined} onChange={(e) => set({ start: e.target.value })} />
          </label>
          <label>
            <span className={LABEL}>To</span>
            <input type="date" className={INPUT} value={draft.end} min={draft.start || undefined} onChange={(e) => set({ end: e.target.value })} />
          </label>
          <Select label="Division" value={draft.division} onChange={(v) => set({ division: v, rep: "" })}
            options={(options?.divisions ?? []).map((d) => ({ v: d, l: d }))} />
          <Select label="Salesperson" value={draft.rep} onChange={(v) => set({ rep: v })}
            options={reps.map((r) => ({ v: r.key, l: r.name }))} />
          <Select label="Industry" value={draft.industry} onChange={(v) => set({ industry: v })}
            options={(options?.industries ?? []).map((i) => ({ v: i, l: i }))} />
          <Select label="State" value={draft.state} onChange={(v) => set({ state: v })}
            options={(options?.states ?? []).map((s) => ({ v: s, l: s }))} />
          <Select label="In Pipedrive" value={draft.inPipedrive} onChange={(v) => set({ inPipedrive: v })}
            options={[{ v: "yes", l: "Yes" }, { v: "no", l: "No" }]} />
          <div className="flex gap-2">
            <button type="submit" className="h-8 rounded-md bg-[#0070C0] px-4 text-xs font-semibold text-white hover:bg-[#005A9C]">
              Apply
            </button>
            <button
              type="button"
              onClick={() => onChange(DEFAULT_FILTERS)}
              className="h-8 rounded-md bg-[#E5E7EB] px-4 text-xs font-semibold text-[#374151] hover:bg-[#D1D5DB]"
            >
              Clear
            </button>
          </div>
        </form>
      </div>
    </CollapsibleFilterBar>
  )
}

function Select({ label, value, options, onChange }: {
  label: string
  value: string
  options: { v: string; l: string }[]
  onChange: (v: string) => void
}) {
  return (
    <label>
      <span className={LABEL}>{label}</span>
      <select className={`${INPUT} max-w-[200px]`} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">Any</option>
        {options.map((o) => (
          <option key={o.v} value={o.v}>
            {o.l}
          </option>
        ))}
      </select>
    </label>
  )
}
