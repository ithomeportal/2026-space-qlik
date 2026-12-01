"use client"

import type { ReactNode } from "react"
import { Loader2 } from "lucide-react"
import { fmtCt, type Status } from "@/lib/sales-bot-performance-api"

export function Panel({ title, hint, right, children }: {
  title?: string
  hint?: ReactNode
  right?: ReactNode
  children: ReactNode
}) {
  return (
    <section className="rounded-xl border border-[#E5E7EB] bg-white p-4 shadow-sm">
      {(title || right) && (
        <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0 flex-1">
            {title && <h2 className="text-sm font-semibold text-[#1B3A5C]">{title}</h2>}
            {hint && <p className="mt-0.5 max-w-4xl text-[11px] text-[#6B7280]">{hint}</p>}
          </div>
          {right}
        </div>
      )}
      {children}
    </section>
  )
}

export function Loading({ height = "h-40" }: { height?: string }) {
  return (
    <div className={`flex ${height} items-center justify-center text-[#6B7280]`}>
      <Loader2 className="h-5 w-5 animate-spin" />
    </div>
  )
}

export function ErrorBox({ error }: { error: unknown }) {
  const msg = error instanceof Error ? error.message : "Could not load this section"
  return <div className="rounded-lg border border-[#FECACA] bg-[#FEF2F2] p-3 text-xs text-[#991B1B]">{msg}</div>
}

/** Header table cell in the PDF's blue. */
export const TH = "bg-[#0070C0] px-3 py-2 text-left text-[11px] font-semibold uppercase tracking-wide text-white"
export const TD = "border-b border-[#F3F4F6] px-3 py-1.5"

/** "BOT Active" — the agent's kill switch, plus when it last did something. */
export function BotBadge({ status }: { status: Status | null | undefined }) {
  if (!status) return null
  const seq = status.runs.find((r) => r.stage === "sequencer")
  const title = [
    `Outreach switch ${status.bot_active ? "ON" : "OFF"} since ${fmtCt(status.flag_updated_at)}`,
    `Last email sent ${fmtCt(status.last_sent_at)}`,
    seq ? `Sequencer ${seq.status} (started ${fmtCt(seq.started_at)})` : "",
  ]
    .filter(Boolean)
    .join(" · ")
  return (
    <span
      title={title}
      className={`flex items-center gap-1.5 rounded-md border px-3 py-1 text-xs font-semibold ${
        status.bot_active
          ? "border-[#86EFAC] bg-[#DCFCE7] text-[#14532D]"
          : "border-[#FCA5A5] bg-[#FEE2E2] text-[#7F1D1D]"
      }`}
    >
      <span className={`h-2 w-2 rounded-full ${status.bot_active ? "bg-[#16A34A]" : "bg-[#DC2626]"}`} />
      {status.bot_active ? "BOT Active" : "BOT Stopped"}
    </span>
  )
}

/** Data-as-of line: a dashboard that shows 0 for "no activity" and "dead pipeline" alike hides outages. */
export function AsOf({ status, loaded }: { status: Status | null | undefined; loaded: boolean }) {
  if (!status) {
    return loaded ? (
      <p className="text-[11px] font-semibold text-[#B45309]">Bot status unavailable — the numbers below are still current.</p>
    ) : null
  }
  return (
    <p className="text-[11px] text-[#6B7280]">
      Source: AI sales agent (sales_agent DB) · last email sent {fmtCt(status.last_sent_at)} CT · Pipedrive stages as of{" "}
      <span className={status.snapshot_stale ? "font-semibold text-[#B45309]" : ""}>
        {fmtCt(status.snapshot_at)} CT{status.snapshot_stale ? " — STALE (older than 2 days)" : ""}
      </span>{" "}
      · read-only
    </p>
  )
}
