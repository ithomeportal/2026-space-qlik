"use client"

import { useState } from "react"
import { FlaskConical } from "lucide-react"
import { fmtDay, fmtMoney, fmtMove, fmtPct1, fmtRate, seasonalFall, type FreightMarket } from "@/lib/freight-market-api"
import { breakEvenCostChange, companyWith, perMile, project, sellChangeForTarget, shownChange, totals, type Levers, type Totals } from "@/lib/freight-scenario"
import { Panel, TD, TH } from "./ui"

const SLIDERS = [
  { key: "cost", label: "Carrier cost per load", min: -20, max: 30, step: 0.5 },
  { key: "sell", label: "Sell rate per load", min: -15, max: 30, step: 0.5 },
  { key: "volume", label: "Number of loads", min: -50, max: 50, step: 1 },
  { key: "target", label: "Target margin", min: 5, max: 25, step: 0.5 },
] as const

function Slider({ s, value, onChange }: { s: (typeof SLIDERS)[number]; value: number; onChange: (v: number) => void }) {
  const text = s.key === "target" ? fmtPct1(value) : value === 0 ? "No change" : fmtMove(value)
  return (
    <label className="block">
      <span className="flex items-baseline justify-between text-sm">
        <span className="text-[#374151]">{s.label}</span>
        <span className="font-semibold tabular-nums text-[#111827]">{text}</span>
      </span>
      <input type="range" min={s.min} max={s.max} step={s.step} value={value} aria-valuetext={text}
        onChange={(e) => onChange(Number(e.target.value))} className="mt-1 h-6 w-full cursor-pointer accent-[#1B3A5C]" />
    </label>
  )
}

function ResultRow({ name, now, then, fmt, digits, delta }: { name: string; now: number | null; then: number | null; fmt: (v: number) => string; digits: number; delta?: (d: number) => string }) {
  const show = (v: number | null) => (v === null ? "–" : fmt(v))
  const d = now !== null && then !== null ? shownChange(now, then, digits) : null
  return (
    <tr>
      <td className={TD}>{name}</td>
      <td className={`${TD} text-right`}>{show(now)}</td>
      <td className={`${TD} text-right font-semibold`}>{show(then)}</td>
      <td className={`${TD} text-right`}>{d === null || d === 0 ? "–" : (delta ?? ((x) => (x > 0 ? "+" : "") + fmt(x)))(d)}</td>
    </tr>
  )
}

const points = (d: number) => fmtMove(d, "pts")

export function ScenarioSliders({ data }: { data: FreightMarket }) {
  const { segments, target_margin, from, to } = data.scenario
  const zero: Levers = { cost: 0, sell: 0, volume: 0, target: target_margin }
  const [levers, setLevers] = useState<Levers>(zero)
  const [key, setKey] = useState(segments.some((s) => s.key === "van") ? "van" : segments[0].key)
  const seg = segments.find((s) => s.key === key) ?? segments[0]
  const all = segments.find((s) => s.key === "all") ?? null
  const now: Totals = totals(seg.loads, seg.revenue, seg.cost)
  const then = project(seg, levers)
  const need = sellChangeForTarget(seg, levers)
  const even = breakEvenCostChange(seg, levers)
  const fall = seasonalFall(data.season.spot)
  const presets: { label: string; levers: Levers }[] = [
    { label: "Trucks cost 5% more", levers: { ...zero, cost: 5 } },
    { label: "Trucks cost 10% more", levers: { ...zero, cost: 10 } },
    ...(fall ? [{ label: `Trucks fall ${fmtPct1(-fall.change)}, as last year`, levers: { ...zero, cost: fall.change } }] : []),
  ]
  return (
    <Panel title="Test a change"
      hint={`Start from our real loads of ${fmtDay(from)} to ${fmtDay(to)} and move the sliders.`}>
      <div className="mb-4 flex items-start gap-2 rounded-lg border border-[#FDE68A] bg-[#FFFBEB] px-3 py-2 text-xs leading-5 text-[#92400E]">
        <FlaskConical className="mt-0.5 h-4 w-4 shrink-0" />
        <span><strong>Hypothetical numbers, not a forecast.</strong> Every load in the group changes by the same percentage. The page does not guess how customers would react to a higher price: use the loads slider for that.</span>
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        <div className="space-y-4">
          <label className="block text-sm text-[#374151]">
            Loads to change
            <select value={key} onChange={(e) => setKey(e.target.value)} className="mt-1 block w-full rounded-md border border-[#D1D5DB] bg-white px-2 py-2 text-sm text-[#111827]">
              {segments.map((s) => <option key={s.key} value={s.key}>{s.name} ({s.loads.toLocaleString("en-US")} loads)</option>)}
            </select>
          </label>
          {SLIDERS.map((s) => <Slider key={s.key} s={s} value={levers[s.key]} onChange={(v) => setLevers({ ...levers, [s.key]: v })} />)}
          <div className="flex flex-wrap gap-2">
            {presets.map((p) => (
              <button key={p.label} type="button" onClick={() => setLevers(p.levers)} className="rounded-md border border-[#D1D5DB] bg-white px-3 py-1.5 text-xs text-[#374151] hover:border-[#1B3A5C]">{p.label}</button>
            ))}
            <button type="button" onClick={() => setLevers(zero)} className="rounded-md border border-[#1B3A5C] px-3 py-1.5 text-xs font-semibold text-[#1B3A5C]">Reset</button>
          </div>
        </div>
        <div className="min-w-0 overflow-x-auto" aria-live="polite">
          <table className="w-full text-sm tabular-nums text-[#111827]">
            <thead>
              <tr><th className={`${TH} text-left`}>4 weeks</th><th className={`${TH} text-right`}>Actual</th><th className={`${TH} text-right`}>Your test</th><th className={`${TH} text-right`}>Change</th></tr>
            </thead>
            <tbody>
              <ResultRow name="Margin" now={now.margin} then={then.margin} fmt={fmtPct1} digits={1} delta={points} />
              <ResultRow name="Profit" now={now.profit} then={then.profit} fmt={fmtMoney} digits={0} />
              <ResultRow name="Revenue" now={now.revenue} then={then.revenue} fmt={fmtMoney} digits={0} />
              <ResultRow name="Carrier cost" now={now.cost} then={then.cost} fmt={fmtMoney} digits={0} />
              {seg.miles !== null && (
                <>
                  <ResultRow name="Cost per mile" now={now.cost / seg.miles} then={perMile(then.cost, seg, levers)} fmt={fmtRate} digits={2} />
                  <ResultRow name="Sell rate per mile" now={now.revenue / seg.miles} then={perMile(then.revenue, seg, levers)} fmt={fmtRate} digits={2} />
                </>
              )}
              {all && seg.key !== "all" && (
                <>
                  <ResultRow name="Whole company margin" now={totals(all.loads, all.revenue, all.cost).margin} then={companyWith(all, seg, levers).margin} fmt={fmtPct1} digits={1} delta={points} />
                  <ResultRow name="Whole company profit" now={all.revenue - all.cost} then={companyWith(all, seg, levers).profit} fmt={fmtMoney} digits={0} />
                </>
              )}
            </tbody>
          </table>
          <div className="mt-3 space-y-1 text-sm leading-6 text-[#374151]">
            {need !== null && <p>To earn <strong>{fmtPct1(levers.target)}</strong> at this cost, the sell rate must change by <strong>{fmtMove(need)}</strong> from today.</p>}
            {even !== null && <p>At this sell rate, profit is zero when carrier cost changes by <strong>{fmtMove(even)}</strong> from today.</p>}
          </div>
        </div>
      </div>
    </Panel>
  )
}
