"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import {
  MapPin,
  Network,
  Download,
  ChevronDown,
  ArrowUpRight,
  ArrowLeft,
  X,
  Info,
  FileSpreadsheet,
  ListFilter,
  AlertTriangle,
  CheckCircle2,
  Loader2,
} from "lucide-react";
import Filters from "./Filters";
import Directory from "./Directory";
import FacilityDetails from "./FacilityDetails";
import DataNotes from "./DataNotes";
import {
  Facility,
  Metadata,
  Filters as FilterValues,
  EMPTY_FILTERS,
  filterFacilities,
  exportCSV,
  FACILITIES_URL,
  WORKBOOK_URL,
} from "@/lib/pca-network";
import { downloadWorkbook } from "./workbookDownload";
import { FavoriteToggle } from "@/components/FavoriteToggle";
import { useRailOffset } from "./useRailOffset";
import StatsStrip from "./StatsStrip";
import { filterChips } from "./filterChips";
import "leaflet/dist/leaflet.css";
import "leaflet.markercluster/dist/MarkerCluster.css";
import "./pca-network.css";

// Leaflet touches `window` at import time — the map is client-only.
const FacilityMap = dynamic(() => import("./FacilityMap"), {
  ssr: false,
  loading: () => (
    <section className="map-card" aria-label="Interactive US facility map">
      <div className="map-surface" />
    </section>
  ),
});

interface SnapshotEnvelope {
  success: boolean;
  data?: { facilities: Facility[]; metadata: Metadata | null };
}

