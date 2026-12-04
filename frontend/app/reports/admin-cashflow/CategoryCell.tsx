"use client"

import {
  useSetAgingCategory,
  type AgingCategoryFields,
  type AgingCategoryOption,
} from "@/lib/admin-cashflow-api"

// Admin Aging Update PDF (2026-12-04) R1 — "Category" column on the two unbilled
// tables, right after "$ Revenue". Plain <select> (no Base UI / Radix popover)
// so it works inside the table's overflow-auto box and the Expand pop-up alike.
// Stored per (company, order) in the hub: an order in BOTH tables shares it.

export const CATEGORY_UNAVAILABLE_TITLE =
  "Categories are temporarily unavailable — the table itself is current"

function fmtWhen(iso: string | null | undefined): string {
  if (!iso) return ""
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ""
  return d.toLocaleString("en-US", {
    timeZone: "America/Chicago",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  })
}

export function categoryTitle(
  row: AgingCategoryFields,
  options: AgingCategoryOption[],
): string | undefined {
  const opt = options.find((o) => o.code === row.category)
  const parts: string[] = []
  if (opt?.hint) parts.push(opt.hint)
  if (row.category_by) {
    const when = fmtWhen(row.category_at)
    parts.push(`Set by ${row.category_by}${when ? ` · ${when} CST` : ""}`)
  }
  return parts.length ? parts.join("\n") : undefined
}

export function CategoryCell({
  row,
  options,
  available,
}: {
  row: AgingCategoryFields & { id: string | null; company_id: string }
  options: AgingCategoryOption[]
  available: boolean
}) {
  const setCategory = useSetAgingCategory()
  const value = row.category ?? ""
  // A code retired from the list keeps showing as itself rather than as blank.
  const retired = value !== "" && !options.some((o) => o.code === value)
  // No key ⇒ the PUT would 422 on every pick: show it, but never pretend it saves.
  const disabled =
    !available || !row.id || !row.company_id || options.length === 0 || setCategory.isPending

  return (
    <select
      aria-label={`Category for order ${row.id ?? ""}`}
      value={value}
      disabled={disabled}
      title={available ? categoryTitle(row, options) : CATEGORY_UNAVAILABLE_TITLE}
      onChange={(e) => {
        if (!row.id || !row.company_id) return
        setCategory.mutate({
          company_id: row.company_id,
          order_id: row.id,
          category: e.target.value || null,
        })
      }}
      className={`w-[190px] max-w-[220px] truncate rounded-md border px-1.5 py-0.5 text-[11px] ${
        value
          ? "border-[#FCD34D] bg-[#FFFBEB] text-[#92400E]"
          : "border-[#E5E7EB] bg-white text-[#6B7280]"
      } disabled:cursor-not-allowed disabled:opacity-60`}
    >
      <option value="">—</option>
      {retired && <option value={value}>{value}</option>}
      {options.map((o) => (
        <option key={o.code} value={o.code} title={o.hint ?? undefined}>
          {o.label}
        </option>
      ))}
    </select>
  )
}
