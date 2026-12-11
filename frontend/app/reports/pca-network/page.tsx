import { DM_Sans, Manrope } from "next/font/google"
import { ReportGuard } from "@/components/ReportGuard"
import { PcaNetworkApp } from "./PcaNetworkApp"

// The Manus original loads DM Sans (body) + Manrope (headings) from Google Fonts.
// next/font self-hosts them at build time — same faces, no CSP change. The
// stylesheet reads them through these two variables (scoped to `.pca-network`).
const dmSans = DM_Sans({ subsets: ["latin"], variable: "--pca-font-body", display: "swap" })
const manrope = Manrope({ subsets: ["latin"], variable: "--pca-font-heading", display: "swap" })

// Request 2026-12-11: the Manus "PCA Transportation Network" app as the Space
// report "PCA Network" — every view, filter, export and interaction kept.
export default function PcaNetworkPage() {
  return (
    <ReportGuard reportKey="pca-network">
      <PcaNetworkApp fontClassName={`${dmSans.variable} ${manrope.variable}`} />
    </ReportGuard>
  )
}
