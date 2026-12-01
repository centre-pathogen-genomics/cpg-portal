import { Plus } from "lucide-react"
import type {
  DatabaseStatus,
  DatabaseVersionPublic,
  InstallVar,
} from "@/client"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { humanReadableFileSize } from "@/lib/format"

export const STATUS_VARIANT: Record<
  DatabaseStatus,
  "default" | "secondary" | "destructive" | "outline"
> = {
  uninstalled: "outline",
  install_queued: "secondary",
  installing: "secondary",
  installed: "default",
  failed: "destructive",
}

export const STATUS_LABEL: Record<DatabaseStatus, string> = {
  uninstalled: "Not installed",
  install_queued: "Queued",
  installing: "Installing",
  installed: "Installed",
  failed: "Failed",
}

export function isBusyStatus(status: DatabaseStatus): boolean {
  return status === "install_queued" || status === "installing"
}

export function sizeLabel(row: {
  installed_size_bytes?: number | null
  size_bytes?: number | null
}): string | null {
  const size = row.installed_size_bytes ?? row.size_bytes
  return size ? humanReadableFileSize(size) : null
}

export function versionLabel(version: DatabaseVersionPublic): string {
  const size = sizeLabel(version)
  return [`v${version.version}`, STATUS_LABEL[version.status], size]
    .filter(Boolean)
    .join(" · ")
}

/** Versions with bytes on disk, newest first (the API order). */
export function installedVersions(
  versions: DatabaseVersionPublic[],
): DatabaseVersionPublic[] {
  return versions.filter((version) => version.status === "installed")
}

/** The version a run would use when the tool does not pin one. */
export function latestInstalledVersion(
  versions: DatabaseVersionPublic[],
): DatabaseVersionPublic | undefined {
  return installedVersions(versions)[0]
}

export function cleanInstallVars(vars: InstallVar[]): InstallVar[] {
  return vars
    .filter((variable) => variable.name.trim())
    .map((variable) => ({
      name: variable.name.trim(),
      description: variable.description?.trim() || null,
      secret: variable.secret ?? false,
      required: variable.required ?? true,
      default: variable.default?.trim() || null,
      clear_default: variable.clear_default ?? false,
    }))
}

export function InstallVarsEditor({
  vars,
  onChange,
}: {
  vars: InstallVar[]
  onChange: (vars: InstallVar[]) => void
}) {
  const update = (index: number, patch: Partial<InstallVar>) =>
    onChange(
      vars.map((variable, current) =>
        current === index ? { ...variable, ...patch } : variable,
      ),
    )

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <Label>Install variables</Label>
          <p className="mt-1 text-xs text-muted-foreground">
            Values are entered at install time. Defaults are stored with the
            database; secret defaults are never returned.
          </p>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() =>
            onChange([
              ...vars,
              {
                name: "",
                description: "",
                secret: true,
                required: true,
                default: null,
                default_set: false,
                clear_default: false,
              },
            ])
          }
        >
          <Plus />
          Add variable
        </Button>
      </div>
      {vars.length === 0 && (
        <p className="text-sm text-muted-foreground">No install variables.</p>
      )}
      {vars.map((variable, index) => (
        <div
          key={index}
          className="grid gap-3 rounded-md border p-3 md:grid-cols-2"
        >
          <div>
            <Label htmlFor={`install-var-name-${index}`}>Name</Label>
            <Input
              id={`install-var-name-${index}`}
              className="mt-1"
              value={variable.name}
              onChange={(event) => update(index, { name: event.target.value })}
              placeholder="MY_API_KEY"
            />
          </div>
          <div>
            <Label htmlFor={`install-var-description-${index}`}>
              Description
            </Label>
            <Input
              id={`install-var-description-${index}`}
              className="mt-1"
              value={variable.description ?? ""}
              onChange={(event) =>
                update(index, { description: event.target.value })
              }
            />
          </div>
          <div className="flex flex-wrap items-center gap-4">
            <div className="flex items-center gap-2">
              <Checkbox
                id={`install-var-secret-${index}`}
                checked={variable.secret ?? false}
                onCheckedChange={(checked) =>
                  update(index, { secret: checked === true })
                }
              />
              <Label htmlFor={`install-var-secret-${index}`}>Secret</Label>
            </div>
            <div className="flex items-center gap-2">
              <Checkbox
                id={`install-var-required-${index}`}
                checked={variable.required ?? false}
                onCheckedChange={(checked) =>
                  update(index, { required: checked === true })
                }
              />
              <Label htmlFor={`install-var-required-${index}`}>Required</Label>
            </div>
          </div>
          <div>
            <Label htmlFor={`install-var-default-${index}`}>Default</Label>
            <Input
              id={`install-var-default-${index}`}
              className="mt-1"
              value={variable.default ?? ""}
              onChange={(event) => {
                const next = event.target.value
                update(index, {
                  default: next,
                  default_set: false,
                  clear_default: Boolean(variable.secret && !next),
                })
              }}
              placeholder={
                variable.secret && variable.default_set
                  ? "Stored default is hidden"
                  : variable.secret
                    ? "Optional internal default"
                    : "Optional"
              }
            />
            {variable.secret &&
              variable.default_set &&
              !variable.clear_default && (
                <p className="mt-1 text-xs text-muted-foreground">
                  A default is stored internally and never returned by the API.
                </p>
              )}
            {variable.secret &&
              variable.default_set &&
              !variable.clear_default && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="mt-2"
                  onClick={() =>
                    update(index, {
                      default: "",
                      default_set: false,
                      clear_default: true,
                    })
                  }
                >
                  Clear stored default
                </Button>
              )}
          </div>
          <div className="md:col-span-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() =>
                onChange(vars.filter((_, current) => current !== index))
              }
            >
              Remove
            </Button>
          </div>
        </div>
      ))}
    </div>
  )
}

export function InstallValuesFields({
  vars,
  values,
  onChange,
  idPrefix,
}: {
  vars: InstallVar[]
  values: Record<string, string>
  onChange: (values: Record<string, string>) => void
  idPrefix: string
}) {
  if (vars.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        No install-time values are needed.
      </p>
    )
  }
  return (
    <>
      {vars.map((installVar) => (
        <div key={installVar.name}>
          <Label htmlFor={`${idPrefix}-${installVar.name}`}>
            {installVar.name}
            {installVar.required && " *"}
          </Label>
          {installVar.description && (
            <p className="mt-1 text-xs text-muted-foreground">
              {installVar.description}
            </p>
          )}
          <Input
            id={`${idPrefix}-${installVar.name}`}
            className="mt-2"
            type={installVar.secret ? "password" : "text"}
            value={values[installVar.name] ?? ""}
            placeholder={
              installVar.secret
                ? installVar.default_set
                  ? "Stored default"
                  : "Worker environment value"
                : (installVar.default ?? "")
            }
            onChange={(event) =>
              onChange({
                ...values,
                [installVar.name]: event.target.value,
              })
            }
            autoComplete="off"
          />
          {installVar.secret && installVar.default_set && (
            <p className="mt-1 text-xs text-muted-foreground">
              Leave blank to use the stored default or worker environment.
            </p>
          )}
        </div>
      ))}
    </>
  )
}
