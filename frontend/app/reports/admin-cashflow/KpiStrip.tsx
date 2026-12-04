"use client"

import { useState } from "react"
import { LineChart, Line, ResponsiveContainer, Tooltip } from "recharts"
import { CalendarClock, CheckCircle2, ClipboardList, FileText, PackageCheck, Plus, Receipt } from "lucide-react"
import type {
  AdminCashflowFilters,
  AdminCashflowKpis,
  AdminCashflowSparklines,
  KpiTrendCmp,
  TimingMetricKey,
} from "@/lib/admin-cashflow-api"
import { fmtCount, fmtPct, fmtUsd, fmtUsdCompact } from "./format"
import { TimingTrendModal } from "./TimingTrendModal"

interface Props {
  kpis: AdminCashflowKpis | undefined
  loading: boolean
  sparklines: AdminCashflowSparklines | undefined
  filters: AdminCashflowFilters
}

function fmtDays(v: number | undefined) {
  if (v === undefined || v === null || Number.isNaN(v)) return "—"
  return `${v.toFixed(1)}d`
}

// Bruno Aging R (PDF 2026-07-13): trend indicator under a KPI value.
// Shows Δ = current − prior (percentage-points for % cards, days for the
// avg-days card) with an arrow that follows the sign and a colour that
// follows whether the metric improved. Hidden when either window lacks data.
function TrendPill({
  cmp,
  higherIsBetter,
}: {
  cmp?: KpiTrendCmp
  higherIsBetter: boolean
}) {
  if (
    !cmp ||
    cmp.curr === null ||
    cmp.prev === null ||
    Number.isNaN(cmp.curr) ||
    Number.isNaN(cmp.prev)
  ) {
    return null
  }
  const delta = cmp.curr - cmp.prev
  const flat = Math.abs(delta) < 0.05
  const improved = higherIsBetter ? delta > 0 : delta < 0
  const color = flat ? "#6B7280" : improved ? "#059669" : "#DC2626"
  const arrow = flat ? "→" : delta > 0 ? "↑" : "↓"
  const sign = delta > 0 ? "+" : delta < 0 ? "−" : ""
  const mag = Math.abs(delta).toFixed(1)
  const val = cmp.unit === "d" ? `${sign}${mag}d` : `${sign}${mag}%`
  return (
    <div className="mt-0.5 text-[10px] font-medium tabular-nums" style={{ color }}>
      {arrow} {val} vs {cmp.basis}
    </div>
  )
}

// Bruno R4 PDF 2026-05-26 — supporting breakdown shown under each timing KPI.
interface DetailRow {
  label: string
  count: number
  rev: number
}

// % cards: [≤Nd, Total] — le/total reconciles to the headline %.
function detailLeTotal(
  kpis: AdminCashflowKpis | undefined,
  leLabel: string,
  lePrefix: string,
  totPrefix: string,
): DetailRow[] | undefined {
  if (!kpis) return undefined
  const k = kpis as unknown as Record<string, number>
  return [
    { label: leLabel, count: k[`${lePrefix}_count`], rev: k[`${lePrefix}_rev`] },
    { label: "Total", count: k[`${totPrefix}_count`], rev: k[`${totPrefix}_rev`] },
  ]
}

// Avg-Days cards: [≤Nd, >Nd] — >N is derived as total − ≤N (same scope).
function detailLeGt(
  kpis: AdminCashflowKpis | undefined,
  leLabel: string,
  gtLabel: string,
  lePrefix: string,
  totPrefix: string,
): DetailRow[] | undefined {
  if (!kpis) return undefined
  const k = kpis as unknown as Record<string, number>
  const leC = k[`${lePrefix}_count`]
  const leR = k[`${lePrefix}_rev`]
  const totC = k[`${totPrefix}_count`]
  const totR = k[`${totPrefix}_rev`]
  return [
    { label: leLabel, count: leC, rev: leR },
    { label: gtLabel, count: Math.max(0, totC - leC), rev: Math.max(0, totR - leR) },
  ]
}

function KpiDetail({ rows }: { rows?: DetailRow[] }) {
  if (!rows) return null
  return (
    <div className="mt-2 space-y-0.5 border-t border-[#F3F4F6] pt-1.5 text-[10px] text-[#6B7280]">
      {rows.map((r) => (
        <div
          key={r.label}
          className="flex items-center justify-between gap-1 tabular-nums"
        >
          <span className="text-[#9CA3AF]">{r.label}</span>
          <span>
            {fmtCount(r.count)} · {fmtUsdCompact(r.rev)}
          </span>
        </div>
      ))}
    </div>
  )
}

