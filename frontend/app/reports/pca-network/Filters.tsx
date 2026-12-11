"use client";

import {
  Search,
  SlidersHorizontal,
  RotateCcw,
  MapPin,
  ChevronRight,
} from "lucide-react";
import {
  COLORS,
  Facility,
  Filters as FilterValues,
  MANAGERS,
  REGIONS,
  toggleSelection,
  filterFacilities,
} from "@/lib/pca-network";
interface Props {
  filters: FilterValues;
  onChange: (f: FilterValues) => void;
  facilities: Facility[];
  onNotes: () => void;
}
export default function Filters({
  filters,
  onChange,
  facilities,
  onNotes,
}: Props) {
  const set = (value: Partial<FilterValues>) =>
    onChange({ ...filters, ...value });
  const active =
    filters.managers.length +
    filters.regions.length +
    (filters.state ? 1 : 0) +
    (filters.type ? 1 : 0) +
    (filters.quality ? 1 : 0) +
    (filters.search ? 1 : 0);
  const countsFor = (kind: "managers" | "regions", value: string) =>
    filterFacilities(facilities, { ...filters, [kind]: [value] }).length;
  return (
    <aside className="filters-panel" aria-label="Facility filters">
      <div className="filters-top">
        <h2>
          <SlidersHorizontal size={16} /> Filters{" "}
          {active > 0 && <span>{active}</span>}
        </h2>
        <button
          onClick={() =>
            onChange({
              search: "",
              managers: [],
              regions: [],
              state: "",
              type: "",
              quality: "",
            })
          }
          className="reset-btn"
          title="Reset all filters"
        >
          <RotateCcw size={12} /> Reset
        </button>
      </div>
      <div className="sidebar-search">
        <Search size={16} />
        <input
          aria-label="Search facilities"
          placeholder="Search name, code, address…"
          value={filters.search}
          onChange={e => set({ search: e.target.value })}
        />
        {filters.search && (
          <button aria-label="Clear search" onClick={() => set({ search: "" })}>
            ×
          </button>
        )}
      </div>
      <div className="filter-section manager-section">
        <div className="filter-label">TRANSPORTATION MANAGER</div>
        <button
          className={`all-option ${!filters.managers.length ? "selected" : ""}`}
          onClick={() => set({ managers: [] })}
        >
          <span className="check-box">
            {!filters.managers.length ? "✓" : ""}
          </span>
          All managers{" "}
          <b>
            {filterFacilities(facilities, { ...filters, managers: [] }).length}
          </b>
        </button>
        {MANAGERS.map(m => (
          <button
            key={m}
            className={`filter-option ${filters.managers.includes(m) ? "selected" : ""}`}
            onClick={() =>
              set({ managers: toggleSelection(filters.managers, m) })
            }
            aria-pressed={filters.managers.includes(m)}
          >
            <span className="check-box">
              {filters.managers.includes(m) ? "✓" : ""}
            </span>
            <i className="manager-dot" style={{ background: COLORS[m] }} />
            <span>{m}</span>
            <b>{countsFor("managers", m)}</b>
          </button>
        ))}
      </div>
      <div className="filter-section region-section">
        <div className="filter-label">
          REGION{" "}
          <button
            onClick={onNotes}
            title="View region definitions"
            aria-label="View region definitions"
          >
            ⓘ
          </button>
        </div>
        <button
          className={`all-option ${!filters.regions.length ? "selected" : ""}`}
          onClick={() => set({ regions: [] })}
        >
          <span className="check-box">
            {!filters.regions.length ? "✓" : ""}
          </span>
          All regions{" "}
          <b>
            {filterFacilities(facilities, { ...filters, regions: [] }).length}
          </b>
        </button>
        {REGIONS.map(r => (
          <button
            key={r}
            className={`filter-option ${filters.regions.includes(r) ? "selected" : ""}`}
            onClick={() =>
              set({ regions: toggleSelection(filters.regions, r) })
            }
            aria-pressed={filters.regions.includes(r)}
          >
            <span className="check-box">
              {filters.regions.includes(r) ? "✓" : ""}
            </span>
            <span>{r}</span>
            {r === "Texas" && <span className="texas-tag">TX</span>}
            <b>{countsFor("regions", r)}</b>
          </button>
        ))}
      </div>
      <div className="filter-section additional-filters">
        <div className="filter-label">REFINE YOUR VIEW</div>
        <label>
          State
          <select
            value={filters.state}
            onChange={e => set({ state: e.target.value })}
          >
            <option value="">All states</option>
            {Array.from(new Set(facilities.map(f => f.state)))
              .sort()
              .map(s => (
                <option key={s}>{s}</option>
              ))}
          </select>
        </label>
        <label>
          Facility type
          <select
            value={filters.type}
            onChange={e => set({ type: e.target.value })}
          >
            <option value="">All facility types</option>
            {Array.from(new Set(facilities.map(f => f.type)))
              .sort()
              .map(t => (
                <option key={t}>{t}</option>
              ))}
          </select>
        </label>
        <label>
          Location accuracy
          <select
            value={filters.quality}
            onChange={e => set({ quality: e.target.value })}
          >
            <option value="">All locations</option>
            <option value="Address match">Address matched</option>
            <option value="needs-review">Approximate / unmapped</option>
          </select>
        </label>
      </div>
      <div className="sidebar-note">
        <MapPin size={17} />
        <div>
          <strong>One network. Clear ownership.</strong>
          <p>Colors identify managers, not regions. Texas is its own region.</p>
          <button onClick={onNotes}>
            Data & region definitions <ChevronRight size={12} />
          </button>
        </div>
      </div>
    </aside>
  );
}
