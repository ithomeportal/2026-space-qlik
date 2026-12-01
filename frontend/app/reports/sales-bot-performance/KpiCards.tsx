"use client"

import { fmtInt, fmtPct, type Cards } from "@/lib/sales-bot-performance-api"

interface CardDef {
  title: string
  value: (c: Cards) => string
  sub?: (c: Cards) => string
  hint: string
  accent: string
}

// Subtitles state the PDF-note definitions (page 2), not the mock's placeholder text.
const CARDS: CardDef[] = [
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

export function KpiCards({ cards, loading }: { cards: Cards | undefined; loading: boolean }) {
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
      {CARDS.map((d) => (
        <div key={d.title} className="flex flex-col">
          <div className={`h-1.5 rounded-t-md ${d.accent}`} />
          <div className="flex flex-1 flex-col items-center justify-center rounded-b-md border border-t-0 border-[#D1D5DB] bg-white px-2 py-3 text-center">
            <span className="text-xs font-semibold text-[#1B3A5C]">{d.title}</span>
            <span className={`mt-1 text-2xl font-bold text-[#0F2A4A] ${loading ? "opacity-40" : ""}`}>
              {cards ? d.value(cards) : "—"}
            </span>
            {cards && d.sub && <span className="text-[11px] text-[#6B7280]">{d.sub(cards)}</span>}
          </div>
          <p className="mt-1 px-1 text-[10px] leading-tight text-[#6B7280]">{d.hint}</p>
        </div>
      ))}
    </div>
  )
}