export function KpiStrip({ kpis, loading, sparklines, filters }: Props) {
  // Bruno Aging "+" pop-up (PDF 2026-06-22): clicking the "+" on a discipline
  // KPI opens the monthly timing combo chart for that metric.
  const [openMetric, setOpenMetric] = useState<TimingMetricKey | null>(null)
  return (
    <div className="grid grid-cols-1 gap-3 md:grid-cols-3 lg:grid-cols-7">
      <PctKpiCard
        icon={<CheckCircle2 className="h-4 w-4 text-[#1B3A5C]" />}
        label="Delivery vs Bill ≤2d"
        value={loading ? "…" : fmtPct(kpis?.pct_del_bill_le2)}
        threshold={95}
        targetLabel="target ≤2 days"
        actual={kpis?.pct_del_bill_le2}
        spark={sparklines?.del_bill_le2 ?? []}
        weeks={sparklines?.weeks ?? []}
        detail={detailLeTotal(kpis, "≤2d", "del_le2", "del_total")}
        trend={kpis?.trend?.del}
        onExpand={() => setOpenMetric("del")}
      />
      <AvgDaysKpiCard
        icon={<CalendarClock className="h-4 w-4 text-[#1B3A5C]" />}
        label="Avg Days Del → Bill"
        value={loading ? "…" : fmtDays(kpis?.avg_days_del_bill)}
        actual={kpis?.avg_days_del_bill}
        warnAbove={2}
        detail={detailLeGt(kpis, "≤2d", ">2d", "del_le2", "del_total")}
        projected={loading ? undefined : projectedFrom(kpis, "del")}
      />
      <PctKpiCard
        icon={<FileText className="h-4 w-4 text-[#1B3A5C]" />}
        label="BOL vs Bill ≤1d"
        value={loading ? "…" : fmtPct(kpis?.pct_bol_bill_le1)}
        threshold={90}
        actual={kpis?.pct_bol_bill_le1}
        spark={sparklines?.bol_bill_le1 ?? []}
        weeks={sparklines?.weeks ?? []}
        detail={detailLeTotal(kpis, "≤1d", "bol_le1", "bol_total")}
        trend={kpis?.trend?.bol}
        onExpand={() => setOpenMetric("bol")}
      />
      <AvgDaysKpiCard
        icon={<CalendarClock className="h-4 w-4 text-[#1B3A5C]" />}
        label="Avg Days BOL → Bill"
        value={loading ? "…" : fmtDays(kpis?.avg_days_bol_bill)}
        actual={kpis?.avg_days_bol_bill}
        warnAbove={1}
        detail={detailLeGt(kpis, "≤1d", ">1d", "bol_le1", "bol_total")}
        trend={kpis?.trend?.avg_days_bol}
        projected={loading ? undefined : projectedFrom(kpis, "bol")}
      />
      <PctKpiCard
        icon={<Receipt className="h-4 w-4 text-[#1B3A5C]" />}
        label="Carrier Inv vs Bill ≤1d"
        value={loading ? "…" : fmtPct(kpis?.pct_carrinv_bill_le1)}
        threshold={80}
        actual={kpis?.pct_carrinv_bill_le1}
        spark={sparklines?.carrinv_bill_le1 ?? []}
        weeks={sparklines?.weeks ?? []}
        detail={detailLeTotal(kpis, "≤1d", "carrinv_le1", "carrinv_total")}
        onExpand={() => setOpenMetric("carrinv")}
      />
      <UsdKpiCard
        icon={<PackageCheck className="h-4 w-4 text-[#B45309]" />}
        label="Delivered, not billed"
        value={loading ? "…" : fmtUsd(kpis?.delivered_not_billed_usd)}
        warn={
          kpis !== undefined &&
          kpis.delivered_not_billed_usd > 1_000_000
        }
      />
      <UsdKpiCard
        icon={<ClipboardList className="h-4 w-4 text-[#B45309]" />}
        label="Ready, not billed"
        value={loading ? "…" : fmtUsd(kpis?.ready_not_billed_usd)}
        warn={
          kpis !== undefined &&
          kpis.ready_not_billed_usd > 1_000_000
        }
      />

      {openMetric && (
        <TimingTrendModal
          metric={openMetric}
          filters={filters}
          onClose={() => setOpenMetric(null)}
        />
      )}
    </div>
  )
}

