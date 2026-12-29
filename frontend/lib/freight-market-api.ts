"use client"

import { useQuery } from "@tanstack/react-query"
import type { Segment } from "./freight-scenario"

// Freight Market Intelligence (2026-12-28). The payload is the weekly snapshot n8n stores with the Monday
// e-mail (/BOT/n8n-mcp freight-brief-snapshot-lib.js); this file fetches and formats, it computes no figure.

export interface Point { date: string; value: number }
export interface DashboardRow {
  key: string
  name: string
  what: string
  value: string
  source: string
  date: string | null
  monthly: boolean
  unit: "pct" | "pts"
  week: number | null
  month: number | null
  year: number | null
}
export interface AgreementRow {
  name: string
  what: string
  source: string
  date: string | null
  value: number | null
  monthly?: boolean
  month: number | null
  year: number | null
}
export interface SeasonPoint { date: string; now: number | null; last_year: number | null }
export interface SeasonFall { from: string; lowDate: string; change: number }
export interface OwnWeek { week: string; loads: number; cost: number; sell: number; margin: number }

export interface FreightMarket {
  week_start: string
  report_date: string
  stored_at: string
  stale: boolean
  chips: { text: string; tone: string }[]
  developments: { title: string; text: string }[]
  recommendation: string
  bottom_line: string
  dashboard: { main: DashboardRow[]; more: DashboardRow[] }
  holiday: string | null
  agreement: { sentence: string; rows: AgreementRow[] }
  season: { spot: SeasonFall | null; rejections: SeasonFall | null }
  outlook: { q: string; a: string; c: string; why: string }[]
  charts: Record<"reject_van" | "reject_all" | "spot" | "contract" | "diesel" | "ppi" | "border_texas" | "border_arizona", Point[]> & {
    season_spot: SeasonPoint[]
    season_reject: SeasonPoint[]
    own: OwnWeek[]
  }
  scenario: { from: string; to: string; target_margin: number; segments: Segment[] }
}

/** The e-mail speaks of the season only from a 3% fall; the lowest later point can also be ABOVE the start. */
export const seasonalFall = (s: SeasonFall | null): SeasonFall | null => (s && s.change <= -3 ? s : null)

export type ChartRow = { date: string } & Record<string, number | string | null>

/** One row per date; a series without a value that day stays null, so its line never invents a point. */
export function mergeSeries(series: Record<string, Point[]>): ChartRow[] {
  const maps = Object.entries(series).map(([k, points]) => [k, new Map(points.map((p) => [p.date, p.value]))] as const)
  const dates = [...new Set(maps.flatMap(([, m]) => [...m.keys()]))].sort()
  return dates.map((date) => ({ date, ...Object.fromEntries(maps.map(([k, m]) => [k, m.get(date) ?? null])) }))
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
/** From the text itself: new Date("YYYY-MM-DD") is the day before in Central time. */
export const fmtDay = (iso: string) => `${MONTHS[Number(iso.slice(5, 7)) - 1]} ${Number(iso.slice(8, 10))}`
export const fmtMonth = (iso: string) => `${MONTHS[Number(iso.slice(5, 7)) - 1]} ${iso.slice(0, 4)}`
const signed = (v: number, digits: number) => `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(digits)}`
export const fmtMove = (v: number | null | undefined, unit: "pct" | "pts" = "pct") =>
  v === null || v === undefined ? "–" : unit === "pts" ? `${signed(v, 1)} pts` : `${signed(v, 1)}%`
export const fmtRate = (v: number) => `$${v.toFixed(2)}`
export const fmtPct1 = (v: number) => `${v.toFixed(1).replace("-", "−")}%`
export const fmtMoney = (v: number) => `${v < 0 ? "−" : ""}$${Math.abs(Math.round(v)).toLocaleString("en-US")}`

async function fetchSummary(): Promise<FreightMarket> {
  const res = await fetch("/api/proxy/custom/freight-market/summary", { headers: { "Content-Type": "application/json" } })
  const body = await res.json().catch(() => null)
  if (!res.ok || !body?.data) throw new Error(`API error: ${res.status}${body?.detail ? ` — ${body.detail}` : ""}`)
  return body.data
}

export function useFreightMarket() {
  return useQuery({
    queryKey: ["freight-market"],
    queryFn: fetchSummary,
    staleTime: 5 * 60_000,
    // Never retry an auth refusal (§43).
    retry: (n, error) => !/\b(401|403|404|422)\b/.test(error instanceof Error ? error.message : "") && n < 2,
  })
}
