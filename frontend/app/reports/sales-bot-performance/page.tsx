"use client"

import { Suspense, useCallback, useMemo } from "react"
import Link from "next/link"
import { usePathname, useRouter, useSearchParams } from "next/navigation"
import { ArrowLeft, Bot, Loader2 } from "lucide-react"
import { ReportGuard } from "@/components/ReportGuard"
import { FavoriteToggle } from "@/components/FavoriteToggle"
import { DEFAULT_FILTERS, RANGES, useSummary, type Filters, type RangeKey, type Scope } from "@/lib/sales-bot-performance-api"
import { CompaniesPanel } from "./CompaniesPanel"
import { ExecPanel } from "./ExecPanel"
import { FilterBar } from "./FilterBar"
import { KpiCards } from "./KpiCards"
import { ActionNeeded, IndustryTable } from "./OverviewPanel"
import { AsOf, BotBadge, ErrorBox, Loading } from "./ui"

// Request 2026-12-01 ("BOT Dashboard.pdf"): Overview · Performance by Sales Exec · Companies.
const TABS = [
  { k: "overview", label: "Overview" },
  { k: "exec", label: "Performance by Sales Exec" },
  { k: "companies", label: "Companies" },
] as const
type TabKey = (typeof TABS)[number]["k"]

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/
// A bookmarked ?rep= the backend does not know would 422 every section.
const REP_KEYS: readonly string[] = ["eduardo", "iris", "jennifer", "miguel", "patricio"]
const RANGE_KEYS: readonly string[] = [...RANGES.map((r) => r.k), "custom"]
const URL_KEYS: Record<Exclude<keyof Filters, "range">, string> = {
  start: "start", end: "end", search: "q", division: "division", rep: "rep",
  industry: "industry", state: "state", inPipedrive: "pipedrive",
}

function readFilters(p: URLSearchParams): Filters {
  const range = p.get("range") ?? ""
  const date = (k: string) => (DATE_RE.test(p.get(k) ?? "") ? (p.get(k) as string) : "")
  return {
    range: (RANGE_KEYS.includes(range) ? range : DEFAULT_FILTERS.range) as RangeKey,
    start: date("start"),
    end: date("end"),
    search: (p.get("q") ?? "").slice(0, 100),
    division: ["CORP", "DFW"].includes(p.get("division") ?? "") ? (p.get("division") as string) : "",
    rep: REP_KEYS.includes(p.get("rep") ?? "") ? (p.get("rep") as string) : "",
    industry: p.get("industry") ?? "",
    state: p.get("state") ?? "",
    inPipedrive: ["yes", "no"].includes(p.get("pipedrive") ?? "") ? (p.get("pipedrive") as string) : "",
  }
}

function SalesBotContent() {
  const params = useSearchParams()
  const router = useRouter()
  const pathname = usePathname()
  const filters = useMemo(() => readFilters(new URLSearchParams(params.toString())), [params])
  const tabParam = params.get("tab")
  const tab: TabKey = TABS.some((t) => t.k === tabParam) ? (tabParam as TabKey) : "overview"
  const scope: Scope = params.get("scope") === "sourced" ? "sourced" : "contacted"
  const { data, error, isLoading, isFetching } = useSummary(filters)
  const summary = data?.data

  const replaceUrl = useCallback(
    (next: URLSearchParams) => {
      const qs = next.toString()
      router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false })
    },
    [pathname, router],
  )

  const setFilters = useCallback(
    (f: Filters) => {
      const next = new URLSearchParams()
      if (tab !== "overview") next.set("tab", tab)
      if (tab === "companies" && scope === "sourced") next.set("scope", scope)
      if (f.range !== DEFAULT_FILTERS.range) next.set("range", f.range)
      for (const [key, urlKey] of Object.entries(URL_KEYS) as [Exclude<keyof Filters, "range">, string][]) {
        const v = f[key].trim()
        if (!v || ((key === "start" || key === "end") && f.range !== "custom")) continue
        next.set(urlKey, v)
      }
      replaceUrl(next)
    },
    [replaceUrl, tab, scope],
  )

  const setTab = (k: TabKey, nextScope?: Scope) => {
    const next = new URLSearchParams(params.toString())
    if (k === "overview") next.delete("tab")
    else next.set("tab", k)
    const sc = nextScope ?? (k === "companies" ? scope : "contacted")
    if (k === "companies" && sc === "sourced") next.set("scope", sc)
    else next.delete("scope")
    replaceUrl(next)
  }

  return (
    <div className="min-h-screen bg-[#F9FAFB]">
      <div className="flex flex-wrap items-center gap-3 border-b border-[#E5E7EB] bg-white px-4 py-2">
        <Link href="/" className="flex items-center gap-1 text-sm text-[#6B7280] hover:text-[#111827]">
          <ArrowLeft className="h-4 w-4" />
          Back
        </Link>
        <div className="h-4 w-px bg-[#E5E7EB]" />
        <Bot className="h-4 w-4 text-[#1B3A5C]" />
        <div className="min-w-0">
          <h1 className="text-sm font-semibold text-[#1B3A5C]">Sales-Bot Performance<FavoriteToggle /></h1>
          <p className="text-[11px] text-[#6B7280]">Outreach activity, target companies, and success rate</p>
        </div>
        <div className="ml-auto">
          <BotBadge status={summary?.status} />
        </div>
      </div>
      <FilterBar value={filters} options={summary?.status?.options} onChange={setFilters} />
      <div className="mx-auto w-full max-w-[1600px] space-y-4 px-6 py-4">
        <AsOf status={summary?.status} loaded={Boolean(summary)} />
        {error ? <ErrorBox error={error} /> : <KpiCards
            cards={summary?.cards}
            loading={isFetching}
            range={filters.range}
            onOpenSourced={() => setTab("companies", "sourced")}
          />}
        <div className="flex flex-wrap gap-3">
          {TABS.map((t) => (
            <button
              key={t.k}
              type="button"
              onClick={() => setTab(t.k)}
              aria-pressed={tab === t.k}
              className={`min-w-[180px] rounded-xl border px-6 py-3 text-sm shadow-sm transition-colors ${
                tab === t.k
                  ? "border-[#0070C0] bg-[#0070C0] font-semibold text-white"
                  : "border-[#E5E7EB] bg-white text-[#111827] hover:border-[#0070C0]"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
        {tab === "overview" && (
          <>
            {isLoading ? <Loading /> : summary && (
              <div className={isFetching ? "opacity-60" : ""}>
                <IndustryTable data={summary.industry} />
              </div>
            )}
            <ActionNeeded filters={filters} />
          </>
        )}
        {tab === "exec" && (isLoading ? <Loading /> : summary && (
          <div className={isFetching ? "opacity-60" : ""}>
            <ExecPanel data={summary.by_exec} />
          </div>
        ))}
        {tab === "companies" && (
          <CompaniesPanel filters={filters} scope={scope} setScope={(sc) => setTab("companies", sc)} />
        )}
      </div>
    </div>
  )
}

export default function SalesBotPerformancePage() {
  return (
    <ReportGuard reportKey="sales-bot-performance">
      <Suspense
        fallback={
          <div className="flex h-[60vh] items-center justify-center text-[#6B7280]">
            <Loader2 className="h-5 w-5 animate-spin" />
          </div>
        }
      >
        <SalesBotContent />
      </Suspense>
    </ReportGuard>
  )
}
