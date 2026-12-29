"use client"

import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import type { ChartRow } from "@/lib/freight-market-api"
import { Panel, TD, TH } from "./ui"

// First two slots of the validated categorical palette, always in this order.
const COLORS = ["#257de0", "#f47230"] as const

export interface Series { key: string; name: string; dashed?: boolean }

interface Props {
  title: string
  hint: string
  rows: ChartRow[]
  series: readonly Series[]
  format: (v: number) => string
  formatDate: (iso: string) => string
}

function DataTable({ rows, series, format, formatDate }: Omit<Props, "title" | "hint">) {
  return (
    <details className="mt-2 text-xs text-[#374151]">
      <summary className="cursor-pointer text-[#6B7280] hover:text-[#111827]">Show the numbers</summary>
      <div className="mt-2 max-h-64 overflow-auto">
        <table className="w-full tabular-nums">
          <thead>
            <tr>
              <th className={`${TH} text-left`}>Date</th>
              {series.map((s) => <th key={s.key} className={`${TH} text-right`}>{s.name}</th>)}
            </tr>
          </thead>
          <tbody>
            {[...rows].reverse().map((r) => (
              <tr key={r.date}>
                <td className={TD}>{formatDate(r.date)}</td>
                {series.map((s) => {
                  const v = r[s.key]
                  return <td key={s.key} className={`${TD} text-right`}>{typeof v === "number" ? format(v) : "–"}</td>
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  )
}

/** One axis, at most two lines. A missing date breaks the line: joining it would draw values nobody published. The axis fits the data, so read the values, not the height. */
export function LineCard({ title, hint, rows, series, format, formatDate }: Props) {
  if (rows.length < 2) return null
  return (
    <Panel title={title} hint={hint}>
      <div className="h-64">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={rows} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
            <CartesianGrid stroke="#EEF0F3" vertical={false} />
            <XAxis dataKey="date" tickFormatter={formatDate} minTickGap={36} tick={{ fontSize: 11, fill: "#6B7280" }} tickLine={false} axisLine={{ stroke: "#E5E7EB" }} />
            <YAxis domain={["auto", "auto"]} tickFormatter={format} width={58} tick={{ fontSize: 11, fill: "#6B7280" }} tickLine={false} axisLine={false} />
            <Tooltip
              formatter={(v, name) => [typeof v === "number" ? format(v) : "–", name]}
              labelFormatter={(d) => formatDate(String(d))}
              contentStyle={{ fontSize: 12, borderRadius: 8, borderColor: "#E5E7EB", color: "#111827" }}
              itemStyle={{ color: "#111827" }}
            />
            {series.length > 1 && <Legend itemSorter={null} iconType="plainline" formatter={(name) => <span className="text-xs text-[#374151]">{name}</span>} />}
            {series.map((s, i) => (
              <Line key={s.key} type="linear" dataKey={s.key} name={s.name} stroke={COLORS[i]} strokeWidth={2} strokeDasharray={s.dashed ? "5 4" : undefined}
                dot={rows.length <= 20 ? { r: 3, strokeWidth: 0, fill: COLORS[i] } : false} activeDot={{ r: 5, stroke: "#FFFFFF", strokeWidth: 2 }} isAnimationActive={false} />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
      <DataTable rows={rows} series={series} format={format} formatDate={formatDate} />
    </Panel>
  )
}
