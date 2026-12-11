"use client";

import { Building2, MapPin, Network, Users } from "lucide-react";
import { COLORS, MANAGERS, type Facility } from "@/lib/pca-network";

// The four KPI cards of the Manus page, split out of PcaNetworkApp verbatim.
export default function StatsStrip({
  visible,
  all,
  active,
}: {
  visible: Facility[];
  all: Facility[];
  active: boolean;
}) {
  const managers = new Set(visible.map(f => f.manager)).size;
  const regions = new Set(visible.map(f => f.region)).size;
  const sites = new Set(visible.map(f => f.siteKey)).size;
  return (
    <div className="stats-strip">
      <div className="stat-card">
        <span className="stat-icon">
          <Building2 size={20} />
        </span>
        <div>
          <span>Facilities in view</span>
          <strong>
            {visible.length}
            <small>/ {all.length}</small>
          </strong>
          <p>
            {active ? "Filtered network" : "Across the United States"}
          </p>
        </div>
      </div>
      <div className="stat-card">
        <span className="stat-icon">
          <Users size={20} />
        </span>
        <div>
          <span>Transportation managers</span>
          <strong>{managers}</strong>
          <div className="stat-manager-dots">
            {MANAGERS.map(m => (
              <i
                key={m}
                title={`${m}: ${visible.filter(f => f.manager === m).length}`}
                style={{
                  background: COLORS[m],
                  opacity: visible.some(f => f.manager === m)
                    ? 1
                    : 0.18,
                }}
              />
            ))}
            <small>Clear, color-coded ownership</small>
          </div>
        </div>
      </div>
      <div className="stat-card">
        <span className="stat-icon">
          <MapPin size={20} />
        </span>
        <div>
          <span>Operating regions</span>
          <strong>{regions}</strong>
          <p>Texas tracked separately</p>
        </div>
      </div>
      <div className="stat-card">
        <span className="stat-icon">
          <Network size={20} />
        </span>
        <div>
          <span>Distinct locations</span>
          <strong>{sites}</strong>
          <p>{visible.length - sites} shared-address records</p>
        </div>
      </div>
    </div>
  );
}
