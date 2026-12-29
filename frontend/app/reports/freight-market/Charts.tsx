"use client"

import { fmtDay, fmtMonth, fmtPct1, fmtRate, mergeSeries, seasonalFall, type FreightMarket } from "@/lib/freight-market-api"
import { LineCard } from "./LineCard"

export function Charts({ data }: { data: FreightMarket }) {
  const c = data.charts
  const fall = seasonalFall(data.season.spot)
  const index = (v: number) => v.toFixed(1)
  return (
    <section>
    <p className="mb-2 text-xs leading-5 text-[#6B7280]">Point at a line to read its values. The vertical scale fits each chart and does not start at zero. A break in a line means we have no data for those dates.</p>
    <div className="grid gap-4 xl:grid-cols-2">
      <LineCard title="What we pay and what we charge, by week"
        hint="UNILINK US van loads of 250+ miles, dollars a mile with fuel. Source: McLeod. Weeks start on the date shown. The newest week still changes while orders get a carrier."
        rows={c.own.map((w) => ({ date: w.week, cost: w.cost, sell: w.sell }))} format={fmtRate} formatDate={fmtDay}
        series={[{ key: "cost", name: "What we pay carriers" }, { key: "sell", name: "What customers pay us" }]} />
      <LineCard title="Spot rate against contract rate"
        hint="National van, dollars a mile without fuel. Source: SONAR. Contract is published about two weeks late. When spot is above contract, carriers have a reason to refuse contract loads."
        rows={mergeSeries({ spot: c.spot, contract: c.contract })} format={fmtRate} formatDate={fmtDay}
        series={[{ key: "spot", name: "Spot: loads just booked" }, { key: "contract", name: "Contract: what shippers pay" }]} />
      <LineCard title="Tenders that carriers reject"
        hint="Share of contract loads refused, US, 7-day average. Source: SONAR. News articles usually quote the all-equipment rate; ours are van loads, so the e-mail leads with van."
        rows={mergeSeries({ van: c.reject_van, all: c.reject_all })} format={fmtPct1} formatDate={fmtDay}
        series={[{ key: "van", name: "Van only" }, { key: "all", name: "All equipment" }]} />
      <LineCard title="This year against last year: national van spot rate"
        hint={`Dollars a mile without fuel, by week, on the same calendar. Source: SONAR.${fall ? ` Last year the rate fell ${fmtPct1(-fall.change)} from ${fmtDay(fall.from)} to ${fmtDay(fall.lowDate)}.` : ""} The dashed line shows what happened last year, not a forecast.`}
        rows={c.season_spot.map((p) => ({ ...p }))} format={fmtRate} formatDate={fmtDay}
        series={[{ key: "now", name: "This year" }, { key: "last_year", name: "Same weeks last year", dashed: true }]} />
      <LineCard title="Diesel" hint="US average price at the pump, dollars a gallon, weekly. Source: US Energy Information Administration (EIA)."
        rows={mergeSeries({ diesel: c.diesel })} format={(v) => `$${v.toFixed(3)}`} formatDate={fmtDay} series={[{ key: "diesel", name: "Diesel" }]} />
      <LineCard title="Truckload price index" hint="What long-distance truckload carriers charge, monthly index. Source: US Bureau of Labor Statistics (BLS). The latest four months can still be revised."
        rows={mergeSeries({ ppi: c.ppi })} format={index} formatDate={fmtMonth} series={[{ key: "ppi", name: "Price index" }]} />
      <LineCard title="Refrigerated trucks from the Mexican border"
        hint="Produce loads to the same eight US cities, average dollars a mile, weekly. Source: US Department of Agriculture (USDA). This is refrigerated freight, not dry van. A week is missing when a city was not reported."
        rows={mergeSeries({ texas: c.border_texas, arizona: c.border_arizona })} format={fmtRate} formatDate={fmtDay}
        series={[{ key: "texas", name: "From South Texas" }, { key: "arizona", name: "From Nogales, Arizona" }]} />
    </div>
    </section>
  )
}
