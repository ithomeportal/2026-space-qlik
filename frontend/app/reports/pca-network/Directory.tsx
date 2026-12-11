"use client";

import { useEffect, useMemo, useState } from "react";
import {
  ArrowDownUp,
  ArrowUpRight,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  List,
  Users,
  MapPin,
  Search,
  Download,
  X,
} from "lucide-react";
import { Facility, COLORS, MANAGERS, REGIONS } from "@/lib/pca-network";
interface Props {
  facilities: Facility[];
  onSelect: (f: Facility) => void;
  onExport: () => void;
  search: string;
  onSearchChange: (value: string) => void;
}
type View = "facilities" | "manager" | "region";
type Sort = "name" | "plantNumber" | "city" | "type" | "region" | "manager";
function FacilityTable({
  data,
  onSelect,
  sort,
  setSort,
  ascending,
}: {
  data: Facility[];
  onSelect: (f: Facility) => void;
  sort: Sort;
  setSort: (s: Sort) => void;
  ascending: boolean;
}) {
  const headings: [string, Sort][] = [
    ["Facility", "name"],
    ["Plant / CIMS", "plantNumber"],
    ["Location", "city"],
    ["Type", "type"],
    ["Region", "region"],
    ["Manager", "manager"],
  ];
  return (
    <div className="table-scroll">
      <table className="facility-table">
        <thead>
          <tr>
            {headings.map(([label, key]) => (
              <th
                key={key}
                aria-sort={
                  sort === key
                    ? ascending
                      ? "ascending"
                      : "descending"
                    : undefined
                }
              >
                <button onClick={() => setSort(key)}>
                  {label}
                  <ArrowDownUp
                    size={12}
                    className={sort === key ? "sort-active" : ""}
                  />
                </button>
              </th>
            ))}
            <th>
              <span className="sr-only">Details</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {data.map(f => (
            <tr key={f.id}>
              <td>
                <button className="facility-name" onClick={() => onSelect(f)}>
                  {f.name}
                  <ArrowUpRight size={13} />
                </button>
                <span className="row-caption">
                  {f.geocodeStatus !== "Address match" && (
                    <span className="quality-dot" title={f.geocodeStatus} />
                  )}
                  {f.coLocatedIds?.length > 0
                    ? "Shared address · separate facility record"
                    : `Source row ${f.sourceRow}`}
                </span>
              </td>
              <td>
                <strong className="plant-number">{f.plantNumber}</strong>
                <span className={`cims-code ${!f.cims ? "missing" : ""}`}>
                  {f.cims || "Not provided"}
                </span>
              </td>
              <td>
                <span className="city-text">
                  {f.city}, {f.state} {f.zip}
                </span>
                <span className="row-caption address-caption">{f.address}</span>
              </td>
              <td>
                <span
                  className={`type-badge type-${f.type.toLowerCase().replace(/[^a-z]/g, "")}`}
                >
                  {f.type}
                </span>
              </td>
              <td className="region-cell">{f.region}</td>
              <td>
                <span
                  className="manager-chip"
                  style={{
                    color: COLORS[f.manager],
                    background: `${COLORS[f.manager]}0e`,
                  }}
                >
                  <i style={{ background: COLORS[f.manager] }} />
                  {f.manager}
                </span>
              </td>
              <td>
                <button
                  className="row-open"
                  aria-label={`View ${f.name}, ${f.cims || f.plantNumber}`}
                  onClick={() => onSelect(f)}
                >
                  <ChevronRight size={16} />
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
export default function Directory({
  facilities,
  onSelect,
  onExport,
  search,
  onSearchChange,
}: Props) {
  const [view, setView] = useState<View>("facilities");
  const [page, setPage] = useState(1);
  const [size, setSize] = useState<number | "all">("all");
  const [sort, setSort] = useState<Sort>("name");
  const [ascending, setAscending] = useState(true);
  const [collapsed, setCollapsed] = useState<string[]>([]);
  const sorted = useMemo(
    () =>
      [...facilities].sort((a, b) => {
        const result = String(a[sort]).localeCompare(
          String(b[sort]),
          undefined,
          { numeric: true }
        );
        return ascending ? result : -result;
      }),
    [facilities, sort, ascending]
  );
  useEffect(() => setPage(1), [facilities, size]);
  const changeSort = (key: Sort) => {
    if (sort === key) setAscending(!ascending);
    else {
      setSort(key);
      setAscending(true);
    }
  };
  const pageSize = size === "all" ? Math.max(sorted.length, 1) : size;
  const pages = Math.max(1, Math.ceil(sorted.length / pageSize));
  const current = Math.min(page, pages);
  const groups = view === "manager" ? MANAGERS : REGIONS;
  return (
    <section className="directory-card" id="directory">
      <div className="directory-heading">
        <div>
          <h2>
            Facility directory{" "}
            <span className="small-count">{facilities.length}</span>
          </h2>
          <p>Every facility, organized around the people who move it.</p>
        </div>
        <button
          className="text-button"
          disabled={!facilities.length}
          onClick={onExport}
        >
          <Download size={14} /> Export current view
        </button>
      </div>
      <div className="directory-search-row">
        <label htmlFor="directory-search">Search all columns</label>
        <div className="directory-search-field">
          <Search size={17} aria-hidden="true" />
          <input
            id="directory-search"
            type="search"
            aria-label="Search all directory columns"
            aria-describedby="directory-search-help"
            placeholder="Search facility, plant / CIMS, address, ZIP, type, region, manager…"
            value={search}
            onChange={e => onSearchChange(e.target.value)}
          />
          {search && (
            <button
              type="button"
              aria-label="Clear directory search"
              onClick={() => onSearchChange("")}
            >
              <X size={14} /> Clear
            </button>
          )}
        </div>
        <p id="directory-search-help">
          Search any column or combine terms, such as “Texas MICHELSEN”.
        </p>
      </div>
      <div
        className="directory-tabs"
        role="tablist"
        aria-label="Directory grouping"
      >
        <button
          role="tab"
          aria-selected={view === "facilities"}
          onClick={() => setView("facilities")}
          className={view === "facilities" ? "active" : ""}
        >
          <List size={15} /> All facilities
        </button>
        <button
          role="tab"
          aria-selected={view === "manager"}
          onClick={() => setView("manager")}
          className={view === "manager" ? "active" : ""}
        >
          <Users size={15} /> By manager
        </button>
        <button
          role="tab"
          aria-selected={view === "region"}
          onClick={() => setView("region")}
          className={view === "region" ? "active" : ""}
        >
          <MapPin size={15} /> By region
        </button>
        <span>Click a facility to see all details</span>
      </div>
      {!sorted.length ? (
        <div className="directory-empty">
          <Search size={28} />
          <h3>No matching facilities</h3>
          <p>Try another search or reset the filters on the left.</p>
        </div>
      ) : view === "facilities" ? (
        <>
          <FacilityTable
            data={sorted.slice((current - 1) * pageSize, current * pageSize)}
            onSelect={onSelect}
            sort={sort}
            setSort={changeSort}
            ascending={ascending}
          />
          <div className="table-footer">
            <span>
              Showing {(current - 1) * pageSize + 1}–
              {Math.min(current * pageSize, sorted.length)} of {sorted.length}{" "}
              facilities
            </span>
            <label>
              Rows per page{" "}
              <select
                aria-label="Rows per page"
                value={size}
                onChange={e =>
                  setSize(
                    e.target.value === "all" ? "all" : Number(e.target.value)
                  )
                }
              >
                <option>20</option>
                <option>50</option>
                <option value="all">All</option>
              </select>
            </label>
            <div className="pagination">
              <button
                aria-label="Previous page"
                disabled={current <= 1}
                onClick={() => setPage(current - 1)}
              >
                <ChevronLeft size={15} />
              </button>
              <span>
                {current} / {pages}
              </span>
              <button
                aria-label="Next page"
                disabled={current >= pages}
                onClick={() => setPage(current + 1)}
              >
                <ChevronRight size={15} />
              </button>
            </div>
          </div>
        </>
      ) : (
        <div className="grouped-directory">
          {groups.map(g => {
            const items = sorted.filter(f =>
              view === "manager" ? f.manager === g : f.region === g
            );
            if (!items.length) return null;
            const isCollapsed = collapsed.includes(g);
            return (
              <div className="facility-group" key={g}>
                <button
                  className="group-heading"
                  aria-expanded={!isCollapsed}
                  onClick={() =>
                    setCollapsed(
                      isCollapsed
                        ? collapsed.filter(x => x !== g)
                        : [...collapsed, g]
                    )
                  }
                >
                  <div>
                    {view === "manager" ? (
                      <i
                        className="group-dot"
                        style={{ background: COLORS[g] }}
                      />
                    ) : (
                      <MapPin size={16} />
                    )}
                    <strong>{g}</strong>
                    <span>{items.length} facilities</span>
                  </div>
                  <div className="group-mix">
                    {view === "manager"
                      ? REGIONS.filter(r =>
                          items.some(f => f.region === r)
                        ).map(r => (
                          <span key={r}>
                            {r}{" "}
                            <b>{items.filter(f => f.region === r).length}</b>
                          </span>
                        ))
                      : MANAGERS.filter(m =>
                          items.some(f => f.manager === m)
                        ).map(m => (
                          <span key={m} style={{ color: COLORS[m] }}>
                            {m}{" "}
                            <b>{items.filter(f => f.manager === m).length}</b>
                          </span>
                        ))}
                  </div>
                  <ChevronDown
                    size={17}
                    style={{ transform: isCollapsed ? "rotate(-90deg)" : "" }}
                  />
                </button>
                {!isCollapsed && (
                  <FacilityTable
                    data={items}
                    onSelect={onSelect}
                    sort={sort}
                    setSort={changeSort}
                    ascending={ascending}
                  />
                )}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
