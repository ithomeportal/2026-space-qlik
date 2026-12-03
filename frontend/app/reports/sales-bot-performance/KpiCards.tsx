"use client"

import { RANGE_PHRASE, fmtInt, fmtPct, type Cards, type RangeKey } from "@/lib/sales-bot-performance-api"

interface CardDef {
  title: string | ((range: RangeKey) => string)
  value: (c: Cards) => string
  sub?: (c: Cards) => string
  hint: string
  accent: string
}

// Subtitles state the PDF-note definitions (page 2), not the mock's placeholder text.
const CARDS: CardDef[] = [
  // Request 2026-12-03: "Company sources this week", BEFORE Companies Contacted — the bot's
  // own funnel reads left to right: sourced → contacted. Same count as the console's card.
  {
    title: (r) => `Companies Sourced ${RANGE_PHRASE[r]}`,
    value: (c) => fmtInt(c.sourced),
    hint: "Companies the bot found and assigned during the selected period, emailed or not — click for the list",
    accent: "bg-[#E0E7FF]",
  },
  {
    title: "Companies Contacted",
    value: (c) => fmtInt(c.contacted),
    hint: "Unique companies emailed by the bot during the selected period",
    accent: "bg-[#E5E7EB]",
  },
  {
    title: "Companies in Pipedrive",
    value: (c) => fmtInt(c.active),
    sub: (c) => (c.contacted ? `${fmtPct((100 * c.active) / c.contacted)} of contacted` : ""),
    hint: "Contacted companies whose deal is still active in Pipedrive (not deactivated or deleted)",
    accent: "bg-[#DBEAFE]",
  },
  {
    title: "Emails Sent",
    value: (c) => fmtInt(c.emails),
    hint: "Total emails sent to those companies during the selected period",
    accent: "bg-[#FFEDD5]",
  },
  {
    title: "Engaged Accounts",
    value: (c) => fmtInt(c.engaged),
    hint: "Active companies at any stage past On Hold (New Lead … Won / Lost)",
    accent: "bg-[#DCFCE7]",
  },
  {
    title: "Company Reply Rate",
    value: (c) => fmtPct(c.reply_rate),
    sub: (c) => `${fmtInt(c.engaged)} / ${fmtInt(c.active)}`,
    hint: "Deals from New Lead to Won / Lost ÷ companies in Pipedrive",
    accent: "bg-[#FCE7F3]",
  },
  {
    title: "Decision-Maker Contact Rate",
    value: (c) => fmtPct(c.dm_rate),
    sub: (c) => `${fmtInt(c.dm)} / ${fmtInt(c.active)}`,
    hint: "Success rate: deals from Reached DM to Won / Lost ÷ companies in Pipedrive",
    accent: "bg-[#FEF9C3]",
  },
]

const BOX = "flex flex-1 flex-col items-center justify-center rounded-b-md border border-t-0 border-[#D1D5DB] bg-white px-2 py-3 text-center"

/** `onOpenSourced` makes the first card a drill-down to exactly the rows it counts. */
export function KpiCards({ cards, loading, range, onOpenSourced }: {
  cards: Cards | undefined
  loading: boolean
  range: RangeKey
  onOpenSourced?: () => void
}) {
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
      {CARDS.map((d, i) => {
        const title = typeof d.title === "function" ? d.title(range) : d.title
        const body = (
          <>
            <span className="text-xs font-semibold text-[#1B3A5C]">{title}</span>
            <span className={`mt-1 text-2xl font-bold text-[#0F2A4A] ${loading ? "opacity-40" : ""}`}>
              {cards ? d.value(cards) : "—"}
            </span>
            {cards && d.sub && <span className="text-[11px] text-[#6B7280]">{d.sub(cards)}</span>}
          </>
        )
        return (
          <div key={i} className="flex flex-col">
            <div className={`h-1.5 rounded-t-md ${d.accent}`} />
            {i === 0 && onOpenSourced ? (
              <button type="button" onClick={onOpenSourced} title="Open these companies"
                className={`${BOX} cursor-pointer hover:border-[#0070C0]`}>
                {body}
              </button>
            ) : (
              <div className={BOX}>{body}</div>
            )}
            <p className="mt-1 px-1 text-[10px] leading-tight text-[#6B7280]">{d.hint}</p>
          </div>
        )
      })}
    </div>
  )
}
