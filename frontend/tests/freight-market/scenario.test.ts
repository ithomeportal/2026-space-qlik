import { describe, it, expect } from "../pca-network/expect"
import { breakEvenCostChange, companyWith, perMile, project, sellChangeForTarget, shownChange, type Segment } from "../../lib/freight-scenario"
import { mergeSeries, seasonalFall } from "../../lib/freight-market-api"

const all: Segment = { key: "all", name: "All", loads: 200, revenue: 200000, cost: 170000, miles: null }
const van: Segment = { key: "van", name: "Van", loads: 100, revenue: 100000, cost: 90000, miles: 50000 }
const none = { cost: 0, sell: 0, volume: 0, target: 12 }
const near = (a: number | null, b: number) => expect(a !== null && Math.abs(a - b) < 1e-6).toBe(true)

describe("freight scenario", () => {
  it("changes nothing at zero: the page opens on the e-mail's own margin", () => {
    near(project(van, none).margin, 10)
    near(companyWith(all, van, none).margin, 15)
  })
  it("cost +10% takes the profit it should", () => near(project(van, { ...none, cost: 10 }).profit, 1000))
  it("volume moves profit, never margin", () => {
    const p = project(van, { ...none, volume: 50 })
    near(p.profit, 15000)
    near(p.margin, 10)
    near(perMile(p.revenue, van, { ...none, volume: 50 }), 2)
  })
  it("the sell change it asks for does reach the target", () => {
    const l = { ...none, cost: 7 }
    const sell = sellChangeForTarget(van, l)
    near(project(van, { ...l, sell: sell as number }).margin, 12)
  })
  it("break-even cost leaves zero profit", () => {
    const l = { ...none, sell: 3 }
    near(project(van, { ...l, cost: breakEvenCostChange(van, l) as number }).profit, 0)
  })
  it("the company total moves by the group's change only", () => near(companyWith(all, van, { ...none, cost: 10 }).profit, 21000))
  it("changing all loads equals the company", () => {
    const l = { cost: 4, sell: 2, volume: -10, target: 12 }
    near(companyWith(all, all, l).profit, project(all, l).profit)
  })
  it("the change printed is the difference of the numbers printed", () => {
    expect(shownChange(3.4572, 3.8029, 2)).toBe(0.34)
    expect(shownChange(198740.4, 198740.4, 0)).toBe(0)
  })
  it("a season that rose is never called a fall", () => {
    const s = { from: "2025-12-16", lowDate: "2025-12-17" }
    expect(seasonalFall({ ...s, change: 0.1 })).toBe(null)
    expect(seasonalFall({ ...s, change: -2.9 })).toBe(null)
    expect(seasonalFall({ ...s, change: -8.9 })?.change).toBe(-8.9)
    expect(seasonalFall(null)).toBe(null)
  })
  it("merges series by date and leaves a gap where one has no value", () => {
    expect(mergeSeries({ a: [{ date: "2026-12-02", value: 2 }], b: [{ date: "2026-12-01", value: 1 }, { date: "2026-12-02", value: 3 }] })).toEqual([
      { date: "2026-12-01", a: null, b: 1 },
      { date: "2026-12-02", a: 2, b: 3 },
    ])
  })
})
