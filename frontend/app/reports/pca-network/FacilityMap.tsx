"use client";

import { useEffect, useRef, useState } from "react";
import L from "leaflet";
import "leaflet.markercluster";
import { LocateFixed, Map, Plus, Minus, Maximize2 } from "lucide-react";
import {
  Facility,
  COLORS,
  MANAGERS,
  INITIALS,
  escapeHTML,
  US_STATES_URL,
} from "@/lib/pca-network";

interface Props {
  facilities: Facility[];
  onSelect: (f: Facility) => void;
  focused: Facility | null;
  nationalOverview: boolean;
  onClearFocus: () => void;
}
// Closely frame the bundled contiguous-state outlines, leaving only a small gutter.
const US_BOUNDS: L.LatLngBoundsExpression = [
  [25.05, -124.8],
  [49.45, -66.9],
];
function facilityBounds(facilities: Facility[]): L.LatLngBoundsExpression {
  const points = facilities
    .filter(f => f.latitude !== null && f.longitude !== null)
    .map(f => [f.latitude!, f.longitude!] as L.LatLngTuple);
  return points.length ? L.latLngBounds(points) : US_BOUNDS;
}
function fitOverview(map: L.Map, bounds: L.LatLngBoundsExpression) {
  map.stop();
  map.eachLayer(layer => layer.closeTooltip());
  map.fitBounds(bounds, {
    padding: bounds === US_BOUNDS ? [18, 12] : [30, 30],
    maxZoom: 11,
    animate: false,
  });
}
export default function FacilityMap({
  facilities,
  onSelect,
  focused,
  nationalOverview,
  onClearFocus,
}: Props) {
  const container = useRef<HTMLDivElement>(null);
  const mapRef = useRef<L.Map | null>(null);
  const markerRefs = useRef<Record<string, L.Marker>>({});
  const clusterRef = useRef<L.MarkerClusterGroup | null>(null);
  const overviewBoundsRef = useRef<L.LatLngBoundsExpression>(US_BOUNDS);
  const overviewActiveRef = useRef(true);
  const focusedRef = useRef(focused);
  focusedRef.current = focused;
  const selectRef = useRef(onSelect);
  selectRef.current = onSelect;
  const [mapReady, setMapReady] = useState(false);
  const [labels, setLabels] = useState(false);
  const [mapError, setMapError] = useState("");
  const [fullscreen, setFullscreen] = useState(false);
  useEffect(() => {
    if (!container.current) return;
    const map = L.map(container.current, {
      zoomControl: false,
      scrollWheelZoom: false,
      minZoom: 1,
      maxZoom: 19,
      zoomSnap: 0.01,
      attributionControl: true,
    });
    mapRef.current = map;
    fitOverview(map, US_BOUNDS);
    map.on("dragstart", () => {
      overviewActiveRef.current = false;
    });
    L.control
      .scale({ position: "bottomleft", imperial: true, metric: false })
      .addTo(map);
    map.attributionControl.addAttribution(
      'State boundaries: <a href="https://leafletjs.com/examples/choropleth/" target="_blank" rel="noopener">Leaflet / US Census</a>'
    );
    const abort = new AbortController();
    fetch(US_STATES_URL, { signal: abort.signal })
      .then(r => {
        if (!r.ok) throw new Error("Basemap unavailable");
        return r.json();
      })
      .then(data => {
        const layer = L.geoJSON(data, {
          style: {
            color: "#cdd5d9",
            weight: 1.2,
            fillColor: "#f9faf8",
            fillOpacity: 1,
          },
          onEachFeature: (feature, stateLayer) => {
            const bounds = (stateLayer as L.Polygon).getBounds();
            L.marker(bounds.getCenter(), {
              interactive: false,
              icon: L.divIcon({
                className: "state-label",
                html: escapeHTML(feature.properties.name),
                iconSize: [110, 20],
                iconAnchor: [55, 10],
              }),
            }).addTo(map);
          },
        }).addTo(map);
        layer.bringToBack();
        setMapReady(true);
      })
      .catch(e => {
        if (e.name !== "AbortError") {
          setMapError(
            "State outlines could not load. Facility pins remain available."
          );
          setMapReady(true);
        }
      });
    const resize = new ResizeObserver(() => {
      map.invalidateSize({ pan: false });
      if (overviewActiveRef.current && !focusedRef.current)
        fitOverview(map, overviewBoundsRef.current);
    });
    resize.observe(container.current);
    return () => {
      abort.abort();
      resize.disconnect();
      map.remove();
      mapRef.current = null;
    };
  }, []);
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    if (clusterRef.current) map.removeLayer(clusterRef.current);
    const cluster = L.markerClusterGroup({
      maxClusterRadius: 22,
      spiderfyOnMaxZoom: true,
      showCoverageOnHover: false,
      zoomToBoundsOnClick: true,
      spiderfyDistanceMultiplier: 1.5,
      iconCreateFunction: c => {
        const children = c.getAllChildMarkers();
        const counts: Record<string, number> = {};
        children.forEach(m => {
          const manager = (m.options as L.MarkerOptions & { manager: string })
            .manager;
          counts[manager] = (counts[manager] || 0) + 1;
        });
        let offset = 0;
        const segments = MANAGERS.filter(m => counts[m]).map(m => {
          const start = offset;
          offset += (counts[m] / children.length) * 100;
          return `${COLORS[m]} ${start}% ${offset}%`;
        });
        return L.divIcon({
          className: "facility-cluster",
          html: `<div style="background:conic-gradient(${segments.join(",")})"><span>${children.length}</span></div>`,
          iconSize: [32, 32],
          iconAnchor: [16, 16],
        });
      },
    });
    markerRefs.current = {};
    facilities
      .filter(f => f.latitude !== null && f.longitude !== null)
      .forEach(f => {
        const color = COLORS[f.manager] || "#667085";
        const approximate = f.geocodeStatus !== "Address match";
        const marker = L.marker([f.latitude!, f.longitude!], {
          manager: f.manager,
          facilityId: f.id,
          title: `${f.name} · ${f.manager}`,
          keyboard: true,
          icon: L.divIcon({
            className: "facility-pin",
            html: `<span class="pin-dot ${approximate ? "approximate" : ""}" style="--pin:${color}">${INITIALS[f.manager] || "?"}</span>${labels ? `<em>${escapeHTML(f.cims || `#${f.plantNumber}`)}</em>` : ""}`,
            iconSize: [20, 20],
            iconAnchor: [10, 10],
          }),
        } as L.MarkerOptions);
        const coLocated = f.coLocatedIds?.length
          ? `<small>Shared address · ${f.coLocatedIds.length + 1} records</small>`
          : "";
        marker.bindTooltip(
          `<div class="pin-tooltip"><span class="tooltip-eyebrow">${escapeHTML(f.cims || "NO CIMS")} · PLANT ${escapeHTML(f.plantNumber)}</span><strong>${escapeHTML(f.name)}</strong><span><i style="background:${color}"></i>${escapeHTML(f.manager)}</span><small>${escapeHTML(f.region)} · ${escapeHTML(f.type)}</small>${coLocated}${approximate ? '<small class="approx-note">Approximate location — review details</small>' : ""}</div>`,
          { direction: "top", offset: [0, -10], className: "network-tooltip" }
        );
        marker.on("click", () => selectRef.current(f));
        cluster.addLayer(marker);
        markerRefs.current[f.id] = marker;
      });
    cluster.on("clustermouseover", event => {
      const grouped = event.layer as L.MarkerCluster;
      const ids = grouped
        .getAllChildMarkers()
        .map(
          m =>
            (m.options as L.MarkerOptions & { facilityId: string }).facilityId
        );
      const items = facilities.filter(f => ids.includes(f.id));
      const rows = items
        .slice(0, 12)
        .map(
          f =>
            `<span><i style="background:${COLORS[f.manager]}"></i>${escapeHTML(f.cims || `#${f.plantNumber}`)} · ${escapeHTML(f.name)}<small>${escapeHTML(f.manager)}</small></span>`
        )
        .join("");
      grouped
        .bindTooltip(
          `<div class="pin-tooltip cluster-tooltip"><strong>${items.length} nearby facility records</strong>${rows}${items.length > 12 ? `<small>+ ${items.length - 12} more facilities</small>` : ""}<small>Click to zoom in and select individual facilities.</small></div>`,
          { direction: "top", className: "network-tooltip" }
        )
        .openTooltip();
    });
    cluster.on("clustermouseout", event =>
      (event.layer as L.MarkerCluster).closeTooltip()
    );
    cluster.addTo(map);
    clusterRef.current = cluster;
  }, [facilities, mapReady, labels]);
  useEffect(() => {
    overviewBoundsRef.current = nationalOverview
      ? US_BOUNDS
      : facilityBounds(facilities);
  }, [facilities, nationalOverview]);
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady || focused) return;
    overviewActiveRef.current = true;
    fitOverview(map, overviewBoundsRef.current);
  }, [facilities, mapReady, focused, nationalOverview]);
  useEffect(() => {
    if (!fullscreen) return;
    const close = (event: KeyboardEvent) => {
      if (event.key === "Escape") setFullscreen(false);
    };
    document.addEventListener("keydown", close);
    return () => document.removeEventListener("keydown", close);
  }, [fullscreen]);
  useEffect(() => {
    if (
      !focused ||
      !mapReady ||
      focused.latitude === null ||
      focused.longitude === null
    )
      return;
    let cancelled = false;
    overviewActiveRef.current = false;
    const marker = markerRefs.current[focused.id];
    if (marker && clusterRef.current)
      clusterRef.current.zoomToShowLayer(marker, () => {
        if (!cancelled) marker.openTooltip();
      });
    else mapRef.current?.setView([focused.latitude, focused.longitude], 10);
    return () => {
      cancelled = true;
    };
  }, [focused, mapReady, facilities, labels]);
  useEffect(() => {
    const timer = setTimeout(() => {
      const map = mapRef.current;
      if (!map) return;
      map.invalidateSize({ pan: false });
      if (!focusedRef.current) {
        overviewActiveRef.current = true;
        fitOverview(map, overviewBoundsRef.current);
      }
    }, 100);
    return () => clearTimeout(timer);
  }, [fullscreen]);
  const fit = (national: boolean) => {
    overviewBoundsRef.current = national
      ? US_BOUNDS
      : facilityBounds(facilities);
    overviewActiveRef.current = true;
    onClearFocus();
    if (mapRef.current) fitOverview(mapRef.current, overviewBoundsRef.current);
  };
  const zoom = (direction: number) => {
    overviewActiveRef.current = false;
    mapRef.current?.setZoom(mapRef.current.getZoom() + direction);
  };
  return (
    <section
      className={`map-card ${fullscreen ? "map-fullscreen" : ""}`}
      aria-label="Interactive US facility map"
    >
      <div className="map-heading">
        <div>
          <h2>
            National coverage{" "}
            <span className="small-count">{facilities.length} facilities</span>
          </h2>
          <p>Explore facilities and transportation manager territories.</p>
        </div>
        <div className="map-toolbar">
          <span
            className="atlas-mode"
            title="Bundled US state basemap — no external street tiles required"
          >
            <Map size={14} /> Atlas
          </span>
          <button
            className="map-fit-button"
            onClick={() => fit(true)}
            title="Fit the entire contiguous US map to this screen"
            aria-label="Fit entire US map"
          >
            <Map size={14} /> Fit US
          </button>
          <button
            className="icon-btn"
            onClick={() => fit(nationalOverview)}
            title="Fit filtered facilities"
            aria-label="Fit filtered facilities"
          >
            <LocateFixed size={17} />
          </button>
          <button
            className="icon-btn"
            onClick={() => setFullscreen(!fullscreen)}
            title={fullscreen ? "Exit expanded map" : "Expand map"}
            aria-label={fullscreen ? "Exit expanded map" : "Expand map"}
          >
            <Maximize2 size={16} />
          </button>
        </div>
      </div>
      <div className="map-surface">
        <div ref={container} className="leaflet-surface" />
        <div className="map-zoom">
          <button onClick={() => zoom(1)} aria-label="Zoom in">
            <Plus size={18} />
          </button>
          <button onClick={() => zoom(-1)} aria-label="Zoom out">
            <Minus size={18} />
          </button>
        </div>
        <label className="map-label-toggle">
          <input
            type="checkbox"
            checked={labels}
            onChange={e => setLabels(e.target.checked)}
          />{" "}
          Show facility codes
        </label>
        {!facilities.length && (
          <div className="map-empty">No facilities match these filters.</div>
        )}
        {mapError && <div className="map-error">{mapError}</div>}
      </div>
      <div className="map-legend">
        <span className="legend-title">TRANSPORTATION MANAGER</span>
        {MANAGERS.map(m => (
          <span className="legend-item" key={m}>
            <i style={{ background: COLORS[m] }} />
            {m}
            <b>{facilities.filter(f => f.manager === m).length}</b>
          </span>
        ))}
        <span className="cluster-hint">
          Numbered pins group nearby facilities. Zoom in to separate.
        </span>
      </div>
    </section>
  );
}
