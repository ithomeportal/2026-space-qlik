// Ported 1:1 from the Manus build (client/src/lib/network.test.ts), 2026-12-11.
import { describe, it, expect } from "./expect";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import {
  Facility,
  EMPTY_FILTERS,
  filterFacilities,
  escapeHTML,
  toggleSelection,
} from "../../lib/pca-network";
const data: Facility[] = JSON.parse(
  readFileSync(
    resolve(__dirname, "../../../backend/app/data/pca_network/facilities.json"),
    "utf8"
  )
);
describe("Workbook-backed transportation network", () => {
  it("preserves 98 unique records across 95 addresses", () => {
    expect(data).toHaveLength(98);
    expect(new Set(data.map(f => f.id)).size).toBe(98);
    expect(new Set(data.map(f => f.siteKey)).size).toBe(95);
    expect(filterFacilities(data, EMPTY_FILTERS)).toHaveLength(98);
  });
  it("filters each manager without changing their assignments", () => {
    for (const [manager, count] of Object.entries({
      HULSE: 35,
      GALAT: 28,
      MICHELSEN: 28,
      KLOBUCAR: 7,
    })) {
      const subset = filterFacilities(data, {
        ...EMPTY_FILTERS,
        managers: [manager],
      });
      expect(subset).toHaveLength(count);
      expect(subset.every(f => f.manager === manager)).toBe(true);
    }
  });
  it("uses all six regions with Texas separate", () => {
    for (const [region, count] of Object.entries({
      Northeast: 13,
      Southeast: 27,
      Midwest: 28,
      Mountain: 7,
      "West Coast": 12,
      Texas: 11,
    })) {
      expect(
        filterFacilities(data, { ...EMPTY_FILTERS, regions: [region] })
      ).toHaveLength(count);
    }
    expect(
      data.filter(f => f.state === "TX").every(f => f.region === "Texas")
    ).toBe(true);
    expect(
      data.filter(f => f.region !== "Texas").every(f => f.state !== "TX")
    ).toBe(true);
  });
  it("combines manager, region, type, and search filters", () => {
    const subset = filterFacilities(data, {
      ...EMPTY_FILTERS,
      managers: ["MICHELSEN"],
      regions: ["Texas"],
      type: "Full-line",
    });
    expect(subset.length).toBeGreaterThan(0);
    expect(
      subset.every(
        f =>
          f.manager === "MICHELSEN" &&
          f.region === "Texas" &&
          f.type === "Full-line"
      )
    ).toBe(true);
    expect(
      filterFacilities(data, { ...EMPTY_FILTERS, search: "arlington" })
    ).toHaveLength(2);
    expect(data.filter(f => f.plantNumber === "302")).toHaveLength(7);
    expect(
      filterFacilities(data, { ...EMPTY_FILTERS, search: "302" })
    ).toHaveLength(8); // Also matches Salem ZIP 97302.
    expect(
      filterFacilities(data, {
        ...EMPTY_FILTERS,
        search: "NONEXISTENT FACILITY XYZ",
      })
    ).toHaveLength(0);
  });
  it.each([
    "name",
    "plantNumber",
    "cims",
    "address",
    "city",
    "state",
    "zip",
    "type",
    "region",
    "manager",
  ] as const)("searches the %s column case-insensitively", field => {
    const record = data.find(f => f.cims === "ARN")!;
    const search = String(record[field]).toUpperCase();
    const results = filterFacilities(data, { ...EMPTY_FILTERS, search });
    expect(results.map(f => f.id)).toContain(record.id);
  });
  it("matches combined terms across columns regardless of order and punctuation", () => {
    const result = filterFacilities(data, {
      ...EMPTY_FILTERS,
      search: "  mIcHeLsEn,   ARLINGTON tx  ",
    });
    expect(result).toHaveLength(1);
    expect(result[0].cims).toBe("ARL");
    expect(
      filterFacilities(data, {
        ...EMPTY_FILTERS,
        search: "Arlington, TX 76011",
      })
    ).toHaveLength(2);
    expect(
      filterFacilities(data, {
        ...EMPTY_FILTERS,
        search: "Arlington Full-line",
      })
    ).toHaveLength(1);
  });
  it("respects existing filters when searching and restores their results when cleared", () => {
    const filters = {
      ...EMPTY_FILTERS,
      regions: ["Texas"],
      managers: ["MICHELSEN"],
    };
    expect(
      filterFacilities(data, { ...filters, search: "arlington" })
    ).toHaveLength(1);
    expect(
      filterFacilities(data, { ...filters, search: "HULSE" })
    ).toHaveLength(0);
    expect(filterFacilities(data, { ...filters, search: "   " })).toEqual(
      filterFacilities(data, filters)
    );
  });
  it("finds displayed missing CIMS and shared-address captions", () => {
    expect(
      filterFacilities(data, { ...EMPTY_FILTERS, search: "not provided" })
    ).toHaveLength(2);
    const results = filterFacilities(data, {
      ...EMPTY_FILTERS,
      search: "shared address",
    });
    expect(results).toHaveLength(6);
    expect(results.every(f => f.coLocatedIds.length > 0)).toBe(true);
  });
  it("retains shared-address records with different managers", () => {
    const arlington = data.filter(f => f.city === "Arlington");
    expect(arlington).toHaveLength(2);
    expect(new Set(arlington.map(f => f.manager)).size).toBe(2);
    expect(arlington[0].coLocatedIds).toContain(arlington[1].id);
    expect(arlington[1].coLocatedIds).toContain(arlington[0].id);
  });
  it("marks approximate positions and preserves ZIP zeros and missing values", () => {
    expect(
      filterFacilities(data, { ...EMPTY_FILTERS, quality: "needs-review" })
    ).toHaveLength(10);
    expect(
      filterFacilities(data, { ...EMPTY_FILTERS, quality: "Address match" })
    ).toHaveLength(88);
    expect(data.filter(f => !f.cims)).toHaveLength(2);
    expect(data.some(f => f.zip === "01060")).toBe(true);
    expect(data.every(f => /^\d{5}$/.test(f.zip))).toBe(true);
  });
  it("handles multiselection and escapes workbook content in map HTML", () => {
    expect(toggleSelection([], "HULSE")).toEqual(["HULSE"]);
    expect(toggleSelection(["HULSE"], "GALAT")).toEqual(["HULSE", "GALAT"]);
    expect(toggleSelection(["HULSE"], "HULSE")).toEqual([]);
    expect(escapeHTML('<script>"A&B"</script>')).toBe(
      "&lt;script&gt;&quot;A&amp;B&quot;&lt;/script&gt;"
    );
  });
});
