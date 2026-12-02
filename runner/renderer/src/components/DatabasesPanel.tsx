import { ChevronRight, LoaderCircle, Plus } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { ConfirmationDialog } from "@/components/Common/ConfirmationDialog";
import {
  InstallValuesFields,
  sizeLabel,
} from "@/components/Data/databaseFields";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";
import { humanReadableDateTime } from "@/utils";
import { ApiError, api, errorMessage } from "../api";
import type {
  DatabasesPayload,
  DatabaseView,
  StatusPayload,
} from "../contracts";

type InstallTarget = { view: DatabaseView; mode: "install" | "update" };

/** One database with its versions; the pack attaches it under a mount. */
type DatabaseGroup = {
  mount: string;
  name: string;
  description: string | null;
  versions: DatabaseView[];
};

function label(view: DatabaseView): string {
  return `${view.database.name} v${view.version}`;
}

/** A version's install command, with its failure and log once it has them. */
function CommandPanel({ view }: { view: DatabaseView }) {
  return (
    <div className="mt-2 grid gap-2">
      <pre className="bg-muted rounded-md p-2 font-mono text-xs whitespace-pre-wrap break-words">
        {view.install_command}
      </pre>
      {view.error && (
        <pre className="text-destructive bg-muted max-h-48 overflow-auto rounded-md p-2 text-xs whitespace-pre-wrap break-words">
          {view.error}
        </pre>
      )}
      {view.installation_log && (
        <pre className="bg-muted max-h-64 overflow-auto rounded-md p-2 text-xs whitespace-pre-wrap break-words">
          {view.installation_log}
        </pre>
      )}
    </div>
  );
}

/** The per-version command disclosure, inline with the row's actions. */
function CommandToggle({
  open,
  onToggle,
}: {
  open: boolean;
  onToggle: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={open}
      className="text-muted-foreground hover:text-foreground flex items-center gap-1 text-xs"
    >
      <ChevronRight
        className={cn("size-3.5 transition-transform", open && "rotate-90")}
      />
      Command
    </button>
  );
}

/**
 * The tool's databases: what its pack attached, which versions are installed,
 * and the actions to install, update, uninstall or promote one.
 *
 * The bytes are shared by every tool on this machine, so an install or an
 * update changes what the other tools mount too.
 */
