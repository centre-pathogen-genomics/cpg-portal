import { Label } from "@/components/ui/label"
import type { DatabaseView } from "../contracts"

/** One mount with the installed versions a run may choose between. */
export type RunDatabaseGroup = {
  mount: string
  name: string
  versions: DatabaseView[]
}

/**
 * The version each mount uses for this run.
 *
 * Marked up like the run form's own fields — an uppercase label, its
 * description, and the same native select the enum parameters use — so a
 * database choice reads as one more input of the run. Only mounts with more
 * than one installed version need a choice; the rest mount their default.
 * A choice left alone is not sent, so the default stays the sidecar's call.
 * The host passes it through the run form's ``dataFields`` slot, the same way
 * the portal adds its database choices.
 */
export function RunDatabaseSelect({
  groups,
  selection,
  onChange,
  disabled,
}: {
  groups: RunDatabaseGroup[]
  selection: Record<string, string>
  onChange: (mount: string, key: string) => void
  disabled: boolean
}) {
  return (
    <>
      {groups.map((group) => {
        const chosen =
          group.versions.find((view) => view.key === selection[group.mount]) ??
          group.versions.find((view) => view.is_default) ??
          group.versions[0]
        const required = group.versions.some((view) => view.required)
        const id = `run-data-${group.mount}`
        return (
          <div className="pb-6" key={`${group.mount}-${group.name}`}>
            <Label htmlFor={id}>
              {group.name.toUpperCase()}
              {required && " *"}
            </Label>
            <p className="mb-2 text-sm text-foreground/70">
              {chosen?.database.description ??
                `Mounted read-only at /data/${group.mount}.`}
            </p>
            <select
              id={id}
              disabled={disabled}
              className="h-10 w-full rounded-md border bg-background px-3"
              value={chosen?.key ?? ""}
              onChange={(event) => onChange(group.mount, event.target.value)}
            >
              {group.versions.map((view) => (
                <option key={view.key} value={view.key}>
                  v{view.version}
                  {view.is_default ? " (default)" : ""}
                </option>
              ))}
            </select>
          </div>
        )
      })}
    </>
  )
}
