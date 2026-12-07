"use client"

import { useState } from "react"
import { Loader2, Plus, Trash2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import {
  fmtUsd,
  useAddAdjustment,
  useDeleteAdjustment,
  weekLabel,
  type AdjustmentItem,
} from "@/lib/collections-settlement-forecast-api"

// Manual Adjustments / Other Cash In-Out (request 2026-12-07): itemised lines
// (amount + description) that sum into the cell. Hover lists them; a click
// opens the editor. Read-only users get the server's 403 as a toast.

interface Props {
  weekStart: string
  weekEnd: string
  direction: "in" | "out"
  total: number | null
  items: AdjustmentItem[]
  editable: boolean
}

const hoverText = (items: AdjustmentItem[]) =>
  items.length
    ? items.map((i) => `${fmtUsd(i.amount)} — ${i.description} (${i.created_by})`).join("\n")
    : "No manual adjustments — click to add"

function AddForm({ onAdd, pending }: { onAdd: (amount: number, description: string) => void; pending: boolean }) {
  const [amount, setAmount] = useState("")
  const [description, setDescription] = useState("")
  const value = Number(amount)
  const valid = amount.trim() !== "" && Number.isFinite(value) && Math.round(value * 100) !== 0
    && description.trim().length > 0 && description.length <= 500
  const submit = () => {
    if (!valid) return
    onAdd(Math.round(value * 100) / 100, description.trim())
    setAmount("")
    setDescription("")
  }
  return (
    <div className="space-y-2 border-t border-[#E5E7EB] pt-3">
      <div className="flex gap-2">
        <Input type="number" step="0.01" inputMode="decimal" placeholder="Amount (USD)" value={amount}
          onChange={(e) => setAmount(e.target.value)} className="w-36" aria-label="Amount" />
        <Input placeholder="Description (source / reason)" value={description} maxLength={500}
          onChange={(e) => setDescription(e.target.value)} aria-label="Description"
          onKeyDown={(e) => { if (e.key === "Enter") submit() }} />
      </div>
      <Button size="sm" onClick={submit} disabled={!valid || pending}>
        {pending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />}
        Add line
      </Button>
    </div>
  )
}

export function AdjustmentCell({ weekStart, weekEnd, direction, total, items, editable }: Props) {
  const [open, setOpen] = useState(false)
  const add = useAddAdjustment()
  const remove = useDeleteAdjustment()
  const label = direction === "in" ? "Other Cash In" : "Other Cash Out"
  return (
    <>
      <button type="button" title={hoverText(items)} disabled={!editable && !items.length}
        onClick={() => setOpen(true)}
        className={`w-full text-right tabular-nums underline-offset-2 hover:underline ${items.length ? "text-[#1B3A5C]" : "text-[#9CA3AF]"}`}>
        {items.length ? fmtUsd(total) : total === null ? "—" : "+"}
      </button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{label} — {weekLabel(weekStart, weekEnd)}</DialogTitle>
          </DialogHeader>
          {items.length === 0 && <p className="text-xs text-[#6B7280]">No lines yet.</p>}
          <ul className="space-y-1.5">
            {items.map((i) => (
              <li key={i.id} className="flex items-start justify-between gap-2 text-xs">
                <div className="min-w-0">
                  <div className="font-medium tabular-nums">{fmtUsd(i.amount)}</div>
                  <div className="break-words text-[#4B5563]">{i.description}</div>
                  <div className="text-[10px] text-[#9CA3AF]">{i.created_by}</div>
                </div>
                {editable && (
                  <Button variant="ghost" size="icon-sm" aria-label="Remove line"
                    disabled={remove.isPending} onClick={() => remove.mutate(i.id)}>
                    <Trash2 className="h-3.5 w-3.5 text-[#B91C1C]" />
                  </Button>
                )}
              </li>
            ))}
          </ul>
          <div className="text-xs font-semibold">Total: {fmtUsd(total)}</div>
          {editable && (
            <AddForm pending={add.isPending}
              onAdd={(amount, description) => add.mutate({ week_start: weekStart, direction, amount, description })} />
          )}
        </DialogContent>
      </Dialog>
    </>
  )
}
