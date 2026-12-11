"use client";

import type { MouseEvent } from "react";
import { toast } from "sonner";
import { WORKBOOK_URL } from "@/lib/pca-network";

const WORKBOOK_NAME = "PCA_Transportation_Network.xlsx";

/**
 * The Manus original linked a STATIC file (`<a href download>`). In Space the
 * workbook sits behind the report gate and the proxy, so a plain link would save
 * an expired-session 401 / a 503 body as a file named "workbook" with no error
 * shown. The anchor (and its styling) stays; the click fetches, checks the
 * status, then saves the blob — or says why it could not.
 */
export async function downloadWorkbook(event: MouseEvent<HTMLAnchorElement>) {
  event.preventDefault();
  try {
    const res = await fetch(WORKBOOK_URL);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = WORKBOOK_NAME;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) {
    console.warn("[pca-network] workbook download failed", error);
    toast.error(
      "The Excel workbook could not be downloaded. Please retry — if it persists, sign in again."
    );
  }
}
