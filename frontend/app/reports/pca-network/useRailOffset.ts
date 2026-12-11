"use client"

import { useEffect, type RefObject } from "react"

/**
 * The Manus original owned the whole viewport, so its expanded map and its data
 * dialog were `position: fixed` with the filter rail's width hard-coded as their
 * left inset (246 px) — they cover the page but leave the filters usable.
 *
 * Inside Space the report sits to the right of the Favorites rail, whose width
 * changes when it folds. This publishes the filter rail's live right edge as
 * `--pca-rail-right` on the report root so the stylesheet keeps the original
 * behaviour wherever the rail actually is. Observing the ROOT catches the
 * Favorites fold (the root's width changes); `resize` catches the viewport.
 */
export function useRailOffset(rootRef: RefObject<HTMLDivElement | null>) {
  useEffect(() => {
    const root = rootRef.current
    if (!root) return
    const update = () => {
      const rail = root.querySelector<HTMLElement>(".filters-panel")
      const right = rail ? rail.getBoundingClientRect().right : root.getBoundingClientRect().left
      root.style.setProperty("--pca-rail-right", `${Math.max(0, Math.round(right))}px`)
    }
    update()
    const observer = new ResizeObserver(update)
    observer.observe(root)
    window.addEventListener("resize", update)
    return () => {
      observer.disconnect()
      window.removeEventListener("resize", update)
    }
  }, [rootRef])
}