// Admin Aging Update PDF (2026-12-04) R2/R3 — "Projected" Avg Days: the
// headline's loads PLUS the unbilled ones counted at (today − start). It is a
// FLOOR — it can only rise as those pending loads get billed.
interface ProjectedInfo {
  value: number | null
  pending: number
  over3: number
}

function projectedFrom(
  kpis: AdminCashflowKpis | undefined,
  key: "del" | "bol",
): ProjectedInfo | undefined {
  if (!kpis) return undefined
  const value = kpis[`avg_days_${key}_bill_projected`]
  if (value === undefined) return undefined // older backend
  return {
    value,
    pending: kpis[`${key}_pending_count`] ?? 0,
    over3: kpis[`${key}_pending_over3`] ?? 0,
  }
}

function daysTone(v: number, warnAbove: number): string {
  if (v <= warnAbove) return "text-[#065F46]"
  if (v <= warnAbove * 1.5) return "text-[#92400E]"
  return "text-[#991B1B]"
}

const PROJECTED_TITLE =
  "Projected = billed loads + loads not billed yet, each unbilled load counted " +
  "with the days it has waited so far (today, CST). A floor: it rises as those loads get billed."

function ProjectedLine({ p, warnAbove }: { p: ProjectedInfo; warnAbove: number }) {
  return (
    <div className="mt-1 text-[11px] text-[#374151]" title={PROJECTED_TITLE}>
      <span className="text-[#6B7280]">Projected </span>
      <span
        className={`font-semibold tabular-nums ${
          p.value === null ? "text-[#6B7280]" : daysTone(p.value, warnAbove)
        }`}
      >
        {p.value === null ? "—" : fmtDays(p.value)}
      </span>
      <div className="text-[10px] text-[#6B7280] tabular-nums">
        incl. {fmtCount(p.pending)} unbilled
        {p.over3 > 0 && (
          <span className="text-[#991B1B]"> · {fmtCount(p.over3)} &gt;3d</span>
        )}
      </div>
    </div>
  )
}

interface AvgDaysKpiProps {
  icon: React.ReactNode
  label: string
  value: string
  actual: number | undefined
  warnAbove: number
  detail?: DetailRow[]
  trend?: KpiTrendCmp
  projected?: ProjectedInfo
}

function AvgDaysKpiCard({ icon, label, value, actual, warnAbove, detail, trend, projected }: AvgDaysKpiProps) {
  // green if at/below target days; amber within 50% over; red beyond.
  let tone = "border-[#E5E7EB] bg-white"
  let valueColor = "text-[#1B3A5C]"
  if (actual !== undefined && !Number.isNaN(actual)) {
    if (actual <= warnAbove) {
      tone = "border-[#A7F3D0] bg-[#ECFDF5]"
      valueColor = "text-[#065F46]"
    } else if (actual <= warnAbove * 1.5) {
      tone = "border-[#FCD34D] bg-[#FFFBEB]"
      valueColor = "text-[#92400E]"
    } else {
      tone = "border-[#FCA5A5] bg-[#FEF2F2]"
      valueColor = "text-[#991B1B]"
    }
  }
  return (
    <div className={`rounded-xl border p-3 shadow-sm ${tone}`}>
      <div className="flex items-center gap-2 text-[11px] uppercase tracking-wider text-[#6B7280]">
        {icon}
        {label}
      </div>
      <div className={`mt-1 text-2xl font-semibold tabular-nums ${valueColor}`}>
        {value}
      </div>
      <TrendPill cmp={trend} higherIsBetter={false} />
      {projected && <ProjectedLine p={projected} warnAbove={warnAbove} />}
      <div className="mt-1 text-[10px] text-[#6B7280]">target ≤{warnAbove}d</div>
      <KpiDetail rows={detail} />
    </div>
  )
}

interface PctKpiProps {
  icon: React.ReactNode
  label: string
  value: string
  threshold: number
  targetLabel?: string
  actual: number | undefined
  spark: (number | null)[]
  weeks: string[]
  detail?: DetailRow[]
  trend?: KpiTrendCmp
  onExpand?: () => void
}

