import type { ReactNode } from "react"

export function Panel({ title, hint, children }: { title?: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <section className="min-w-0 rounded-xl border border-[#E5E7EB] bg-white p-4 shadow-sm">
      {title && <h2 className="text-sm font-semibold text-[#1B3A5C]">{title}</h2>}
      {hint && <p className="mb-3 mt-0.5 max-w-4xl text-xs leading-5 text-[#6B7280]">{hint}</p>}
      {children}
    </section>
  )
}

export const TH = "border-b border-[#E5E7EB] px-3 py-2 text-xs font-semibold text-[#6B7280]"
export const TD = "border-b border-[#F3F4F6] px-3 py-2 align-top"
