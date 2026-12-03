"use client"

import { keepPreviousData, useQuery } from "@tanstack/react-query"

// Sales-Bot Performance (request 2026-12-01). Definitions live in
// backend/app/services/sales_bot_core.py — this file only fetches and formats.

const BASE = "custom/sales-bot-performance"

export type RangeKey = "today" | "week" | "month" | "all" | "custom"
export type Scope = "contacted" | "sourced"

export interface Filters {
  range: RangeKey
  start: string // yyyy-mm-dd, custom only
  end: string
  search: string
  division: string // "" | CORP | DFW
  rep: string
  industry: string
  state: string
  inPipedrive: string // "" | yes | no
}

export const DEFAULT_FILTERS: Filters = {
  range: "all",
  start: "",
  end: "",
  search: "",
  division: "",
  rep: "",
  industry: "",
  state: "",
  inPipedrive: "",
}

/** "Companies Sourced This Week" — the card title follows the window (request 2026-12-03). */
export const RANGE_PHRASE: Record<RangeKey, string> = {
  today: "Today",
  week: "This Week",
  month: "This Month",
  all: "All Time",
  custom: "in Range",
}

export const RANGES: readonly { k: RangeKey; label: string }[] = [
  { k: "today", label: "Today" },
  { k: "week", label: "This week" },
  { k: "month", label: "This month" },
  { k: "all", label: "All time" },
]

export const STAGES = [
  { k: "onhold", label: "On Hold" },
  { k: "newlead", label: "New Lead" },
  { k: "reacheddm", label: "Reached DM" },
  { k: "scheduledcustomermeeting", label: "Scheduled Customer Meeting" },
  { k: "receivedlanestoquote", label: "Received Lanes to Quote" },
  { k: "quoted", label: "Quoted" },
  { k: "rateacceptedinbusiness", label: "Rate Accepted in Business" },
  { k: "won", label: "Won" },
  { k: "lost", label: "Lost" },
] as const
export type StageKey = (typeof STAGES)[number]["k"]

export interface Cards {
  /** Companies the bot sourced in the window, emailed or not (request 2026-12-03). */
  sourced: number
  contacted: number
  active: number
  emails: number
  engaged: number
  engaged_pct: number | null
  reply_rate: number | null
  dm: number
  dm_rate: number | null
}

export interface IndustryRow {
  industry: string
  pursued: boolean
  contacted: number
  other: number
  stages: Record<StageKey, number>
  stage_pct: Record<StageKey, number | null>
}

export interface ExecRow {
  rep: string
  salesperson: string
  division: string
  contacted: number
  emails: number
  active: number
  engaged: number
  reply_rate: number | null
  dm: number
  dm_rate: number | null
}

export interface Status {
  bot_active: boolean
  flag_updated_at: string | null
  snapshot_at: string | null
  snapshot_stale: boolean
  last_sent_at: string | null
  runs: { stage: string; status: string; started_at: string | null; finished_at: string | null }[]
  options: {
    reps: { key: string; name: string; division: string }[]
    divisions: string[]
    industries: string[]
    states: string[]
  }
}

export interface Summary {
  window: { range: RangeKey; start: string | null; end: string | null }
  cards: Cards
  industry: { rows: IndustryRow[]; total: IndustryRow }
  by_exec: { rows: ExecRow[]; total: ExecRow }
  status: Status | null
}

export interface CompanyRow {
  id: number
  company: string
  domain: string | null
  industry: string
  revenue_usd: number | null
  employees: string | null
  salesperson: string
  division: string
  state: string | null
  sourced_on: string
  contacts: number
  emails: number
  in_pipedrive: boolean
  stage: string
  stage_order: number
}

export interface ActionRow {
  division: string
  salesperson: string
  company: string
  industry: string | null
  reply_to: string
  waiting_since: string | null
  last_reply: string | null
  replies: number
  stage: string
}

