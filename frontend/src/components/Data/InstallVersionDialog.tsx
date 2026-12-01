import { LoaderCircle } from "lucide-react"
import { useState } from "react"
import type { InstallVar } from "@/client"
import { InstallValuesFields } from "@/components/Data/databaseFields"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

/**
 * One install prompt for every place a version can be installed: Admin >
 * Databases, the tool editor and the tool's admin panel. The values apply to
 * this install only; blank fields fall back to the worker environment or the
 * stored default.
 */
export default function InstallVersionDialog({
  open,
  onOpenChange,
  title,
  vars,
  pending,
  onInstall,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  vars: InstallVar[]
  pending: boolean
  onInstall: (values: Record<string, string>) => void
}) {
  const [values, setValues] = useState<Record<string, string>>({})

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) setValues({})
        onOpenChange(next)
      }}
    >
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            These values are used only for this install and are not stored in
            the database. Leave a field blank to use the worker environment or
            the stored default.
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-4">
          <InstallValuesFields
            vars={vars}
            values={values}
            onChange={setValues}
            idPrefix="install-version"
          />
        </div>
        <DialogFooter>
          <Button
            type="button"
            disabled={pending}
            onClick={() => onInstall(values)}
          >
            {pending && <LoaderCircle className="animate-spin" />}
            Install
          </Button>
          <Button
            type="button"
            variant="outline"
            onClick={() => onOpenChange(false)}
          >
            Cancel
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