export function DatabasesPanel({
  status,
  onChanged,
}: {
  status: StatusPayload;
  onChanged: () => void;
}) {
  const [payload, setPayload] = useState<DatabasesPayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [installTarget, setInstallTarget] = useState<InstallTarget | null>(
    null,
  );
  const [values, setValues] = useState<Record<string, string>>({});
  // Add a pinned version: its label, the command for that snapshot, and the
  // size the portal should expect.
  const [newVersion, setNewVersion] = useState("");
  const [newCommand, setNewCommand] = useState("");
  const [newSize, setNewSize] = useState("");
  const [uninstallTarget, setUninstallTarget] = useState<DatabaseView | null>(
    null,
  );
  // Which rows show their install command; several can stay open at once.
  const [openCommands, setOpenCommands] = useState<Set<string>>(new Set());
  const toggleCommand = (key: string) =>
    setOpenCommands((previous) => {
      const next = new Set(previous);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  // The database store carries the ids of the tools that share a version; the
  // bridge knows their names, which the uninstall dialog shows.
  const [toolNames, setToolNames] = useState<Record<string, string>>({});

  useEffect(() => {
    let live = true;
    void window.cpgRunner
      ?.tools?.()
      .then((entries) => {
        if (!live) return;
        setToolNames(
          Object.fromEntries(
            entries.map((entry) => [
              entry.id,
              `${entry.name} ${entry.version}`,
            ]),
          ),
        );
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);

  const load = useCallback(async () => {
    try {
      setPayload(await api.get<DatabasesPayload>("/data"));
      setError(null);
    } catch (failure) {
      setError(errorMessage(failure));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!status.installing) return;
    const timer = setInterval(() => void load(), 2000);
    return () => clearInterval(timer);
  }, [status.installing, load]);

  const groups = useMemo(() => {
    const grouped = new Map<string, DatabaseGroup>();
    for (const view of payload?.databases ?? []) {
      const key = `${view.mount_name}\u0000${view.database.name}`;
      const group = grouped.get(key) ?? {
        mount: view.mount_name,
        name: view.database.name,
        description: view.database.description,
        versions: [],
      };
      group.versions.push(view);
      grouped.set(key, group);
    }
    return [...grouped.values()];
  }, [payload]);

  async function runInstall(
    view: DatabaseView,
    mode: InstallTarget["mode"],
    supplied: Record<string, string>,
  ) {
    if (busy) return;
    setBusy(view.key);
    try {
      const path = `/data/${encodeURIComponent(view.key)}/${mode}`;
      const pinned = view.database.versioning === "pinned";
      const size = Number.parseInt(newSize, 10);
      const result = await api.post<DatabaseView>(
        path,
        mode === "update"
          ? {
              vars: supplied,
              create_new: true,
              version: pinned ? newVersion.trim() || null : null,
              install_command: pinned ? newCommand.trim() || null : null,
              size_bytes: pinned && Number.isFinite(size) ? size : null,
            }
          : { vars: supplied },
      );
      toast.success(
        mode === "update"
          ? `Installed ${label(result)}`
          : `Installed ${label(view)}`,
      );
      setInstallTarget(null);
      setValues({});
      setNewVersion("");
      await load();
      onChanged();
    } catch (failure) {
      if (
        failure instanceof ApiError &&
        failure.status === 409 &&
        failure.detail === "Installation cancelled"
      ) {
        toast.info("Installation cancelled");
        setInstallTarget(null);
        setValues({});
        await load();
        onChanged();
      } else {
        toast.error(errorMessage(failure));
      }
    } finally {
      setBusy(null);
      setCancelling(false);
    }
  }

  // The install request only returns once the sidecar has stopped, so the
  // button stays busy until the cancellation has actually taken effect.
  async function cancelInstall() {
    if (cancelling) return;
    setCancelling(true);
    try {
      await api.post("/install/cancel");
    } catch (failure) {
      toast.error(errorMessage(failure));
      setCancelling(false);
    }
  }

  async function makeDefault(view: DatabaseView) {
    if (busy) return;
    setBusy(view.key);
    try {
      await api.post(`/data/${encodeURIComponent(view.key)}/default`);
      toast.success(`${label(view)} is now the default`);
      await load();
      onChanged();
    } catch (failure) {
      toast.error(errorMessage(failure));
    } finally {
      setBusy(null);
    }
  }

  async function uninstall(view: DatabaseView) {
    if (busy) return;
    setBusy(view.key);
    try {
      setPayload(
        await api.delete<DatabasesPayload>(
          `/data/${encodeURIComponent(view.key)}`,
        ),
      );
      toast.success(
        view.shared_with?.length
          ? `Uninstalled ${label(view)} for every tool`
          : `Uninstalled ${label(view)}`,
      );
      setUninstallTarget(null);
      onChanged();
    } catch (failure) {
      toast.error(errorMessage(failure));
    } finally {
      setBusy(null);
    }
  }

  const sharedWith = uninstallTarget?.shared_with ?? [];
  const targetLabel = uninstallTarget ? label(uninstallTarget) : "database";
  const rollingSnapshot =
    !!uninstallTarget?.local &&
    uninstallTarget.database.versioning === "rolling";

  return (
    <div id="databases-panel" className="grid gap-3">
      <p className="text-muted-foreground text-sm">
        Database versions come from the tool&apos;s pack. Attach or add versions
        on the portal, then update the tool here.
      </p>
      {error && <p className="text-destructive text-sm">{error}</p>}
      {!error && payload === null && (
        <p className="text-muted-foreground text-sm">Loading databases…</p>
      )}
      {!error && payload !== null && groups.length === 0 && (
        <p className="text-muted-foreground text-sm">
          This tool has no databases.
        </p>
      )}
      {groups.length > 0 && (
        <div className="grid gap-4">
          {groups.map((group) => {
            const installed = group.versions.filter(
              (view) => view.status === "installed",
            );
            const available = group.versions.filter(
              (view) => view.status !== "installed",
            );
            const required = group.versions.some((view) => view.required);
            // The install command fetches current data, so every version
            // here is the date this machine installed it.
            const rolling = group.versions.every(
              (view) => view.database.versioning === "rolling",
            );
            // The sidecar runs one install at a time.
            const blocked = busy !== null || status.installing;
            // Adding a version is a database action, not a per-version one:
            // it builds from the mounted default, else the first installed
            // version, else the first pack version (a pinned database always
            // has one). A rolling database with nothing installed updates
            // from its pack prompt, which is the "fetch current data" action.
            const rollingPrompt = rolling ? available[0] : undefined;
            const updateView =
              installed.find((view) => view.is_default) ??
              installed[0] ??
              rollingPrompt ??
              available[0];
            // Both header actions build a new version: Add version for a
            // pinned database, Update to latest for a rolling one.
            const updateMode = "update";
            return (
              <div
                key={`${group.mount}-${group.name}`}
                className="rounded-lg border"
              >
                <div className="flex items-start justify-between gap-3 border-b px-3 py-2">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-baseline gap-2">
                      <h3 className="text-sm font-semibold">{group.name}</h3>
                      <span className="text-muted-foreground text-xs">
                        {group.versions.length} version
                        {group.versions.length === 1 ? "" : "s"}
                      </span>
                    </div>
                    {group.description && (
                      <p className="text-muted-foreground mt-1 text-xs">
                        {group.description}
                      </p>
                    )}
                    {installed.length === 0 && required && (
                      <p className="text-destructive mt-1 text-xs">
                        This database is required by the tool, so you must
                        install at least one version before the tool can run.
                      </p>
                    )}
                  </div>
                  {updateView && (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      className="shrink-0"
                      disabled={blocked}
                      onClick={() => {
                        setInstallTarget({ view: updateView, mode: updateMode });
                        setValues({});
                        setNewVersion("");
                        setNewCommand(updateView.install_command);
                        setNewSize(
                          updateView.size_bytes
                            ? String(updateView.size_bytes)
                            : "",
                        );
                      }}
                    >
                      {rolling ? (
                        "Update to latest"
                      ) : (
                        <>
                          <Plus />
                          Add version
                        </>
                      )}
                    </Button>
                  )}
                </div>

                {installed.length > 0 && (
                  <div className="px-3 py-3">
                    <p className="text-muted-foreground mb-2 text-[11px] font-medium tracking-wide uppercase">
                      Installed · {installed.length}
                    </p>
                    <div className="grid gap-2">
                      {installed.map((view) => {
                        const size = sizeLabel(view);
                        const installing =
                          busy === view.key || view.status === "installing";
                        const meta = [
                          size,
                          view.installed_at
                            ? `installed ${humanReadableDateTime(view.installed_at)}`
                            : null,
                        ]
                          .filter(Boolean)
                          .join(" · ");
                        return (
                          <div
                            key={view.key}
                            className="border-emerald-600/25 bg-emerald-500/5 rounded-md border px-3 py-2 text-sm"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex min-w-0 flex-wrap items-center gap-2">
                                <input
                                  type="radio"
                                  className="accent-emerald-600 size-3.5"
                                  name={`default-${group.mount}-${group.name}`}
                                  checked={view.is_default}
                                  disabled={blocked}
                                  title="The version runs mount"
                                  aria-label={`Use v${view.version} for runs`}
                                  onChange={() => void makeDefault(view)}
                                />
                                <span className="font-medium">
                                  v{view.version}
                                </span>
                                {meta && (
                                  <span className="text-muted-foreground text-xs">
                                    {meta}
                                  </span>
                                )}
                              </div>
                              <div className="flex items-center gap-3">
                                <CommandToggle
                                  open={openCommands.has(view.key)}
                                  onToggle={() => toggleCommand(view.key)}
                                />
                                {installing ? (
                                  <span className="flex items-center gap-2">
                                    <span className="text-muted-foreground flex items-center gap-1 text-xs">
                                      <LoaderCircle className="size-3.5 animate-spin" />
                                      Installing
                                    </span>
                                    {busy === view.key && (
                                      <Button
                                        type="button"
                                        size="sm"
                                        variant="outline"
                                        disabled={cancelling}
                                        onClick={() => void cancelInstall()}
                                      >
                                        {cancelling
                                          ? "Cancelling…"
                                          : "Cancel"}
                                      </Button>
                                    )}
                                  </span>
                                ) : (
                                  <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    className="text-destructive border-destructive/40 hover:bg-destructive/10 hover:text-destructive"
                                    disabled={blocked}
                                    onClick={() => setUninstallTarget(view)}
                                  >
                                    {view.local &&
                                    view.database.versioning === "rolling"
                                      ? "Uninstall and delete"
                                      : "Uninstall"}
                                  </Button>
                                )}
                              </div>
                            </div>
                            {openCommands.has(view.key) && (
                              <CommandPanel view={view} />
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}

                {!rolling && available.length > 0 && (
                  <div className="border-t px-3 py-3">
                    <p className="text-muted-foreground mb-2 text-[11px] font-medium tracking-wide uppercase">
                      Available database versions · {available.length}
                    </p>
                    <div className="grid gap-2">
                      {available.map((view) => {
                        const size = sizeLabel(view);
                        // A tool install runs each required database's
                        // default version after the environment, so a required
                        // default still missing is part of the install.
                        const installing =
                          busy === view.key ||
                          view.status === "installing" ||
                          (status.installing &&
                            view.required &&
                            view.is_default &&
                            view.status === "uninstalled");
                        return (
                          <div
                            key={view.key}
                            className="rounded-md border px-3 py-2 text-sm"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex min-w-0 flex-wrap items-center gap-2">
                                <span
                                  aria-hidden="true"
                                  className="border-muted-foreground/40 size-3.5 shrink-0 rounded-full border"
                                />
                                <span className="font-medium">
                                  v{view.version}
                                </span>
                                {size && (
                                  <span className="text-muted-foreground text-xs">
                                    {size}
                                  </span>
                                )}
                              </div>
                              <div className="flex items-center gap-3">
                                <CommandToggle
                                  open={openCommands.has(view.key)}
                                  onToggle={() => toggleCommand(view.key)}
                                />
                                {installing ? (
                                  <span className="flex items-center gap-2">
                                    <span className="text-muted-foreground flex items-center gap-1 text-xs">
                                      <LoaderCircle className="size-3.5 animate-spin" />
                                      Installing
                                    </span>
                                    {busy === view.key && (
                                      <Button
                                        type="button"
                                        size="sm"
                                        variant="outline"
                                        disabled={cancelling}
                                        onClick={() => void cancelInstall()}
                                      >
                                        {cancelling
                                          ? "Cancelling…"
                                          : "Cancel"}
                                      </Button>
                                    )}
                                  </span>
                                ) : (
                                  <Button
                                    type="button"
                                    size="sm"
                                    disabled={blocked}
                                    onClick={() => {
                                      setInstallTarget({
                                        view,
                                        mode: "install",
                                      });
                                      setValues({});
                                    }}
                                  >
                                    {view.status === "failed"
                                      ? "Retry"
                                      : "Install"}
                                  </Button>
                                )}
                              </div>
                            </div>
                            {openCommands.has(view.key) && (
                              <CommandPanel view={view} />
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      <Dialog
        open={installTarget !== null}
        onOpenChange={(open) => {
          if (!open) {
            setInstallTarget(null);
            setValues({});
            setNewVersion("");
            setNewCommand("");
            setNewSize("");
          }
        }}
      >
        <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>
              {installTarget?.mode === "install"
                ? `Install ${
                    installTarget ? label(installTarget.view) : "database"
                  }`
                : installTarget?.view.database.versioning === "rolling"
                  ? `Update ${installTarget?.view.database.name ?? ""} to latest`
                  : `Add a version of ${installTarget?.view.database.name ?? ""}`}
            </DialogTitle>
            <DialogDescription>
              {installTarget?.view.database.versioning === "rolling"
                ? installTarget.mode === "update"
                  ? "Fetches today's data and installs it as a new version dated at install time; the earlier version keeps its bytes."
                  : "Fetches today's data on this computer and dates it at install time; every tool that uses this database shares the result."
                : installTarget?.mode === "update"
                  ? "Give the upstream version and the command for that snapshot, usually a new tarball URL. Runs switch to it as soon as it finishes installing."
                  : "Runs this database's install command on this computer. The installed bytes are shared by every tool that uses this version."}
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-4">
            {installTarget?.mode === "update" &&
              installTarget.view.database.versioning === "pinned" && (
                <>
                  <div>
                    <Label htmlFor="new-database-version">Version *</Label>
                    <Input
                      id="new-database-version"
                      className="mt-2"
                      value={newVersion}
                      onChange={(event) => setNewVersion(event.target.value)}
                      placeholder="e.g. 20260626"
                    />
                  </div>
                  <div>
                    <Label htmlFor="new-database-command">
                      Install command
                    </Label>
                    <textarea
                      id="new-database-command"
                      className="border-input focus-visible:border-ring focus-visible:ring-ring/50 mt-2 min-h-24 w-full rounded-md border bg-transparent px-3 py-2 font-mono text-sm outline-none focus-visible:ring-[3px]"
                      value={newCommand}
                      onChange={(event) => setNewCommand(event.target.value)}
                    />
                    <p className="text-muted-foreground mt-1 text-xs">
                      Prefilled from the database template. Change it here for a
                      version that fetches something else.
                    </p>
                  </div>
                  <div>
                    <Label htmlFor="new-database-size">
                      Expected size in bytes
                    </Label>
                    <Input
                      id="new-database-size"
                      type="number"
                      min={0}
                      className="mt-2"
                      value={newSize}
                      onChange={(event) => setNewSize(event.target.value)}
                      placeholder="Optional"
                    />
                  </div>
                </>
              )}
            <InstallValuesFields
              vars={installTarget?.view.install_vars ?? []}
              values={values}
              onChange={setValues}
              idPrefix={`db-install-${installTarget?.view.key ?? ""}`}
            />
          </div>
          <DialogFooter>
            <Button
              type="button"
              disabled={
                busy !== null ||
                (installTarget?.mode === "update" &&
                  installTarget.view.database.versioning === "pinned" &&
                  (newVersion.trim() === "" || newCommand.trim() === ""))
              }
              onClick={() => {
                if (!installTarget) return;
                void runInstall(installTarget.view, installTarget.mode, values);
              }}
            >
              {busy !== null && <LoaderCircle className="animate-spin" />}
              Install
            </Button>
            <Button
              type="button"
              variant="outline"
              disabled={cancelling}
              onClick={() => {
                if (busy !== null) void cancelInstall();
                else setInstallTarget(null);
              }}
            >
              {cancelling && <LoaderCircle className="animate-spin" />}
              {busy === null
                ? "Cancel"
                : cancelling
                  ? "Cancelling…"
                  : "Cancel install"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <ConfirmationDialog
        open={uninstallTarget !== null}
        onOpenChange={(open) => {
          if (!open) setUninstallTarget(null);
        }}
        title={
          rollingSnapshot
            ? `Uninstall and delete ${targetLabel}?`
            : `Uninstall ${targetLabel}?`
        }
        description={
          rollingSnapshot ? (
            "Deletes this dated snapshot and its bytes. The database will offer a fresh install of current data, not this version again."
          ) : (
            <div className="grid gap-2">
              <p>
                Deletes the installed bytes for every tool that uses this
                version, so all of them need it installed again before they can
                run with it.
              </p>
              {sharedWith.length > 0 && (
                <div>
                  <p className="font-medium">Also used by</p>
                  <ul className="list-disc pl-5">
                    {sharedWith.map((toolId) => (
                      <li key={toolId}>{toolNames[toolId] ?? toolId}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )
        }
        confirmLabel={
          rollingSnapshot
            ? "Uninstall and delete"
            : sharedWith.length > 0
              ? "Uninstall for all"
              : "Uninstall"
        }
        pending={busy !== null}
        onConfirm={() => {
          if (uninstallTarget) void uninstall(uninstallTarget);
        }}
      />
    </div>
  );
}
