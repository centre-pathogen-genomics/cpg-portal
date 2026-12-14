import type { Param, RunPublic, TimelineStep } from "@/client"

export type FileTypeMeta = {
  extensions: string[]
  file_format: string
  mime_types: string[]
}

export type FileTypesMap = Record<string, FileTypeMeta>

export type ToolTarget = {
  path: string
  target_type?: string
  required?: boolean
}

export type SetupFile = {
  name: string
  content: string
}

/** The `tool` object written into tool.json next to the desktop app. */
export type ToolBadge = { badge?: string | null; url?: string | null }

/** One tool from the portal's catalogue, as the sidebar lists it. */
export type PortalToolSummary = {
  name: string
  version: string
  description: string | null
  image: string | null
  tags: string[]
}

/** What the portal says about one version of a tool. */
export type PortalToolDetail = PortalToolSummary & {
  url: string | null
  docs_url: string | null
  paper_doi: string | null
  license: string | null
  github_repo: string | null
  badges: ToolBadge[]
  versions: string[]
}

export type ToolConfig = {
  image?: string | null
  url?: string | null
  docs_url?: string | null
  paper_doi?: string | null
  license?: string | null
  github_repo?: string | null
  tags?: string[]
  badges?: ToolBadge[]
  id: string
  name: string
  version: string
  description: string | null
  explanation_of_results_markdown: string | null
  command: string
  params: Param[]
  targets: ToolTarget[]
  timeline?: TimelineStep[]
  setup_files: SetupFile[]
  post_install: string | null
  min_cpus: number
  max_cpus: number | null
  default_cpus: number | null
}

/** `GET /api/tool` may return the manifest wrapper or the tool itself. */
export type ToolPayload =
  | ToolConfig
  | { schema_version: number; tool: ToolConfig }

export function unwrapTool(payload: ToolPayload): ToolConfig {
  return "tool" in payload && payload.tool
    ? payload.tool
    : (payload as ToolConfig)
}

export type Settings = {
  cpus: number
  output_dir: string
  network: boolean
  clean_work_dir: boolean
  overwrite_output: boolean
}

export type DoctorAction = {
  id: string
  label: string
}

export type BlockingReason =
  | "docker_cli"
  | "docker_daemon"
  | "docker_permission"
  | "wsl"
  | null

export type DoctorReport = {
  platform: "darwin" | "windows" | "linux"
  docker: {
    cli: boolean
    daemon: boolean
    version: string | null
    error: string | null
  }
  desktop: { installed: boolean; path: string | null }
  wsl: { present: boolean; version2: boolean } | null
  ready: boolean
  blocking: BlockingReason
  actions: DoctorAction[]
  instructions: string
  download_url: string
}

export type InstallState =
  | "docker_missing"
  | "image_missing"
  | "env_missing"
  | "installed"

export type StatusPayload = {
  /** The CPUs of this machine, the most a local run may use. */
  cpus_available: number
  docker: { available: boolean; version: string | null }
  doctor: DoctorReport
  image: { present: boolean; tag: string }
  env: { needed: boolean; installed: boolean }
  settings: Settings
  installing: boolean
  // `count` is absent on a sidecar older than the field; the window then keeps
  // the tab rather than hiding a tool's databases.
  databases: { required_missing: string[]; count?: number }
}

export type InstallVarSpec = {
  name: string
  description: string | null
  secret: boolean
  required: boolean
  default: string | null
  default_set: boolean
}

/** A database's build template, as the tool's pack carries it. */
export type DatabaseDefinition = {
  name: string
  description: string | null
  versioning: "rolling" | "pinned"
  install_command: string
  size_bytes: number | null
  install_vars: InstallVarSpec[]
}

/** One version this machine may mount, as the sidecar reports it. */
export type DatabaseView = {
  /** `name@version`: the identity of the shared artifact. */
  key: string
  mount_name: string
  required: boolean
  is_default: boolean
  local: boolean
  database: DatabaseDefinition
  version: string
  install_command: string
  install_vars: InstallVarSpec[]
  size_bytes: number | null
  status: "installed" | "installing" | "uninstalled" | "failed"
  installed_at: string | null
  installed_size_bytes: number | null
  error: string | null
  /** The tail of the last install's output, when this computer kept one. */
  installation_log: string | null
  /** Other tools whose refs list this version; the bytes are shared. */
  shared_with?: string[]
}

export type DatabasesPayload = {
  databases: DatabaseView[]
  required_missing: string[]
}

export function currentInstallState(status: StatusPayload): InstallState {
  if (!status.docker.available) return "docker_missing"
  if (!status.image.present) return "image_missing"
  if (status.env.needed && !status.env.installed) return "env_missing"
  return "installed"
}

export type RunStatus =
  | "pending"
  | "running"
  | "completed"
  | "failed"
  | "cancelled"

export type RunFile = {
  name: string
  path: string
  size: number
  /** The tool target's declared type, e.g. "text" or "bam". */
  file_type: string
  /** The group a group target put this file in; absent for a plain target. */
  group?: string | null
}

export type RunRecord = {
  id: string
  name?: string | null
  status: RunStatus
  command?: string
  cpus?: number
  params?: Record<string, unknown>
  param_files?: Record<string, string[]>
  stdout?: string
  exit_code?: number | null
  error?: string | null
  work_dir?: string | null
  output_dir?: string | null
  files?: RunFile[]
  created_at?: string | null
  started_at?: string | null
  finished_at?: string | null
  /** The databases this run mounted, by mount name and container path. */
  data?: {
    name: string
    version_id: string | null
    version: string
    path: string
    content_sha256: string | null
  }[]
}

export function isRunActive(status: RunStatus | undefined): boolean {
  return status === "pending" || status === "running"
}

/**
 * The portal's run page components take a `RunPublic`. A local run has the same
 * state, so it is shaped into one instead of duplicating those components.
 */
export function toRunPublic(
  run: RunRecord,
  tool: ToolConfig,
  environmentYml: string | null,
): RunPublic {
  return {
    id: run.id,
    name: run.name ?? "",
    status: run.status,
    params: run.params ?? {},
    cpus: run.cpus,
    created_at: run.created_at ?? new Date().toISOString(),
    started_at: run.started_at ?? null,
    finished_at: run.finished_at ?? null,
    owner_id: "",
    stdout: run.stdout ?? null,
    command: run.command ?? null,
    conda_env_pinned: environmentYml,
    metrics: null,
    data: (run.data ?? []).map((entry) => ({
      name: entry.name,
      version_id: entry.version_id ?? "",
      version: entry.version,
      path: entry.path,
      content_sha256: entry.content_sha256,
    })),
    files: [],
    tool: {
      id: tool.id,
      name: tool.name,
      version: tool.version,
      description: tool.description,
      params: tool.params,
      timeline: tool.timeline ?? [],
      status: "installed",
      explanation_of_results_markdown: tool.explanation_of_results_markdown,
      min_cpus: tool.min_cpus,
      max_cpus: tool.max_cpus,
      default_cpus: tool.default_cpus,
    },
  }
}

export type InstallMessage =
  | { type: "log"; line: string }
  | { type: "state"; state: string }

export type RunLogMessage =
  | { type: "log"; line: string }
  | { type: "status"; status: RunStatus; exit_code?: number | null }
