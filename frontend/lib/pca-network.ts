/**
 * PCA Network (request 2026-12-11) — the data library of the Manus "PCA
 * Transportation Network" app, ported one-for-one (filters, search, CSV export).
 *
 * Kept free of React / Next imports: `tests/pca-network/*.test.ts` runs it under
 * plain `node --test` (scripts/run-node-tests.cjs), the same tests the Manus build
 * shipped. The facility snapshot comes from the GATED backend section, never a
 * public file — addresses and manager assignments stay behind the report gate.
 * Spec: docs/SPEC-PCA-NETWORK.md.
 */
export const FACILITIES_URL = "/api/proxy/custom/pca-network/facilities";
export const WORKBOOK_URL = "/api/proxy/custom/pca-network/workbook";
// Public geography (Leaflet / US Census state outlines) — a static file is fine.
export const US_STATES_URL = "/pca-network/us-states.json";
export interface Facility {
  id: string;
  sourceRow: number;
  plantNumber: string;
  cims: string | null;
  name: string;
  address: string;
  zip: string;
  city: string;
  state: string;
  type: string;
  manager: string;
  region: string;
  latitude: number | null;
  longitude: number | null;
  geocodeStatus: string;
  geocodeSource: string;
  matchedAddress: string | null;
  notes: string[];
  siteKey: string;
  coLocatedIds: string[];
}
export interface Metadata {
  totalRecords: number;
  uniqueSites: number;
  missingCims: number;
  managerCounts: Record<string, number>;
  regionCounts: Record<string, number>;
  typeCounts: Record<string, number>;
  stateCounts: Record<string, number>;
  geocodeCounts: Record<string, number>;
  sourceFilename: string;
  regionStates: Record<string, string[]>;
  notes: string[];
  sources: unknown;
}
export const MANAGERS = ["MICHELSEN", "HULSE", "GALAT", "KLOBUCAR"];
export const COLORS: Record<string, string> = {
  MICHELSEN: "#267db3",
  HULSE: "#17856d",
  GALAT: "#8457b4",
  KLOBUCAR: "#d89029",
};
export const INITIALS: Record<string, string> = {
  MICHELSEN: "MI",
  HULSE: "HU",
  GALAT: "GA",
  KLOBUCAR: "KL",
};
export const REGIONS = [
  "Northeast",
  "Southeast",
  "Midwest",
  "Mountain",
  "West Coast",
  "Texas",
];
export interface Filters {
  search: string;
  managers: string[];
  regions: string[];
  state: string;
  type: string;
  quality: string;
}
export const EMPTY_FILTERS: Filters = {
  search: "",
  managers: [],
  regions: [],
  state: "",
  type: "",
  quality: "",
};
function normalizeSearch(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim();
}
export function filterFacilities(data: Facility[], f: Filters): Facility[] {
  const terms = normalizeSearch(f.search).split(/\s+/).filter(Boolean);
  return data.filter(
    x =>
      (!f.managers.length || f.managers.includes(x.manager)) &&
      (!f.regions.length || f.regions.includes(x.region)) &&
      (!f.state || f.state === x.state) &&
      (!f.type || f.type === x.type) &&
      (!f.quality ||
        (f.quality === "needs-review"
          ? x.geocodeStatus !== "Address match"
          : x.geocodeStatus === f.quality)) &&
      (!terms.length ||
        terms.every(term =>
          normalizeSearch(
            [
              x.name,
              x.cims || "Not provided",
              x.plantNumber,
              x.address,
              x.city,
              x.state,
              x.zip,
              x.manager,
              x.region,
              x.type,
              x.geocodeStatus,
              x.coLocatedIds?.length
                ? "Shared address separate facility record"
                : `Source row ${x.sourceRow}`,
            ].join(" ")
          ).includes(term)
        ))
  );
}
export function toggleSelection(values: string[], value: string) {
  return values.includes(value)
    ? values.filter(x => x !== value)
    : [...values, value];
}
export function escapeHTML(text: string) {
  return text.replace(
    /[&<>"']/g,
    c =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ]!
  );
}
export function exportCSV(data: Facility[]) {
  const columns: [string, keyof Facility][] = [
    ["Record ID", "id"],
    ["Plant #", "plantNumber"],
    ["CIMS", "cims"],
    ["Facility", "name"],
    ["Address", "address"],
    ["ZIP", "zip"],
    ["City", "city"],
    ["State", "state"],
    ["Type", "type"],
    ["Transportation manager", "manager"],
    ["Region", "region"],
    ["Latitude", "latitude"],
    ["Longitude", "longitude"],
    ["Location accuracy", "geocodeStatus"],
    ["Geocode source", "geocodeSource"],
    ["Matched address", "matchedAddress"],
    ["Source row", "sourceRow"],
    ["Notes", "notes"],
    ["Site key", "siteKey"],
    ["Co-located record IDs", "coLocatedIds"],
  ];
  const safe = (v: unknown) => {
    let s = Array.isArray(v) ? v.join("; ") : v == null ? "" : String(v);
    if (/^[=+@\t\r]/.test(s) || (/^-/.test(s) && Number.isNaN(Number(s))))
      s = "'" + s;
    return '"' + s.replace(/"/g, '""') + '"';
  };
  const csv =
    "\uFEFF" +
    [
      columns.map(([label]) => safe(label)).join(","),
      ...data.map(x => columns.map(([, key]) => safe(x[key])).join(",")),
    ].join("\r\n");
  const url = URL.createObjectURL(
    new Blob([csv], { type: "text/csv;charset=utf-8;" })
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = `PCA_facilities_${data.length}_records.csv`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