function PctKpiCard({ icon, label, value, threshold, targetLabel, actual, spark, weeks, detail, trend, onExpand }: PctKpiProps) {
  // Card highlight: green if at/above threshold, amber if within 5pts, red below.
  let tone = "border-[#E5E7EB] bg-white"
  let valueColor = "text-[#1B3A5C]"
  if (actual !== undefined) {
    if (actual >= threshold) {
      tone = "border-[#A7F3D0] bg-[#ECFDF5]"
      valueColor = "text-[#065F46]"
    } else if (actual >= threshold - 5) {
      tone = "border-[#FCD34D] bg-[#FFFBEB]"
      valueColor = "text-[#92400E]"
    } else {
      tone = "border-[#FCA5A5] bg-[#FEF2F2]"
      valueColor = "text-[#991B1B]"
    }
  }

  // Recharts wants {x, y} objects; nulls are dropped via connectNulls=false.
  const data = spark.map((y, i) => ({ wk: weeks[i] ?? "", v: y }))
  const hasData = data.some((d) => d.v !== null && d.v !== undefined)

  return (
    <div className={`relative rounded-xl border p-3 shadow-sm ${tone}`}>
      {/* Bruno Aging "+" pop-up (PDF 2026-06-22): opens the monthly trend. */}
      {onExpand && (
        <button
          onClick={onExpand}
          aria-label={`Open monthly trend for ${label}`}
          title="Monthly trend"
          className="absolute right-1.5 top-1.5 rounded-md border border-[#E5E7EB] bg-white/80 p-0.5 text-[#6B7280] shadow-sm hover:bg-white hover:text-[#1B3A5C]"
        >
          <Plus className="h-3.5 w-3.5" />
        </button>
      )}
      <div className="flex items-center gap-2 pr-6 text-[11px] uppercase tracking-wider text-[#6B7280]">
        {icon}
        {label}
      </div>
      <div className={`mt-1 text-2xl font-semibold tabular-nums ${valueColor}`}>
        {value}
      </div>
      <TrendPill cmp={trend} higherIsBetter={true} />
      <div className="mt-1 text-[10px] text-[#6B7280]">
        {targetLabel ?? `target ≥${threshold}%`}
      </div>
      <KpiDetail rows={detail} />
      <div className="mt-1 h-10">
        {hasData ? (
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={data} margin={{ top: 4, right: 4, bottom: 0, left: 0 }}>
              <Line
                type="monotone"
                dataKey="v"
                stroke="#1B3A5C"
                strokeWidth={1.6}
                dot={false}
                isAnimationActive={false}
                connectNulls={false}
              />
              <Tooltip
                cursor={{ stroke: "#9CA3AF", strokeDasharray: "2 2" }}
                contentStyle={{
                  fontSize: 11,
                  borderRadius: 6,
                  border: "1px solid #E5E7EB",
                  padding: "4px 8px",
                }}
                labelFormatter={(v) => `Week of ${v}`}
                formatter={(v) =>
                  v === null || v === undefined ? ["—", "%"] : [`${v}%`, ""]
                }
              />
            </LineChart>
          </ResponsiveContainer>
        ) : (
          <div className="flex h-full items-center text-[10px] text-[#9CA3AF]">
            12-week trend (no data yet)
          </div>
        )}
      </div>
    </div>
  )
}

interface UsdKpiProps {
  icon: React.ReactNode
  label: string
  value: string
  warn?: boolean
}

function UsdKpiCard({ icon, label, value, warn = false }: UsdKpiProps) {
  return (
    <div
      className={`rounded-xl border p-3 shadow-sm ${
        warn
          ? "border-[#FCD34D] bg-[#FFFBEB]"
          : "border-[#E5E7EB] bg-white"
      }`}
    >
      <div className="flex items-center gap-2 text-[11px] uppercase tracking-wider text-[#6B7280]">
        {icon}
        {label}
      </div>
      <div
        className={`mt-1 text-2xl font-semibold tabular-nums ${
          warn ? "text-[#92400E]" : "text-[#1B3A5C]"
        }`}
      >
        {value}
      </div>
      <div className="mt-1 text-[10px] text-[#6B7280]">$ revenue at risk</div>
    </div>
  )
}
