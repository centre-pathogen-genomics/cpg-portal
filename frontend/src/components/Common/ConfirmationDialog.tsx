import { LoaderCircle } from "lucide-react"
import type { FormEvent, ReactNode } from "react"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

interface ConfirmationDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  description: ReactNode
  confirmLabel: string
  /** Red by default, which suits a delete; a plain confirm can ask for `default`. */
  confirmVariant?: "default" | "destructive" | "secondary" | "outline" | "ghost"
  pending?: boolean
  onConfirm: () => void
}

export function ConfirmationDialog({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel,
  confirmVariant = "destructive",
  pending = false,
  onConfirm,
}: ConfirmationDialogProps) {
  const submit = (event: FormEvent) => {
    event.preventDefault()
    // A dialog rendered inside another form (e.g. the tool editor) keeps its
    // confirm submit in the React tree: without this, the outer form submits
    // too, so detaching a database would also save the tool.
    event.stopPropagation()
    onConfirm()
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        {/* min-w-0 lets the form shrink inside the dialog grid; long
            unbroken values (emails, domains) wrap instead of overflowing. */}
        <form onSubmit={submit} className="min-w-0">
          <DialogHeader className="wrap-anywhere">
            <DialogTitle>{title}</DialogTitle>
            <DialogDescription asChild>
              <div>{description}</div>
            </DialogDescription>
          </DialogHeader>
          <DialogFooter className="mt-6">
            <Button type="submit" variant={confirmVariant} disabled={pending}>
              {pending && <LoaderCircle className="animate-spin" />}
              {confirmLabel}
            </Button>
            <Button
              type="button"
              variant="outline"
              disabled={pending}
              onClick={() => onOpenChange(false)}
            >
              Close
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
