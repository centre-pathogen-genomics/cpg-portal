import {
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { MultiSelect } from "@/components/ui/multi-select";
import {
  type FilePublic,
  FilesService,
  type FileTypeEnum,
  type Param,
  type RunPublic,
  type ToolDatabasePublic,
  type ToolStatus,
} from "../../client";
import {
  createRunMutation,
  readToolDatabasesOptions,
} from "../../client/@tanstack/react-query.gen";
import useAuth from "../../hooks/useAuth";
import useCustomToast from "../../hooks/useCustomToast";
import type { FileUnit } from "../../lib/run-params";
import { handleError } from "../../utils";
import TagInput from "../Common/TagInput";
import FileUploadButton from "../Files/UploadFileButtonWithProgress";
import EmailOnFinished from "./EmailOnFinished";
import ToolRunForm, { type LocalFilePickerProps } from "./ToolRunForm";

interface FileParamProps {
  param: Param;
  data: FilePublic[];
  isLoading: boolean;
  values: string[];
  updateValues: (update: (values: string[]) => string[]) => void;
  setIsLoading: (loading: boolean) => void;
  /** An upload from this picker is in flight. */
  uploading: boolean;
  disabled: boolean;
}

const FileParam = ({
  param,
  data,
  isLoading,
  values,
  updateValues,
  setIsLoading,
  uploading,
  disabled,
}: FileParamProps) => {
  const fileLabel = (file: FilePublic) =>
    `${file.name} (${file.file_type}${
      file.is_group ? `, group of ${file.children?.length ?? 0}` : ""
    })`;

  return (
    <div className="flex flex-col gap-2">
      <MultiSelect
        id={param.name}
        single={!param.multiple}
        options={data.map((file) => ({
          label: fileLabel(file),
          value: file.id,
          // A group stands for the files it holds, a pair for one unit.
          unitCount: file.is_group ? (file.children?.length ?? 1) : 1,
        }))}
        value={values}
        onValueChange={(nextValues) => updateValues(() => nextValues)}
        placeholder={
          param.multiple
            ? "Click here to choose multiple files"
            : "Click here to choose a file"
        }
        searchPlaceholder="Search files..."
        emptyMessage="No matching files found."
        disabled={disabled}
        loading={isLoading}
        aria-label={`Select files for ${param.name}`}
      />
      {/* Uploading disables the form, but the uploader has to stay mounted to
          show its progress rows. */}
      {(!disabled || uploading) && (
        <FileUploadButton
          onComplete={(file) =>
            updateValues((currentValues) =>
              param.multiple
                ? Array.from(new Set([...currentValues, file.id]))
                : [file.id],
            )
          }
          onStart={() => setIsLoading(true)}
          onEnd={() => setIsLoading(false)}
        />
      )}
    </div>
  );
};

interface RunToolFormProps {
  toolId: string;
  params: Param[];
  onSuccess?: (run: RunPublic) => void;
  isDisabled?: boolean;
  /** The tool version's install state, for the one status banner. */
  status?: ToolStatus;
  minCpus?: number | null;
  maxCpus?: number | null;
  defaultCpus?: number | null;
  /**
   * Values from an earlier run, to prefill the form with (e.g. a rerun):
   * `{...run.params, ...run.param_files}`. Anything that no longer fits is left
   * at its default.
   */
  initialValues?: Record<string, unknown>;
  initialRunName?: string | null;
  initialTags?: string[];
  /** The threads the run being repeated used, clamped to the range now. */
  initialThreads?: number | null;
}

/**
 * The portal's run form: the shared form plus what only the portal has — the
 * signed-in user's CPU limit, files stored on the portal, run name, tags and
 * email on completion.
 */
const RunToolForm = ({
  toolId,
  params,
  onSuccess,
  isDisabled = false,
  status,
  minCpus,
  maxCpus,
  defaultCpus,
  initialValues,
  initialRunName,
  initialTags,
  initialThreads,
}: RunToolFormProps) => {
  const queryClient = useQueryClient();
  const showToast = useCustomToast();
  const { user } = useAuth();
  const [tags, setTags] = useState<string[]>(initialTags ?? []);
  const [emailOnFinished, setEmailOnFinished] = useState(false);
  const [runNameOverride, setRunNameOverride] = useState<string | null>(null);
  const runName = runNameOverride ?? initialRunName;
  const [uploading, setUploading] = useState(false);

  // The file pickers need the files a tool's file parameters may choose from.
  const fileParams = params.filter((param) => param.param_type === "file");
  const fileQueries = useQueries({
    queries: fileParams.map((param) => ({
      enabled: !isDisabled,
      queryKey: ["files", param.name],
      queryFn: () =>
        FilesService.readFiles({
          query: {
            types: param.allowed_file_types?.map(
              (type) => type as FileTypeEnum,
            ),
          },
        }).then(({ data }) => data?.data || []),
    })),
  });
  const fileQueriesByParam = new Map(
    fileParams.map((param, index) => [param.name, fileQueries[index]]),
  );

  // A tool's reference data is chosen per run. The attachment's resolved
  // version seeds the choice; the user may pick any installed version.
  const { data: toolData } = useQuery({
    ...readToolDatabasesOptions({ path: { tool_id: toolId } }),
    enabled: !!user,
    // Installing a tool also installs its required databases; the selector
    // has to pick that up without a reload.
    refetchInterval: (query) => {
      const rows = query.state.data;
      return rows?.some((row) =>
        row.versions.some(
          (version) =>
            version.status === "installing" ||
            version.status === "install_queued",
        ),
      )
        ? 3000
        : false;
    },
  });
  const dataGroups = useMemo<ToolDatabasePublic[]>(
    () => toolData ?? [],
    [toolData],
  );
  const [dataSelection, setDataSelection] = useState<Record<string, string>>(
    {},
  );
  useEffect(() => {
    if (!toolData) return;
    setDataSelection((current) => {
      const next: Record<string, string> = {};
      for (const row of dataGroups) {
        const chosen = current[row.name];
        if (
          chosen &&
          row.versions.some(
            (version) =>
              version.id === chosen && version.status === "installed",
          )
        ) {
          next[row.name] = chosen;
          continue;
        }
        const fallback =
          row.versions.find(
            (version) =>
              version.id === row.resolved_version_id &&
              version.status === "installed",
          ) ?? row.versions.find((version) => version.status === "installed");
        if (fallback) next[row.name] = fallback.id;
      }
      return next;
    });
  }, [toolData, dataGroups]);

  const missingRequiredData = dataGroups.some(
    (row) =>
      row.required &&
      !row.versions.some((version) => version.status === "installed"),
  );

  const mutation = useMutation({
    ...createRunMutation(),
    onSuccess: (run: RunPublic) => {
      showToast("Success!", `Run Queued (${run.id})`, "success");
      onSuccess?.(run);
    },
    onError: (error) => handleError(error, showToast),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["toolRuns"] });
    },
  });

  const renderFilePicker = ({
    param,
    values,
    updateValues,
    disabled,
  }: LocalFilePickerProps) => (
    <FileParam
      param={param}
      disabled={disabled}
      setIsLoading={setUploading}
      uploading={uploading}
      data={fileQueriesByParam.get(param.name)?.data ?? []}
      isLoading={fileQueriesByParam.get(param.name)?.isLoading ?? false}
      values={values}
      updateValues={updateValues}
    />
  );

  // A portal file stands for one unit, or for the files a group holds.
  const fileUnits = (param: Param): FileUnit[] =>
    fileQueriesByParam.get(param.name)?.data ?? [];

  const formDisabled = isDisabled || uploading || missingRequiredData;

  // One banner for every reason runs cannot start; the states never overlap.
  const blockReason =
    status === "installing" ||
    status === "install_queued" ||
    status === "updating" ||
    status === "update_queued"
      ? "installing"
      : status === "failed"
        ? "failed"
        : status === "uninstalled"
          ? "uninstalled"
          : missingRequiredData
            ? "missing-data"
            : null;
  const statusMessage =
    blockReason === "installing"
      ? `This tool version is being ${
          status === "updating" || status === "update_queued"
            ? "updated"
            : "installed"
        }. Runs you start now wait in the queue until it is ready.`
      : blockReason === "failed"
        ? "The last install or update of this tool version failed. An administrator has to fix it before runs can start."
        : blockReason === "uninstalled"
          ? "This tool version is not installed, so runs cannot start yet. An administrator has to install it first."
          : blockReason === "missing-data"
            ? "A required database for this tool is not installed yet, so runs cannot start. An administrator has to install it first."
            : null;
  // Waiting resolves on its own, so it stays neutral; a missing install blocks
  // the user until an admin acts, so it warns; a failure is an error.
  const statusTone =
    blockReason === "failed"
      ? "border-destructive bg-destructive/10 text-destructive"
      : blockReason === "installing"
        ? "border-border bg-muted/50 text-muted-foreground"
        : "border-amber-500/40 bg-amber-500/10";

  // Database selections render with the parameters: a non-admin only sees one
  // more input for the run, not a separate database concept.
  const dataFields =
    dataGroups.length > 0 &&
    dataGroups.map((row) => {
      const installed = row.versions.filter(
        (version) => version.status === "installed",
      );
      // Nothing to choose: one installed version is used automatically, and a
      // database with nothing installed is simply not mounted.
      if (installed.length <= 1) return null;
      return (
        <div className="pb-6" key={row.name}>
          <Label htmlFor={`data-${row.name}`}>
            {row.name.toUpperCase()}
            {row.required && " *"}
          </Label>
          <p className="mb-2 text-sm text-foreground/70">
            {row.description ?? `Mounted read-only at /data/${row.name}.`}
          </p>
          <select
            id={`data-${row.name}`}
            className="h-10 w-full rounded-md border bg-background px-3"
            value={dataSelection[row.name] ?? ""}
            disabled={formDisabled}
            onChange={(event) =>
              setDataSelection((current) => ({
                ...current,
                [row.name]: event.target.value,
              }))
            }
          >
            {!row.required && <option value="">Not used</option>}
            {installed.map((version) => (
              <option key={version.id} value={version.id}>
                v{version.version}
                {version.id === row.resolved_version_id ? " (default)" : ""}
              </option>
            ))}
          </select>
        </div>
      );
    });

  return (
    <div>
      <ToolRunForm
        formKey={toolId}
        params={params}
        isDisabled={formDisabled}
        dataFields={dataFields}
        minCpus={minCpus}
        maxCpus={maxCpus}
        defaultCpus={defaultCpus}
        userMaxCpus={user?.max_cpus}
        isSuperuser={user?.is_superuser ?? false}
        initialValues={initialValues}
        initialValuesReady={!fileQueries.some((query) => query.isLoading)}
        initialThreads={initialThreads}
        renderFilePicker={renderFilePicker}
        fileUnits={fileUnits}
        onSubmit={async ({ params: values, cpus }) => {
          const data = dataGroups.flatMap((row) => {
            const versionId = dataSelection[row.name];
            if (!versionId) return [];
            const version = row.versions.find(
              (candidate) => candidate.id === versionId,
            );
            if (version?.status !== "installed") return [];
            return [{ name: row.name, version_id: versionId }];
          });
          await mutation.mutateAsync({
            body: {
              params: values,
              data: data.length ? data : undefined,
              tags,
            },
            query: {
              tool_id: toolId,
              email_on_completion: emailOnFinished,
              name: runName ?? undefined,
              cpus,
            },
          });
        }}
        extras={
          <>
            <div>
              <Label htmlFor="CPG_PORTAL_RUN_NAME">Run name</Label>
              <p className="mb-2 text-sm text-gray-500">
                Optional, named automatically if left blank
              </p>
              <Input
                id="CPG_PORTAL_RUN_NAME"
                disabled={isDisabled}
                value={runName ?? ""}
                onChange={(event) => setRunNameOverride(event.target.value)}
              />
            </div>
            <div>
              <Label htmlFor="CPG_PORTAL_RUN_TAGS">Tags</Label>
              <p className="mb-2 text-sm text-gray-500">
                Optional, used to find the run and outputs later
              </p>
              <TagInput tags={tags} setTags={setTags} isDisabled={isDisabled} />
            </div>
          </>
        }
        submitExtras={
          <EmailOnFinished
            emailOnFinished={emailOnFinished}
            setEmailOnFinished={setEmailOnFinished}
            isDisabled={isDisabled}
          />
        }
      />
      {user && statusMessage && (
        <div
          className={`mb-4 flex flex-wrap items-center gap-3 rounded-md border px-4 py-3 text-sm ${statusTone}`}
        >
          <p className="min-w-0 flex-1">{statusMessage}</p>
        </div>
      )}
    </div>
  );
};

export default RunToolForm;
