import React from "react";
// Ported 1:1 from the Manus build (components/network/Directory.test.tsx), 2026-12-11.
import { describe, expect, it } from "./expect";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import Directory from "../../app/reports/pca-network/Directory";
import { EMPTY_FILTERS, filterFacilities, type Facility } from "../../lib/pca-network";

const facilities: Facility[] = JSON.parse(
  readFileSync(
    resolve(__dirname, "../../../backend/app/data/pca_network/facilities.json"),
    "utf8"
  )
);

function renderDirectory(data: Facility[], search = "") {
  return renderToStaticMarkup(
    <Directory
      facilities={data}
      onSelect={() => {}}
      onExport={() => {}}
      search={search}
      onSearchChange={() => {}}
    />
  );
}

describe("Facility directory defaults", () => {
  it("shows all 98 facilities initially rather than only 20", () => {
    const html = renderDirectory(facilities);
    expect(html.match(/<tr>/g)).toHaveLength(99); // One header and 98 facility rows.
    expect(html).toContain('value="all" selected=""');
    expect(html).toContain("Showing 1–98 of 98");
  });

  it("shows every facility matching the active filter by default", () => {
    const filtered = facilities.filter(f => f.manager === "HULSE");
    const html = renderDirectory(filtered);
    expect(html.match(/<tr>/g)).toHaveLength(36);
    expect(html).toContain("Showing 1–35 of 35");
  });

  it("places an accessible all-column search before the grouping tabs", () => {
    const html = renderDirectory(facilities);
    expect(html).toContain('aria-label="Search all directory columns"');
    expect(html).toContain('for="directory-search"');
    expect(html).toContain('aria-describedby="directory-search-help"');
    expect(html.indexOf('id="directory-search"')).toBeLessThan(
      html.indexOf('role="tablist"')
    );
    expect(html).not.toContain('aria-label="Clear directory search"');
  });

  it("displays the shared query and all matching records", () => {
    const search = "Texas MICHELSEN";
    const filtered = filterFacilities(facilities, { ...EMPTY_FILTERS, search });
    const html = renderDirectory(filtered, search);
    expect(html).toContain('value="Texas MICHELSEN"');
    expect(html).toContain('aria-label="Clear directory search"');
    expect(html.match(/<tr>/g)).toHaveLength(filtered.length + 1);
    expect(html).toContain(
      `Showing 1–${filtered.length} of ${filtered.length}`
    );
  });

  it("keeps search and clear available when nothing matches", () => {
    const html = renderDirectory([], "no-such-facility");
    expect(html).toContain("No matching facilities");
    expect(html).toContain('aria-label="Clear directory search"');
    expect(html).toContain('value="no-such-facility"');
  });
});
