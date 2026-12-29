"use client"

import Link from "next/link"
import { ArrowLeft, Loader2, TrendingUp } from "lucide-react"
import { ReportGuard } from "@/components/ReportGuard"
import { FavoriteToggle } from "@/components/FavoriteToggle"
import { fmtDay, useFreightMarket, type FreightMarket } from "@/lib/freight-market-api"
import { Charts } from "./Charts"
import { ScenarioSliders } from "./ScenarioSliders"
import { AgreementTable, DashboardTable, Outlook } from "./Tables"
import { Panel } from "./ui"

function Summary({ data }: { data: FreightMarket }) {
  return (
    <Panel title={`This week: ${fmtDay(data.report_date)}, ${data.report_date.slice(0, 4)}`}>
      <ol className="mt-2 max-w-5xl list-decimal space-y-2 pl-5 text-sm leading-6 text-[#374151]">
        {data.developments.map((d) => <li key={d.title}><strong className="text-[#111827]">{d.title}.</strong> {d.text}</li>)}
      </ol>
      <p className="mt-3 max-w-5xl rounded-md bg-[#F3F6FA] px-3 py-2 text-sm leading-6 text-[#111827]"><strong>Recommendation:</strong> {data.recommendation}</p>
      <p className="mt-3 max-w-5xl text-sm leading-6 text-[#374151]">{data.bottom_line}</p>
    </Panel>
  )
}

function FreightMarketContent() {
  const { data, error, isLoading } = useFreightMarket()
  return (
    <div className="min-h-screen bg-[#F9FAFB]">
      <div className="flex flex-wrap items-center gap-3 border-b border-[#E5E7EB] bg-white px-4 py-2">
        <Link href="/" className="flex items-center gap-1 text-sm text-[#6B7280] hover:text-[#111827]"><ArrowLeft className="h-4 w-4" />Back</Link>
        <div className="h-4 w-px bg-[#E5E7EB]" />
        <TrendingUp className="h-4 w-4 text-[#1B3A5C]" />
        <div className="min-w-0">
          <h1 className="text-sm font-semibold text-[#1B3A5C]">Freight Market Intelligence<FavoriteToggle /></h1>
          <p className="text-[11px] text-[#6B7280]">The same numbers as the Monday e-mail, with charts and sliders</p>
        </div>
      </div>
      <div className="mx-auto w-full max-w-[1600px] space-y-4 px-4 py-4 sm:px-6">
        {isLoading && <div className="flex h-40 items-center justify-center text-[#6B7280]"><Loader2 className="h-5 w-5 animate-spin" /></div>}
        {error && !data && <div className="rounded-lg border border-[#FECACA] bg-[#FEF2F2] p-3 text-sm text-[#991B1B]">{error instanceof Error ? error.message : "Could not load the report"}</div>}
        {data && (
          <>
            {data.stale && (
              <div className="rounded-lg border border-[#FDE68A] bg-[#FFFBEB] p-3 text-sm text-[#92400E]">
                This is the report of {fmtDay(data.report_date)}. A newer one has not arrived, so check the Monday e-mail before you use these numbers.
              </div>
            )}
            <Summary data={data} />
            <ScenarioSliders data={data} />
            <Charts data={data} />
            <AgreementTable data={data} />
            <DashboardTable data={data} />
            <Outlook data={data} />
          </>
        )}
      </div>
    </div>
  )
}

export default function FreightMarketPage() {
  return (
    <ReportGuard reportKey="freight-market">
      <FreightMarketContent />
    </ReportGuard>
  )
}
