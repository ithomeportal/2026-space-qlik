"use client";

import { useEffect, useRef } from "react";
import {
  X,
  MapPin,
  ArrowUpRight,
  Copy,
  Building2,
  AlertTriangle,
  Check,
  FileSpreadsheet,
} from "lucide-react";
import { Facility, COLORS, INITIALS } from "@/lib/pca-network";
import { toast } from "sonner";
interface Props {
  facility: Facility;
  all: Facility[];
  onClose: () => void;
  onSelect: (f: Facility) => void;
  onLocate: () => void;
}
export default function FacilityDetails({
  facility: f,
  all,
  onClose,
  onSelect,
  onLocate,
}: Props) {
  const closeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      previous?.focus();
    };
  }, [onClose]);
  const color = COLORS[f.manager];
  const peers = all.filter(x => f.coLocatedIds?.includes(x.id));
  const address = `${f.address}, ${f.city}, ${f.state} ${f.zip}`;
  return (
    <aside
      className="details-drawer"
      role="dialog"
      aria-label={`Facility details for ${f.name}`}
    >
      <div className="drawer-top">
        <span>FACILITY DETAILS</span>
        <button
          className="icon-btn"
          ref={closeRef}
          onClick={onClose}
          aria-label="Close facility details"
        >
          <X size={20} />
        </button>
      </div>
      <div className="drawer-body">
        <div className="facility-symbol">
          <Building2 size={27} />
        </div>
        <div className="detail-code">
          {f.cims || "CIMS NOT PROVIDED"} <span>PLANT {f.plantNumber}</span>
        </div>
        <h2>{f.name}</h2>
        <p className="detail-subtitle">
          {f.region} <span>·</span> {f.type}
        </p>
        <div className="manager-owner" style={{ borderLeftColor: color }}>
          <span
            className="owner-avatar"
            style={{ background: `${color}18`, color }}
          >
            {INITIALS[f.manager]}
          </span>
          <div>
            <span>ASSIGNED TRANSPORTATION MANAGER</span>
            <strong style={{ color }}>{f.manager}</strong>
            <small>Manager code as listed in the workbook</small>
          </div>
        </div>
        <section className="detail-section">
          <h3>Location</h3>
          <div className="detail-address">
            <MapPin size={18} />
            <p>
              {f.address}
              <br />
              {f.city}, {f.state} {f.zip}
            </p>
          </div>
          <div className="detail-actions">
            <button
              className="outline-button"
              onClick={onLocate}
              disabled={f.latitude === null || f.longitude === null}
            >
              <MapPin size={14} /> Locate on map
            </button>
            <a
              className="outline-button"
              href={`https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(address)}`}
              target="_blank"
              rel="noopener noreferrer"
            >
              Open address <ArrowUpRight size={14} />
            </a>
          </div>
          <button
            className="copy-address"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(address);
                toast.success("Address copied");
              } catch {
                toast.error(
                  "Copy unavailable. Select and copy the address above."
                );
              }
            }}
          >
            <Copy size={12} /> Copy address
          </button>
        </section>
        <section className="detail-section">
          <h3>Facility record</h3>
          <dl className="detail-fields">
            <div>
              <dt>Plant number</dt>
              <dd>{f.plantNumber}</dd>
            </div>
            <div>
              <dt>CIMS code</dt>
              <dd>{f.cims || "Not provided"}</dd>
            </div>
            <div>
              <dt>Facility name</dt>
              <dd>{f.name}</dd>
            </div>
            <div>
              <dt>Facility type</dt>
              <dd>{f.type}</dd>
            </div>
            <div>
              <dt>Transportation manager</dt>
              <dd style={{ color }}>{f.manager}</dd>
            </div>
            <div>
              <dt>Region</dt>
              <dd>{f.region}</dd>
            </div>
            <div>
              <dt>City</dt>
              <dd>{f.city}</dd>
            </div>
            <div>
              <dt>State</dt>
              <dd>{f.state}</dd>
            </div>
            <div>
              <dt>ZIP code</dt>
              <dd>{f.zip}</dd>
            </div>
            <div>
              <dt>Workbook source</dt>
              <dd>Sheet1 · row {f.sourceRow}</dd>
            </div>
          </dl>
        </section>
        <section className="detail-section">
          <h3>Map location quality</h3>
          <div
            className={`accuracy-status ${f.geocodeStatus === "Address match" ? "matched" : "approximate"}`}
          >
            {f.geocodeStatus === "Address match" ? (
              <Check size={15} />
            ) : (
              <AlertTriangle size={15} />
            )}
            {f.geocodeStatus}
          </div>
          <p className="detail-note">
            {f.geocodeStatus === "Address match"
              ? "Street-address match. Census coordinates are interpolated along street ranges, not verified building entrances."
              : "This pin is approximate or unavailable. Confirm the facility address before using the map for routing."}
          </p>
          <dl className="detail-fields">
            <div>
              <dt>Coordinates</dt>
              <dd>
                {f.latitude !== null && f.longitude !== null
                  ? `${f.latitude.toFixed(6)}, ${f.longitude.toFixed(6)}`
                  : "Unavailable"}
              </dd>
            </div>
            <div>
              <dt>Geocode source</dt>
              <dd>{f.geocodeSource || "Not provided"}</dd>
            </div>
            {f.matchedAddress && (
              <div>
                <dt>Matched address</dt>
                <dd>{f.matchedAddress}</dd>
              </div>
            )}
          </dl>
        </section>
        {!!peers.length && (
          <section className="detail-section">
            <h3>Other records at this address</h3>
            <p className="detail-note">
              Separate facilities are preserved even when their address is the
              same.
            </p>
            {peers.map(p => (
              <button
                key={p.id}
                className="peer-facility"
                onClick={() => onSelect(p)}
              >
                <div>
                  <strong>{p.name}</strong>
                  <span>
                    Plant {p.plantNumber} · {p.cims || "No CIMS"} · {p.type}
                  </span>
                  <small style={{ color: COLORS[p.manager] }}>
                    {p.manager}
                  </small>
                </div>
                <ChevronRightIcon />
              </button>
            ))}
          </section>
        )}
        {!!f.notes?.length && (
          <section className="detail-section">
            <h3>Record notes</h3>
            {f.notes.map((note, i) => (
              <p className="record-note" key={i}>
                <AlertTriangle size={13} />
                {note}
              </p>
            ))}
          </section>
        )}
        <div className="source-notice">
          <FileSpreadsheet size={17} />
          <p>
            All original workbook fields are included. Manager first names,
            phone numbers, contacts, and operating hours were not supplied.
          </p>
        </div>
      </div>
    </aside>
  );
}
function ChevronRightIcon() {
  return <ArrowUpRight size={16} />;
}
