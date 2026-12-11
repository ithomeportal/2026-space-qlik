
import type { Filters } from "@/lib/pca-network";

export interface FilterChip {
  label: string;
  remove: () => void;
}

// The removable filter chips under the KPI cards — split out of PcaNetworkApp verbatim.
export function filterChips(
  filters: Filters,
  setFilters: (f: Filters) => void
): FilterChip[] {
  return [
    ...filters.managers.map(m => ({
      label: m,
      remove: () =>
        setFilters({
          ...filters,
          managers: filters.managers.filter(x => x !== m),
        }),
    })),
    ...filters.regions.map(r => ({
      label: r,
      remove: () =>
        setFilters({
          ...filters,
          regions: filters.regions.filter(x => x !== r),
        }),
    })),
    ...(filters.state
      ? [
          {
            label: filters.state,
            remove: () => setFilters({ ...filters, state: "" }),
          },
        ]
      : []),
    ...(filters.type
      ? [
          {
            label: filters.type,
            remove: () => setFilters({ ...filters, type: "" }),
          },
        ]
      : []),
    ...(filters.quality
      ? [
          {
            label:
              filters.quality === "needs-review"
                ? "Locations to review"
                : filters.quality,
            remove: () => setFilters({ ...filters, quality: "" }),
          },
        ]
      : []),
    ...(filters.search
      ? [
          {
            label: `Search: ${filters.search}`,
            remove: () => setFilters({ ...filters, search: "" }),
          },
        ]
      : []),
  ];
}
