"use client";

import { useEffect, useRef } from "react";
import { X, FileSpreadsheet, MapPin, Info, Download } from "lucide-react";
import { Metadata, Facility, REGIONS, WORKBOOK_URL } from "@/lib/pca-network";
import { downloadWorkbook } from "./workbookDownload";

interface Props {
  metadata: Metadata | null;
  all: Facility[];
  onClose: () => void;
}

export default function DataNotes({ metadata, all, onClose }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  const zipDiscrepancies = all.filter(f =>
    f.notes.some(n => n.startsWith("Source ZIP"))
  );
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    ref.current?.focus();
    const listener = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if (e.key === "Tab") {
        const items = ref.current?.querySelectorAll<HTMLElement>(
          'button, a[href], select, input, [tabindex="0"]'
        );
        if (!items?.length) return;
        const first = items[0],
          last = items[items.length - 1];
        if (
          e.shiftKey &&
          (document.activeElement === first ||
            document.activeElement === ref.current)
        ) {
          e.preventDefault();
          last.focus();
        }
        if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener("keydown", listener);
    return () => {
      document.removeEventListener("keydown", listener);
      previous?.focus();
    };
  }, [onClose]);

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="data-modal"
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby="data-notes-title"
        tabIndex={-1}
        onClick={e => e.stopPropagation()}
      >
        <div className="modal-heading">
          <div>
            <span className="eyebrow">WORKBOOK SNAPSHOT</span>
            <h2 id="data-notes-title">Data & region definitions</h2>
          </div>
          <button
            className="icon-btn"
            onClick={onClose}
            aria-label="Close data notes"
          >
            <X size={20} />
          </button>
        </div>
        <div className="modal-content">
          <section>
            <h3>
              <FileSpreadsheet size={17} /> Your source data
            </h3>
            <p>
              {metadata?.sourceFilename ||
                "PCAPlantlocationsandtransportationmanagersmap.xlsx"}{" "}
              · Sheet1 · {all.length} facility records.
            </p>
            <p>
              All nine supplied fields are preserved. Manager identifiers are
              shown exactly as provided: MICHELSEN, HULSE, GALAT, and KLOBUCAR.
              The workbook contains no manager first names, email addresses,
              phone numbers, operating hours, or facility capacities.
            </p>
            <p>
              Repeated plant numbers are not unique facility identifiers.
              Records sharing an address remain separate and can be selected
              individually by zooming into a numbered map pin or using the
              directory. ZIP codes are stored as five characters to preserve
              leading zeros.
            </p>
            <div className="data-facts">
              <span>
                <b>{new Set(all.map(f => f.siteKey)).size}</b> distinct
                addresses
              </span>
              <span>
                <b>{all.filter(f => !f.cims).length}</b> missing CIMS codes
              </span>
              <span>
                <b>
                  {all.filter(f => f.geocodeStatus !== "Address match").length}
                </b>{" "}
                locations to review
              </span>
            </div>
          </section>
          <section>
            <h3>
              <MapPin size={17} /> Six operating regions
            </h3>
            <p>
              These are the dashboard&apos;s geographic defaults, not territories
              supplied in the workbook. Manager assignments never change based
              on region. Texas is always separate. The lists below document
              every state&apos;s assignment; Alaska and Hawaii are grouped with West
              Coast, and Oklahoma with Southeast.
            </p>
            <div className="region-definitions">
              {REGIONS.map(r => (
                <div key={r}>
                  <strong>{r}</strong>
                  <span>
                    {metadata?.regionStates?.[r]?.join(" · ") ||
                      Array.from(
                        new Set(
                          all.filter(f => f.region === r).map(f => f.state)
                        )
                      )
                        .sort()
                        .join(" · ")}
                  </span>
                  <b>{all.filter(f => f.region === r).length} facilities</b>
                </div>
              ))}
            </div>
            <p className="muted">
              The map initially shows the contiguous United States. This
              workbook has no facilities in Alaska or Hawaii.
            </p>
          </section>
          <section>
            <h3>
              <Info size={17} /> Coordinate accuracy
            </h3>
            <p>
              <strong>Address match:</strong> US Census geocoding matches the
              street address and calculates a point along a street address
              range. It is not a verified rooftop, loading dock, or truck
              entrance.
            </p>
            <p>
              <strong>Approximate ZIP:</strong> when a street address could not
              be matched, the pin uses a ZIP-area reference point. These records
              are visibly marked and can be isolated with the location-accuracy
              filter. Unmapped records remain in the directory.
            </p>
            <p>
              The facility address and city remain as supplied, even if the
              facility name uses a nearby city&apos;s name or the geocoder
              standardizes an address differently. This is an assignment
              directory, not a route-planning tool.
            </p>
            <div className="source-links">
              <a
                href="https://geocoding.geo.census.gov/geocoder/Geocoding_Services_API.html"
                target="_blank"
                rel="noopener noreferrer"
              >
                US Census geocoding documentation ↗
              </a>
              <a
                href="https://leafletjs.com/examples/choropleth/"
                target="_blank"
                rel="noopener noreferrer"
              >
                US state boundary source ↗
              </a>
              <a
                href="https://www.zippopotam.us/"
                target="_blank"
                rel="noopener noreferrer"
              >
                ZIP reference coordinates ↗
              </a>
            </div>
          </section>
          {zipDiscrepancies.length > 0 && (
            <section>
              <h3>Source ZIP discrepancies</h3>
              {zipDiscrepancies.map(f => (
                <p key={f.id}>
                  <strong>
                    {f.name} · {f.cims || f.plantNumber}:
                  </strong>{" "}
                  {f.notes.find(n => n.startsWith("Source ZIP"))}
                </p>
              ))}
            </section>
          )}
          <section>
            <h3>Exports & maintenance</h3>
            <p>
              CSV exports include only the facilities matching your current
              filters, with all source and derived fields. The Excel workbook
              includes the entire network, separate lists by manager and region,
              summary sheets, and data notes. Open CSV files through Excel&apos;s
              import feature and set ZIP to Text to preserve leading zeros.
            </p>
            <p>
              This is a snapshot of the uploaded workbook, not a live feed.
              Changing filters never changes transportation-manager assignments
              or the underlying source data.
            </p>
            <a
              className="primary-button"
              href={WORKBOOK_URL}
              download
              onClick={e => void downloadWorkbook(e)}
            >
              <Download size={15} /> Download complete Excel workbook
            </a>
          </section>
        </div>
      </div>
    </div>
  );
}