export function PcaNetworkApp({ fontClassName }: { fontClassName: string }) {
  const rootRef = useRef<HTMLDivElement>(null);
  useRailOffset(rootRef);
  const [all, setAll] = useState<Facility[]>([]);
  const [metadata, setMetadata] = useState<Metadata | null>(null);
  const [filters, setFilters] = useState<FilterValues>(EMPTY_FILTERS);
  const [selected, setSelected] = useState<Facility | null>(null);
  const [focused, setFocused] = useState<Facility | null>(null);
  const [notes, setNotes] = useState(false);
  const [exportsOpen, setExportsOpen] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    setLoading(true);
    setError("");
    // One gated section carries both files of the original (facilities +
    // metadata), so they can never come from two different snapshots.
    fetch(FACILITIES_URL, { headers: { "Content-Type": "application/json" } })
      .then(r => {
        if (!r.ok) throw new Error("Facility data unavailable");
        return r.json() as Promise<SnapshotEnvelope>;
      })
      .then(body => {
        const data = body?.data?.facilities;
        if (!body?.success || !Array.isArray(data))
          throw new Error("Invalid facility data");
        setAll(data);
        setMetadata(body.data?.metadata ?? null);
      })
      .catch(() =>
        setError(
          "The facility workbook data could not be loaded. Please retry."
        )
      )
      .finally(() => setLoading(false));
  }, []);
  useEffect(load, [load]);
  useEffect(() => {
    if (!exportsOpen) return;
    const close = (e: KeyboardEvent) => {
      if (e.key === "Escape") setExportsOpen(false);
    };
    document.addEventListener("keydown", close);
    return () => document.removeEventListener("keydown", close);
  }, [exportsOpen]);
  const visible = useMemo(() => filterFacilities(all, filters), [all, filters]);
  useEffect(() => {
    if (focused && !visible.some(f => f.id === focused.id)) setFocused(null);
    if (selected && !visible.some(f => f.id === selected.id)) setSelected(null);
  }, [visible, focused, selected]);
  const review = all.filter(f => f.geocodeStatus !== "Address match").length;
  const active =
    filters.search ||
    filters.managers.length ||
    filters.regions.length ||
    filters.state ||
    filters.type ||
    filters.quality;
  const closeDetails = useCallback(() => {
    setSelected(null);
    setFocused(null);
  }, []);
  const closeNotes = useCallback(() => setNotes(false), []);
  const select = useCallback((f: Facility) => {
    setSelected(f);
    setFocused(f);
  }, []);
  const exportCurrent = () => {
    exportCSV(visible);
    setExportsOpen(false);
  };
  const backToAllFacilities = () => {
    setFilters({ ...EMPTY_FILTERS });
    setSelected(null);
    setFocused(null);
    document.getElementById("network")?.scrollIntoView({ behavior: "smooth" });
  };
  const chips = filterChips(filters, setFilters);
  return (
    <div ref={rootRef} className={`pca-network network-app ${fontClassName}`}>
      <header className="app-header">
        <Link
          href="/reports/pca-network"
          onClick={e => {
            e.preventDefault();
            backToAllFacilities();
          }}
          className="brand"
          aria-label="PCA Transportation Network home"
        >
          <span className="brand-mark">
            <Network size={23} />
          </span>
          <strong>
            PCA<span>TRANSPORTATION NETWORK</span>
          </strong>
        </Link>
        <nav className="header-nav">
          <a className="active" href="#network">
            <MapPin size={15} /> Network overview
          </a>
          <a href="#directory">
            <ListFilter size={15} /> Facility directory
          </a>
        </nav>
        <div className="header-right">
          <span className="snapshot-label">
            <span /> Workbook snapshot
          </span>
          <button
            className="header-info"
            onClick={() => setNotes(true)}
            aria-label="Data information"
          >
            <Info size={18} />
          </button>
          <span className="header-avatar">PN</span>
        </div>
      </header>
      <div className="app-layout">
        <Filters
          filters={filters}
          onChange={setFilters}
          facilities={all}
          onNotes={() => setNotes(true)}
        />
        <main id="network" className="main-content">
          <div className="page-heading">
            <div>
              <span className="eyebrow">NETWORK INTELLIGENCE</span>
              <h1>Facilities & territories <FavoriteToggle /></h1>
              <p>
                A clear view of your facilities. The right manager, every time.
              </p>
            </div>
            <div className="export-wrapper">
              <button
                className="primary-button"
                onClick={() => setExportsOpen(!exportsOpen)}
                aria-expanded={exportsOpen}
                disabled={loading || !!error}
              >
                <Download size={16} /> Export network <ChevronDown size={14} />
              </button>
              {exportsOpen && (
                <>
                  <div
                    className="menu-dismiss"
                    onClick={() => setExportsOpen(false)}
                  />
                  <div className="export-menu">
                    <button onClick={exportCurrent} disabled={!visible.length}>
                      <Download size={16} />
                      <div>
                        <strong>Filtered facility CSV</strong>
                        <small>{visible.length} records · all details</small>
                      </div>
                    </button>
                    <a
                      href={WORKBOOK_URL}
                      download
                      onClick={e => {
                        setExportsOpen(false);
                        void downloadWorkbook(e);
                      }}
                    >
                      <FileSpreadsheet size={17} />
                      <div>
                        <strong>Complete Excel workbook</strong>
                        <small>
                          All {all.length} records · grouped lists & summaries
                        </small>
                      </div>
                    </a>
                  </div>
                </>
              )}
            </div>
          </div>
          {loading ? (
            <div className="loading-panel">
              <Loader2 size={26} className="spin" />
              <h2>Loading your facility network</h2>
              <p>
                Preparing map locations and transportation-manager assignments.
              </p>
            </div>
          ) : error ? (
            <div className="loading-panel">
              <AlertTriangle size={28} />
              <h2>Data unavailable</h2>
              <p>{error}</p>
              <button className="primary-button" onClick={load}>
                Retry loading
              </button>
            </div>
          ) : (
            <>
              <StatsStrip visible={visible} all={all} active={!!active} />
              <div className="view-summary" aria-live="polite">
                <span>
                  <span className="live-dot" />
                  Showing <strong>{visible.length}</strong> of {all.length}{" "}
                  facilities{" "}
                  {active
                    ? "matching your filters"
                    : "across the complete network"}
                </span>
                {chips.length > 0 ? (
                  <div className="filter-chips">
                    {chips.map(c => (
                      <button key={c.label} onClick={c.remove}>
                        {c.label}
                        <X size={11} />
                      </button>
                    ))}
                  </div>
                ) : (
                  <span className="view-status">
                    <CheckCircle2 size={13} /> All manager assignments included
                  </span>
                )}
              </div>
              <FacilityMap
                facilities={visible}
                onSelect={select}
                focused={focused}
                nationalOverview={!active}
                onClearFocus={closeDetails}
              />
              {review > 0 && (
                <div className="quality-banner">
                  <AlertTriangle size={15} />
                  <span>
                    <strong>
                      {review}{" "}
                      {review === 1 ? "location uses" : "locations use"}{" "}
                      approximate or unavailable coordinates.
                    </strong>{" "}
                    All source records remain in the directory.
                  </span>
                  {filters.quality === "needs-review" ? (
                    <button onClick={backToAllFacilities}>
                      <ArrowLeft size={13} /> Back to all facilities (
                      {all.length})
                    </button>
                  ) : (
                    <button
                      onClick={() =>
                        setFilters({
                          ...EMPTY_FILTERS,
                          quality: "needs-review",
                        })
                      }
                    >
                      Review locations <ArrowUpRight size={13} />
                    </button>
                  )}
                </div>
              )}
              <Directory
                facilities={visible}
                onSelect={select}
                onExport={exportCurrent}
                search={filters.search}
                onSearchChange={search =>
                  setFilters(previous => ({ ...previous, search }))
                }
              />
              <footer className="app-footer">
                <span>
                  <FileSpreadsheet size={13} /> Source: uploaded PCA plant
                  locations & transportation managers workbook
                </span>
                <button onClick={() => setNotes(true)}>
                  Data quality & region definitions <ArrowUpRight size={12} />
                </button>
              </footer>
            </>
          )}
        </main>
      </div>
      {selected && (
        <FacilityDetails
          facility={selected}
          all={all}
          onClose={closeDetails}
          onSelect={select}
          onLocate={() => {
            setFocused({ ...selected });
            document
              .getElementById("network")
              ?.scrollIntoView({ behavior: "smooth" });
          }}
        />
      )}
      {notes && (
        <DataNotes metadata={metadata} all={all} onClose={closeNotes} />
      )}
    </div>
  );
}