async function apiGet<T>(path: string): Promise<T> {
  const res = await fetch(`/api/proxy/${BASE}/${path}`, { headers: { "Content-Type": "application/json" } })
  if (!res.ok) {
    let detail = ""
    try {
      detail = (await res.json())?.detail ?? ""
    } catch {
      detail = ""
    }
    throw new Error(`API error: ${res.status}${detail ? ` — ${detail}` : ""}`)
  }
  return res.json()
}

// Never retry an auth refusal or a client abort (§43).
const RETRY = {
  retry: (failureCount: number, error: unknown) => {
    const msg = error instanceof Error ? error.message : ""
    if (/\b401\b|\b403\b|\b404\b|\b422\b|abort/i.test(msg)) return false
    return failureCount < 2
  },
  retryDelay: (attempt: number) => Math.min(1000 * 2 ** attempt, 4000),
}

/** Every filter goes on the wire, so the queryKey (the path) covers all of them (§50). */
export function filtersQuery(f: Filters, withWindow = true): string {
  const p = new URLSearchParams()
  if (withWindow) {
    p.set("range", f.range)
    if (f.range === "custom") {
      if (f.start) p.set("start", f.start)
      if (f.end) p.set("end", f.end)
    }
  }
  if (f.search.trim()) p.set("search", f.search.trim())
  if (f.division) p.set("division", f.division)
  if (f.rep) p.set("rep", f.rep)
  if (f.industry) p.set("industry", f.industry)
  if (f.state) p.set("state", f.state)
  if (withWindow && f.inPipedrive) p.set("in_pipedrive", f.inPipedrive)
  return p.toString()
}

function useSection<T>(path: string) {
  return useQuery({
    queryKey: ["sales-bot-performance", path],
    queryFn: () => apiGet<T>(path),
    placeholderData: keepPreviousData,
    staleTime: 2 * 60_000,
    ...RETRY,
  })
}

export const useSummary = (f: Filters) =>
  useSection<{ success: boolean; data: Summary }>(`summary?${filtersQuery(f)}`)
export const useCompanies = (f: Filters, scope: Scope) =>
  useSection<{ success: boolean; data: CompanyRow[]; meta: { total: number } }>(
    `companies?${filtersQuery(f)}&scope=${scope}`,
  )
// Action needed ignores the window and In Pipedrive: an open reply stays open.
export const useActionNeeded = (f: Filters) =>
  useSection<{ success: boolean; data: ActionRow[]; meta: { total: number } }>(`action-needed?${filtersQuery(f, false)}`)

// ── formatting ───────────────────────────────────────────────────────────────
const CT = "America/Chicago"

export const fmtInt = (n: number | null | undefined) => (n == null ? "—" : n.toLocaleString("en-US"))
export const fmtPct = (n: number | null | undefined) => (n == null ? "—" : `${n.toFixed(1)}%`)

export function fmtCt(iso: string | null | undefined, withTime = true): string {
  if (!iso) return "—"
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return "—"
  return d.toLocaleString("en-US", {
    timeZone: CT,
    month: "short",
    day: "numeric",
    year: "numeric",
    ...(withTime ? { hour: "numeric", minute: "2-digit" } : {}),
  })
}

/** "3 d 4 h" since an instant. */
export function waitingFor(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return ""
  const ms = now - new Date(iso).getTime()
  if (!Number.isFinite(ms) || ms < 0) return ""
  const h = Math.floor(ms / 3_600_000)
  return h >= 24 ? `${Math.floor(h / 24)} d ${h % 24} h` : `${h} h`
}

export function fmtRevenue(n: number | null | undefined): string {
  if (n == null) return "—"
  if (n >= 1e9) return `$${(n / 1e9).toFixed(n % 1e9 ? 1 : 0)}B+`
  if (n >= 1e6) return `$${Math.round(n / 1e6)}M+`
  return `$${n.toLocaleString("en-US")}`
}

const BARE_DOMAIN = /^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$/

/** Only a bare vendor domain becomes a link (never a path, scheme or quote). */
export function websiteHref(domain: string | null | undefined): string | null {
  const d = (domain ?? "").trim().toLowerCase()
  return BARE_DOMAIN.test(d) ? `https://${d}` : null
}
