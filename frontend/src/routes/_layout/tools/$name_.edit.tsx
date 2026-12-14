import { zodResolver } from "@hookform/resolvers/zod"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  createFileRoute,
  Link as RouterLink,
  redirect,
  useNavigate,
} from "@tanstack/react-router"
import {
  ArrowLeft,
  Braces,
  ChevronDown,
  ChevronUp,
  Plus,
  Trash2,
} from "lucide-react"
import { useEffect, useMemo, useState } from "react"
import {
  type Control,
  Controller,
  type FieldPath,
  type FieldValues,
  type SubmitHandler,
  useFieldArray,
  useForm,
  useWatch,
} from "react-hook-form"
import { z } from "zod"
import {
  type CondaEnv,
  type CondaEnvPipDependency,
  type FileTypeEnum,
  type Param,
  type ParamType,
  type ParamVisibilityOperator,
  type SetupFile,
  type Target,
  type TimelineStep,
  type ToolBadge,
  type ToolDatabasePublic,
  type ToolDatabaseRef,
  type ToolNetwork,
  type ToolPublic,
  type ToolStatus,
  type ToolUpdate,
  UsersService,
} from "@/client"
import {
  readToolByNameOptions,
  readToolByNameQueryKey,
  readToolsQueryKey,
  updateToolMutation,
} from "@/client/@tanstack/react-query.gen"
import {
  FileTypeEnumSchema,
  ParamTypeSchema,
  ParamVisibilityOperatorSchema,
  ToolNetworkSchema,
  ToolStatusSchema,
} from "@/client/schemas.gen"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form"
import { Input } from "@/components/ui/input"
import { LoadingButton } from "@/components/ui/loading-button"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Switch } from "@/components/ui/switch"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Textarea } from "@/components/ui/textarea"
import useAuth from "@/hooks/useAuth"
import useCustomToast from "@/hooks/useCustomToast"
import { hasPermission } from "@/lib/permissions"
import { handleError } from "@/utils"
import CommandField from "../../../components/Tools/CommandField"
import ToolDatabasesSection from "../../../components/Tools/ToolDatabasesSection"

const paramTypes = ParamTypeSchema.enum as unknown as ParamType[]
const paramVisibilityOperators =
  ParamVisibilityOperatorSchema.enum as unknown as ParamVisibilityOperator[]
const fileTypes = FileTypeEnumSchema.enum as unknown as FileTypeEnum[]
const toolStatuses = ToolStatusSchema.enum as unknown as ToolStatus[]
const toolNetworks = ToolNetworkSchema.enum as unknown as ToolNetwork[]

/** What a run of the tool may reach, with the label the form shows. */
const NETWORK_OPTIONS: { value: ToolNetwork; label: string; hint: string }[] = [
  {
    value: "default",
    label: "Portal default",
    hint: "Follows the portal's own network setting.",
  },
  {
    value: "internet",
    label: "Internet access",
    hint: "Runs may download from the internet.",
  },
  {
    value: "none",
    label: "No internet access",
    hint: "Runs are confined to the machine, loopback only.",
  },
]

const optionalString = z.string().nullable().optional()

const listItemSchema = z.object({ value: z.string() })
const badgeSchema = z.object({
  badge: optionalString,
  url: optionalString,
})
const condaDependencySchema = z.object({
  kind: z.enum(["dependency", "pip"]),
  value: z.string(),
})
const paramSchema = z.object({
  name: z.string().min(1, "Name is required"),
  param_type: z.enum(paramTypes),
  allowed_file_types: z.array(listItemSchema),
  multiple: z.boolean(),
  cpus_per_file: z.number().int().min(0),
  description: optionalString,
  default: z.union([z.string(), z.number(), z.boolean()]).nullable(),
  options: z.array(listItemSchema),
  required: z.boolean(),
  visible_if_param: optionalString,
  visible_if_operator: z.enum(paramVisibilityOperators).nullable(),
  visible_if_value: z
    .union([z.string(), z.number(), z.boolean(), z.array(listItemSchema)])
    .nullable(),
})
const targetSchema = z
  .object({
    path: z.string().min(1, "Path is required"),
    target_type: z.string().min(1, "Target type is required"),
    required: z.boolean(),
    group: z.boolean(),
    name: optionalString,
  })
  .superRefine((target, ctx) => {
    if (target.group && !target.name?.trim()) {
      ctx.addIssue({
        code: "custom",
        path: ["name"],
        message: "A group target needs a name",
      })
    }
  })
const setupFileSchema = z.object({
  name: z.string().min(1, "Name is required"),
  content: z.string(),
})

const timelineStepSchema = z.object({
  name: z.string().min(1, "Name is required"),
  pattern: z.string().min(1, "Pattern is required"),
})

const formSchema = z.object({
  name: z.string().min(1, "Name is required"),
  version: optionalString,
  // The stack order for this version, and whether it is the default one the
  // plain tool path loads. The order is typed as text and turned into a number
  // when it is sent.
  version_sort: optionalString,
  is_default: z.boolean(),
  image: optionalString,
  description: optionalString,
  explanation_of_results_markdown: optionalString,
  url: optionalString,
  github_repo: optionalString,
  docs_url: optionalString,
  paper_doi: optionalString,
  license: optionalString,
  citation_markdown: optionalString,
  tags: z.array(listItemSchema),
  badges: z.array(badgeSchema),
  command: z.string().min(1, "Command is required"),
  conda_channels: z.array(listItemSchema),
  conda_dependencies: z.array(condaDependencySchema),
  post_install: optionalString,
  setup_files: z.array(setupFileSchema),
  params: z.array(paramSchema),
  targets: z.array(targetSchema),
  timeline: z.array(timelineStepSchema),
  min_cpus: z.number().int().min(1),
  max_cpus: z.number().int().min(1).nullable().optional(),
  default_cpus: z.number().int().min(1).nullable().optional(),
  network: z.enum(toolNetworks),
  llm_summary_enabled: z.boolean(),
  favourited_count: z.number().int().min(0),
  run_count: z.number().int().min(0),
  enabled: z.boolean(),
  status: z.enum(toolStatuses),
  installation_log: optionalString,
})

type ToolFormData = z.infer<typeof formSchema>

export const Route = createFileRoute("/_layout/tools/$name_/edit")({
  // Which version to edit; without it the stack's default is loaded.
  validateSearch: (search: Record<string, unknown>): { version?: string } => ({
    version: typeof search.version === "string" ? search.version : undefined,
  }),
  beforeLoad: async () => {
    const response = await UsersService.readUserMe({
      throwOnError: true,
    }).catch(() => {
      throw redirect({ to: "/login" })
    })
    if (!hasPermission(response.data, "tools:update")) {
      throw redirect({ to: "/" })
    }
  },
  component: ToolEditor,
  head: (context) => ({
    meta: [
      {
        title: `Edit ${(context.params as { name: string }).name} | CPG Portal`,
      },
    ],
  }),
})

function nullIfBlank(value: string | null | undefined) {
  const trimmed = value?.trim()
  return trimmed ? trimmed : null
}

function listValues(values: { value: string }[] | undefined) {
  const seen = new Set<string>()
  return (values ?? [])
    .map((item) => item.value.trim())
    .filter((value) => {
      if (!value || seen.has(value)) return false
      seen.add(value)
      return true
    })
}

function stringList(values: string[] | null | undefined) {
  return (values ?? []).map((value) => ({ value }))
}

function isPipDependency(
  dependency: string | CondaEnvPipDependency,
): dependency is CondaEnvPipDependency {
  return typeof dependency !== "string" && Array.isArray(dependency.pip)
}

function defaultValues(tool: ToolPublic): ToolFormData {
  return {
    name: tool.name,
    version: tool.version ?? "",
    version_sort:
      tool.version_sort === null || tool.version_sort === undefined
        ? ""
        : String(tool.version_sort),
    is_default: tool.is_default ?? false,
    image: tool.image ?? "",
    description: tool.description ?? "",
    explanation_of_results_markdown: tool.explanation_of_results_markdown ?? "",
    url: tool.url ?? "",
    github_repo: tool.github_repo ?? "",
    docs_url: tool.docs_url ?? "",
    paper_doi: tool.paper_doi ?? "",
    license: tool.license ?? "",
    citation_markdown: tool.citation_markdown ?? "",
    tags: stringList(tool.tags),
    badges: (tool.badges ?? []).map((badge) => ({
      badge: badge.badge ?? "",
      url: badge.url ?? "",
    })),
    command: tool.command,
    conda_channels: stringList(tool.conda_env?.channels),
    conda_dependencies: (tool.conda_env?.dependencies ?? []).flatMap(
      (dependency): ToolFormData["conda_dependencies"] =>
        isPipDependency(dependency)
          ? dependency.pip.map((value) => ({ kind: "pip", value }))
          : [{ kind: "dependency", value: dependency }],
    ),
    post_install: tool.post_install ?? "",
    setup_files: (tool.setup_files ?? []).map((file) => ({
      name: file.name,
      content: file.content,
    })),
    params: (tool.params ?? []).map((param) => ({
      name: param.name,
      param_type: param.param_type,
      allowed_file_types: stringList(param.allowed_file_types),
      multiple: param.multiple ?? false,
      cpus_per_file: param.cpus_per_file ?? 0,
      description: param.description ?? "",
      default: param.default ?? null,
      options: stringList(param.options),
      required: param.required ?? false,
      visible_if_param: param.visible_if_param ?? "",
      visible_if_operator: param.visible_if_operator ?? "equals",
      visible_if_value: Array.isArray(param.visible_if_value)
        ? stringList(param.visible_if_value)
        : (param.visible_if_value ?? ""),
    })),
    targets: (tool.targets ?? []).map((target) => ({
      path: target.path,
      target_type: target.target_type,
      required: target.required ?? true,
      group: target.group ?? false,
      name: target.name ?? "",
    })),
    timeline: (tool.timeline ?? []).map((step) => ({
      name: step.name,
      pattern: step.pattern,
    })),
    llm_summary_enabled: tool.llm_summary_enabled ?? false,
    favourited_count: tool.favourited_count ?? 0,
    run_count: tool.run_count ?? 0,
    enabled: tool.enabled ?? false,
    status: tool.status,
    installation_log: tool.installation_log ?? "",
    min_cpus: tool.min_cpus ?? 1,
    max_cpus: tool.max_cpus ?? null,
    default_cpus: tool.default_cpus ?? null,
    network: tool.network ?? "none",
  }
}

function buildParam(param: ToolFormData["params"][number]): Param {
  const value = param.default
  let defaultValue: Param["default"] = null
  if (value !== null && value !== "") {
    if (param.param_type === "int")
      defaultValue = Number.parseInt(String(value), 10)
    else if (param.param_type === "float")
      defaultValue = Number.parseFloat(String(value))
    else if (param.param_type === "bool") defaultValue = Boolean(value)
    else defaultValue = String(value)
  }
  const visibleIfValue = Array.isArray(param.visible_if_value)
    ? listValues(param.visible_if_value)
    : param.visible_if_value === "" || param.visible_if_value === null
      ? null
      : param.visible_if_value
  return {
    name: param.name.trim(),
    param_type: param.param_type,
    allowed_file_types: listValues(param.allowed_file_types),
    multiple: param.multiple,
    cpus_per_file: param.cpus_per_file,
    description: nullIfBlank(param.description),
    default: defaultValue,
    options: listValues(param.options),
    required: param.required,
    visible_if_param: nullIfBlank(param.visible_if_param),
    visible_if_operator: param.visible_if_operator ?? "equals",
    visible_if_value: visibleIfValue,
  }
}

/** Attachments as refs, the shape the tool config accepts back. */
function buildDataRefs(data: ToolDatabasePublic[]): ToolDatabaseRef[] {
  return data.map((row) => ({
    name: row.name,
    required: row.required,
    default_version: row.default_version,
    // The full definition travels with the config, so it can be created on
    // another portal; the local id is the fallback when it is not visible.
    ...(row.database
      ? { database: row.database }
      : { database_id: row.database_id }),
  }))
}

function buildToolUpdate(data: ToolFormData): ToolUpdate {
  const condaDependencies: CondaEnv["dependencies"] = []
  const pipDependencies = data.conda_dependencies
    .filter((dependency) => dependency.kind === "pip")
    .map((dependency) => dependency.value.trim())
    .filter(Boolean)

  for (const dependency of data.conda_dependencies) {
    const value = dependency.value.trim()
    if (dependency.kind === "dependency" && value) condaDependencies.push(value)
  }
  if (pipDependencies.length) condaDependencies.push({ pip: pipDependencies })

  const condaEnv =
    data.conda_channels.length || condaDependencies.length
      ? {
          channels: listValues(data.conda_channels),
          dependencies: condaDependencies,
        }
      : null

  return {
    name: data.name.trim(),
    version: nullIfBlank(data.version),
    version_sort: data.version_sort?.trim() ? Number(data.version_sort) : null,
    is_default: data.is_default ?? false,
    image: nullIfBlank(data.image),
    description: nullIfBlank(data.description),
    explanation_of_results_markdown: nullIfBlank(
      data.explanation_of_results_markdown,
    ),
    url: nullIfBlank(data.url),
    github_repo: nullIfBlank(data.github_repo),
    docs_url: nullIfBlank(data.docs_url),
    paper_doi: nullIfBlank(data.paper_doi),
    license: nullIfBlank(data.license),
    citation_markdown: nullIfBlank(data.citation_markdown),
    badges: data.badges
      .map<ToolBadge>((badge) => ({
        badge: nullIfBlank(badge.badge),
        url: nullIfBlank(badge.url),
      }))
      .filter((badge) => badge.badge || badge.url),
    tags: listValues(data.tags),
    command: data.command.trim(),
    min_cpus: data.min_cpus,
    max_cpus: data.max_cpus ?? null,
    default_cpus: data.default_cpus ?? null,
    network: data.network,
    conda_env: condaEnv,
    post_install: nullIfBlank(data.post_install),
    setup_files: data.setup_files.map<SetupFile>((file) => ({
      name: file.name.trim(),
      content: file.content,
    })),
    params: data.params.map(buildParam),
    targets: data.targets.map<Target>((target) => ({
      path: target.path.trim(),
      target_type: target.target_type.trim(),
      required: target.required,
      group: target.group,
      name: target.group ? target.name?.trim() : null,
    })),
    timeline: data.timeline.map<TimelineStep>((step) => ({
      name: step.name.trim(),
      pattern: step.pattern.trim(),
    })),
    llm_summary_enabled: data.llm_summary_enabled,
    favourited_count: data.favourited_count,
    run_count: data.run_count,
    enabled: data.enabled,
    status: data.status,
    installation_log: nullIfBlank(data.installation_log),
  }
}

function FieldShell({
  label,
  children,
  error,
}: {
  label: string
  children: React.ReactNode
  error?: string
}) {
  return (
    <div className="grid gap-2">
      <span className="text-sm font-medium">{label}</span>
      {children}
      {error && <p className="text-sm text-destructive">{error}</p>}
    </div>
  )
}

function TextField({
  control,
  name,
  label,
  multiline = false,
  type = "text",
  description,
}: {
  control: Control<ToolFormData>
  name: FieldPath<ToolFormData>
  label: string
  multiline?: boolean
  type?: string
  description?: string
}) {
  return (
    <FormField
      control={control}
      name={name}
      render={({ field }) => (
        <FormItem>
          <FormLabel>{label}</FormLabel>
          <FormControl>
            {multiline ? (
              <Textarea
                className="min-h-28 font-mono"
                {...field}
                value={String(field.value ?? "")}
              />
            ) : (
              <Input type={type} {...field} value={String(field.value ?? "")} />
            )}
          </FormControl>
          {description && (
            <p className="text-sm text-muted-foreground">{description}</p>
          )}
          <FormMessage />
        </FormItem>
      )}
    />
  )
}

function BooleanField({
  control,
  name,
  label,
  description,
}: {
  control: Control<ToolFormData>
  name: FieldPath<ToolFormData>
  label: string
  description?: string
}) {
  return (
    <FormField
      control={control}
      name={name}
      render={({ field }) => (
        <FormItem className="flex items-center gap-3">
          <FormControl>
            <Switch
              checked={Boolean(field.value)}
              onCheckedChange={field.onChange}
            />
          </FormControl>
          <FormLabel className="m-0">{label}</FormLabel>
          {description && (
            <p className="text-sm text-muted-foreground">{description}</p>
          )}
        </FormItem>
      )}
    />
  )
}

function ArrayActions({
  onAdd,
  label = "Add",
}: {
  onAdd: () => void
  label?: string
}) {
  return (
    <Button
      type="button"
      variant="outline"
      size="sm"
      aria-label={label}
      onClick={onAdd}
    >
      <Plus />
      Add
    </Button>
  )
}

function RowActions({
  index,
  count,
  onMove,
  onRemove,
  removeLabel = "Remove",
}: {
  index: number
  count: number
  onMove: (from: number, to: number) => void
  onRemove: () => void
  removeLabel?: string
}) {
  return (
    <div className="flex justify-end gap-2">
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        aria-label="Move up"
        disabled={index === 0}
        onClick={() => onMove(index, index - 1)}
      >
        <ChevronUp />
      </Button>
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        aria-label="Move down"
        disabled={index === count - 1}
        onClick={() => onMove(index, index + 1)}
      >
        <ChevronDown />
      </Button>
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        aria-label={removeLabel}
        onClick={onRemove}
      >
        <Trash2 />
      </Button>
    </div>
  )
}

function StringListBuilder<T extends FieldValues>({
  control,
  name,
  label,
  placeholder,
}: {
  control: Control<T>
  name: FieldPath<T>
  label: string
  placeholder: string
}) {
  const { fields, append, remove, move } = useFieldArray({
    control,
    name: name as never,
  })
  return (
    <div className="grid gap-3">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-sm font-semibold">{label}</h3>
        <ArrayActions
          label={`Add ${label.toLowerCase()}`}
          onAdd={() => append({ value: "" } as never)}
        />
      </div>
      {fields.length === 0 && (
        <p className="text-sm text-muted-foreground">No items configured.</p>
      )}
      {fields.map((field, index) => (
        <div
          key={field.id}
          className="grid gap-3 rounded-md border p-3 md:grid-cols-[1fr_auto]"
        >
          <Controller
            control={control}
            name={`${name}.${index}.value` as FieldPath<T>}
            render={({ field: input }) => (
              <Input
                {...input}
                value={String(input.value ?? "")}
                placeholder={placeholder}
              />
            )}
          />
          <RowActions
            index={index}
            count={fields.length}
            onMove={move}
            onRemove={() => remove(index)}
          />
        </div>
      ))}
    </div>
  )
}

function nextAvailableFileType(selectedTypes: { value: string }[] | undefined) {
  const selected = new Set(
    (selectedTypes ?? []).map((item) => item.value).filter(Boolean),
  )
  return fileTypes.find((type) => !selected.has(type)) ?? "unknown"
}

function FileTypeListBuilder({
  control,
  paramIndex,
}: {
  control: Control<ToolFormData>
  paramIndex: number
}) {
  const name =
    `params.${paramIndex}.allowed_file_types` as `params.${number}.allowed_file_types`
  const { fields, append, remove, move } = useFieldArray({
    control,
    name,
  })
  const selectedTypes = useWatch({ control, name })

  return (
    <div className="grid gap-3">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-sm font-semibold">Allowed file types</h3>
        <ArrayActions
          label="Add allowed file type"
          onAdd={() => append({ value: nextAvailableFileType(selectedTypes) })}
        />
      </div>
      {fields.length === 0 && (
        <p className="text-sm text-muted-foreground">
          No file types configured.
        </p>
      )}
      {fields.map((field, index) => {
        const currentValue = selectedTypes?.[index]?.value
        const selectedByOtherRows = new Set(
          (selectedTypes ?? [])
            .filter((_, selectedIndex) => selectedIndex !== index)
            .map((item) => item.value),
        )

        return (
          <div
            key={field.id}
            className="grid gap-3 rounded-md border p-3 md:grid-cols-[1fr_auto]"
          >
            <Controller
              control={control}
              name={`${name}.${index}.value`}
              render={({ field: select }) => (
                <Select
                  value={String(select.value ?? "")}
                  onValueChange={select.onChange}
                >
                  <SelectTrigger className="w-full">
                    <SelectValue placeholder="Select file type" />
                  </SelectTrigger>
                  <SelectContent>
                    {fileTypes.map((type) => (
                      <SelectItem
                        key={type}
                        value={type}
                        disabled={
                          selectedByOtherRows.has(type) && currentValue !== type
                        }
                      >
                        {type}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              )}
            />
            <RowActions
              index={index}
              count={fields.length}
              onMove={move}
              onRemove={() => remove(index)}
            />
          </div>
        )
      })}
    </div>
  )
}

function DetailsTab({ control }: { control: Control<ToolFormData> }) {
  const badges = useFieldArray({ control, name: "badges" })
  return (
    <TabsContent value="details" className="space-y-6">
      <Card className="rounded-md">
        <CardHeader>
          <CardTitle>Details</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-4 md:grid-cols-2">
          <TextField control={control} name="name" label="Name" />
          <TextField control={control} name="version" label="Version" />
          <TextField
            control={control}
            name="version_sort"
            label="Version order"
            type="number"
            description="Order within the versions of this name. Empty falls back to the creation time."
          />
          <BooleanField
            control={control}
            name="is_default"
            label="Default version"
            description="The version the plain tool path shows."
          />
          <TextField control={control} name="image" label="Image URL" />
          <TextField control={control} name="url" label="Home URL" />
          <TextField control={control} name="github_repo" label="GitHub repo" />
          <TextField control={control} name="docs_url" label="Docs URL" />
          <TextField control={control} name="paper_doi" label="Paper DOI" />
          <TextField control={control} name="license" label="License" />
          <div className="md:col-span-2">
            <TextField
              control={control}
              name="description"
              label="Description"
              multiline
            />
          </div>
          <div className="md:col-span-2">
            <TextField
              control={control}
              name="citation_markdown"
              label="Citation markdown"
              multiline
            />
          </div>
          <div className="md:col-span-2">
            <TextField
              control={control}
              name="explanation_of_results_markdown"
              label="Result explanation markdown"
              multiline
            />
          </div>
        </CardContent>
      </Card>
      <Card className="rounded-md">
        <CardContent className="space-y-6 pt-6">
          <StringListBuilder
            control={control}
            name="tags"
            label="Tags"
            placeholder="tag"
          />
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-3">
              <h3 className="text-sm font-semibold">Badges</h3>
              <ArrayActions
                label="Add badge"
                onAdd={() => badges.append({ badge: "", url: "" })}
              />
            </div>
            {badges.fields.length === 0 && (
              <p className="text-sm text-muted-foreground">
                No badges configured.
              </p>
            )}
            {badges.fields.map((field, index) => (
              <div
                key={field.id}
                className="grid gap-3 rounded-md border p-3 md:grid-cols-[1fr_1fr_auto]"
              >
                <TextField
                  control={control}
                  name={`badges.${index}.badge`}
                  label="Badge image URL"
                />
                <TextField
                  control={control}
                  name={`badges.${index}.url`}
                  label="Link URL"
                />
                <RowActions
                  index={index}
                  count={badges.fields.length}
                  onMove={badges.move}
                  onRemove={() => badges.remove(index)}
                />
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </TabsContent>
  )
}

function InstallationTab({ control }: { control: Control<ToolFormData> }) {
  const dependencies = useFieldArray({ control, name: "conda_dependencies" })
  return (
    <TabsContent value="installation" className="space-y-6">
      <Card className="rounded-md">
        <CardHeader>
          <CardTitle>Installation</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <TextField
            control={control}
            name="post_install"
            label="Post-install command"
            multiline
          />
          <StringListBuilder
            control={control}
            name="conda_channels"
            label="Conda channels"
            placeholder="conda-forge"
          />
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-3">
              <h3 className="text-sm font-semibold">Conda dependencies</h3>
              <ArrayActions
                label="Add conda dependency"
                onAdd={() =>
                  dependencies.append({ kind: "dependency", value: "" })
                }
              />
            </div>
            {dependencies.fields.length === 0 && (
              <p className="text-sm text-muted-foreground">
                No dependencies configured.
              </p>
            )}
            {dependencies.fields.map((field, index) => (
              <div
                key={field.id}
                className="grid gap-3 rounded-md border p-3 md:grid-cols-[180px_1fr_auto]"
              >
                <Controller
                  control={control}
                  name={`conda_dependencies.${index}.kind`}
                  render={({ field: select }) => (
                    <FieldShell label="Type">
                      <Select
                        value={select.value}
                        onValueChange={select.onChange}
                      >
                        <SelectTrigger className="w-full">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="dependency">Conda</SelectItem>
                          <SelectItem value="pip">Pip</SelectItem>
                        </SelectContent>
                      </Select>
                    </FieldShell>
                  )}
                />
                <TextField
                  control={control}
                  name={`conda_dependencies.${index}.value`}
                  label="Package"
                />
                <RowActions
                  index={index}
                  count={dependencies.fields.length}
                  onMove={dependencies.move}
                  onRemove={() => dependencies.remove(index)}
                />
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </TabsContent>
  )
}

function ParamDefaultField({
  control,
  index,
}: {
  control: Control<ToolFormData>
  index: number
}) {
  const type = useWatch({ control, name: `params.${index}.param_type` })
  if (type === "bool") {
    return (
      <FormField
        control={control}
        name={`params.${index}.default`}
        render={({ field }) => (
          <FormItem className="flex items-center gap-3">
            <FormControl>
              <Checkbox
                checked={Boolean(field.value)}
                onCheckedChange={field.onChange}
              />
            </FormControl>
            <FormLabel className="m-0">Default</FormLabel>
          </FormItem>
        )}
      />
    )
  }
  return (
    <TextField
      control={control}
      name={`params.${index}.default`}
      label="Default"
    />
  )
}

function ParamOptionsField({
  control,
  index,
}: {
  control: Control<ToolFormData>
  index: number
}) {
  const type = useWatch({ control, name: `params.${index}.param_type` })
  if (type !== "enum") return null
  return (
    <StringListBuilder
      control={control}
      name={`params.${index}.options`}
      label="Options"
      placeholder="option"
    />
  )
}

function ParamFileTypesField({
  control,
  index,
}: {
  control: Control<ToolFormData>
  index: number
}) {
  const type = useWatch({ control, name: `params.${index}.param_type` })
  if (type !== "file") return null
  return <FileTypeListBuilder control={control} paramIndex={index} />
}

function ParamVisibilityFields({
  control,
  index,
}: {
  control: Control<ToolFormData>
  index: number
}) {
  const params = useWatch({ control, name: "params" }) ?? []
  const operator = useWatch({
    control,
    name: `params.${index}.visible_if_operator`,
  })
  const dependencyName = useWatch({
    control,
    name: `params.${index}.visible_if_param`,
  })
  const dependencyOptions = params
    .filter((_, paramIndex) => paramIndex !== index)
    .map((param) => param.name)
    .filter(Boolean)
  const operatorValue = operator ?? "equals"
  const noValueOperators = new Set(["truthy", "falsy", "is_set", "is_empty"])
  const listValueOperators = new Set(["in", "not_in"])
  return (
    <div className="space-y-4 rounded-md border border-dashed p-4">
      <p className="text-sm font-medium">Visibility rule</p>
      <div className="grid gap-4 md:grid-cols-2">
        <FormField
          control={control}
          name={`params.${index}.visible_if_param`}
          render={({ field }) => (
            <FormItem>
              <FormLabel>Depends on</FormLabel>
              <Select value={field.value || ""} onValueChange={field.onChange}>
                <FormControl>
                  <SelectTrigger className="w-full">
                    <SelectValue placeholder="Select param" />
                  </SelectTrigger>
                </FormControl>
                <SelectContent>
                  {dependencyOptions.map((paramName) => (
                    <SelectItem key={paramName} value={paramName}>
                      {paramName}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <FormMessage />
            </FormItem>
          )}
        />
        <FormField
          control={control}
          name={`params.${index}.visible_if_operator`}
          render={({ field }) => (
            <FormItem>
              <FormLabel>Condition</FormLabel>
              <Select
                value={field.value || "equals"}
                onValueChange={field.onChange}
              >
                <FormControl>
                  <SelectTrigger className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                </FormControl>
                <SelectContent>
                  {paramVisibilityOperators.map((value) => (
                    <SelectItem key={value} value={value}>
                      {value}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <FormMessage />
            </FormItem>
          )}
        />
      </div>
      {dependencyName && !noValueOperators.has(operatorValue) && (
        <div>
          {listValueOperators.has(operatorValue) ? (
            <StringListBuilder
              control={control}
              name={`params.${index}.visible_if_value`}
              label="Condition values"
              placeholder="value"
            />
          ) : (
            <TextField
              control={control}
              name={`params.${index}.visible_if_value`}
              label="Condition value"
            />
          )}
        </div>
      )}
    </div>
  )
}

function InputsTab({
  control,
  tool,
}: {
  control: Control<ToolFormData>
  tool: ToolPublic
}) {
  const { user } = useAuth()
  const params = useFieldArray({ control, name: "params" })
  const setupFiles = useFieldArray({ control, name: "setup_files" })
  const timeline = useFieldArray({ control, name: "timeline" })
  const watchedParams = useWatch({ control, name: "params" }) ?? []
  const commandParams = useMemo(
    () => [
      ...watchedParams.map((param) => ({
        ...param,
        allowed_file_types: (param.allowed_file_types ?? []).map(
          (item) => item.value,
        ),
      })),
      // Always available to a command, whether or not the tool declares it.
      {
        name: "cpus",
        param_type: "int",
        description: "The CPUs this run reserved.",
      },
      // UI-only: highlight database references in the command editor.
      {
        name: "database",
        param_type: "database",
        description:
          "The selected database artifact when exactly one database is attached.",
      },
      {
        name: "databases",
        param_type: "database-map",
        description: "Selected databases by their /data/<name> mount name.",
      },
    ],
    [watchedParams],
  )
  return (
    <TabsContent value="inputs" className="space-y-6">
      <Card className="rounded-md">
        <CardHeader>
          <CardTitle>Execution</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <FormField
            control={control}
            name="command"
            render={({ field }) => (
              <FormItem>
                <FormLabel>Command</FormLabel>
                <FormControl>
                  <CommandField
                    value={String(field.value ?? "")}
                    onChange={field.onChange}
                    params={commandParams}
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />
          <div className="grid gap-4 md:grid-cols-3">
            <FormField
              control={control}
              name="min_cpus"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>Min CPUs</FormLabel>
                  <FormControl>
                    <Input
                      type="number"
                      min={1}
                      {...field}
                      onChange={(event) =>
                        field.onChange(
                          Number.parseInt(event.target.value, 10) || 0,
                        )
                      }
                    />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
            <FormField
              control={control}
              name="max_cpus"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>Max CPUs (optional)</FormLabel>
                  <FormControl>
                    <Input
                      type="number"
                      min={1}
                      {...field}
                      value={field.value ?? ""}
                      onChange={(event) =>
                        field.onChange(
                          Number.parseInt(event.target.value, 10) || null,
                        )
                      }
                    />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
            <FormField
              control={control}
              name="default_cpus"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>Default CPUs (optional)</FormLabel>
                  <FormControl>
                    <Input
                      type="number"
                      min={1}
                      {...field}
                      value={field.value ?? ""}
                      onChange={(event) =>
                        field.onChange(
                          Number.parseInt(event.target.value, 10) || null,
                        )
                      }
                    />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
          </div>
        </CardContent>
      </Card>
      <Card className="rounded-md">
        <CardHeader className="flex-row items-center justify-between">
          <CardTitle>Inputs</CardTitle>
          <ArrayActions
            label="Add param"
            onAdd={() =>
              params.append({
                name: "",
                param_type: "str",
                allowed_file_types: [],
                multiple: false,
                cpus_per_file: 0,
                description: "",
                default: null,
                options: [],
                required: false,
                visible_if_param: "",
                visible_if_operator: "equals",
                visible_if_value: "",
              })
            }
          />
        </CardHeader>
        <CardContent className="space-y-4">
          {params.fields.length === 0 && (
            <p className="text-sm text-muted-foreground">
              No params configured.
            </p>
          )}
          {params.fields.map((field, index) => (
            <div key={field.id} className="space-y-4 rounded-md border p-4">
              <div className="grid gap-4 md:grid-cols-[1fr_180px_auto]">
                <TextField
                  control={control}
                  name={`params.${index}.name`}
                  label="Name"
                />
                <Controller
                  control={control}
                  name={`params.${index}.param_type`}
                  render={({ field: select }) => (
                    <FieldShell label="Type">
                      <Select
                        value={select.value}
                        onValueChange={select.onChange}
                      >
                        <SelectTrigger className="w-full">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {paramTypes.map((type) => (
                            <SelectItem key={type} value={type}>
                              {type}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </FieldShell>
                  )}
                />
                <RowActions
                  index={index}
                  count={params.fields.length}
                  onMove={params.move}
                  onRemove={() => params.remove(index)}
                  removeLabel="Remove param"
                />
              </div>
              <div className="grid gap-4 md:grid-cols-2">
                <TextField
                  control={control}
                  name={`params.${index}.description`}
                  label="Description"
                />
                <ParamDefaultField control={control} index={index} />
              </div>
              <div className="flex flex-wrap gap-6">
                <BooleanField
                  control={control}
                  name={`params.${index}.required`}
                  label="Required"
                />
                <BooleanField
                  control={control}
                  name={`params.${index}.multiple`}
                  label="Multiple"
                />
                <FormField
                  control={control}
                  name={`params.${index}.cpus_per_file`}
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>CPUs per file (0 does not scale)</FormLabel>
                      <FormControl>
                        <Input
                          type="number"
                          min={0}
                          className="w-40"
                          {...field}
                          value={field.value ?? 0}
                          onChange={(event) => {
                            const parsed = Number.parseInt(
                              event.target.value,
                              10,
                            )
                            field.onChange(
                              Number.isNaN(parsed) ? 0 : Math.max(0, parsed),
                            )
                          }}
                        />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />
              </div>
              <div className="grid gap-6">
                <ParamOptionsField control={control} index={index} />
                <ParamFileTypesField control={control} index={index} />
                <ParamVisibilityFields control={control} index={index} />
              </div>
            </div>
          ))}
        </CardContent>
      </Card>
      <ToolDatabasesSection
        tool={tool}
        canManage={hasPermission(user, "tools:update")}
        canDetach={hasPermission(user, "tools:delete")}
        canReadDatabases={hasPermission(user, "databases:read")}
        canInstallVersion={hasPermission(user, "databases:update")}
      />
      <Card className="rounded-md">
        <CardHeader className="flex-row items-center justify-between">
          <CardTitle>Setup Files</CardTitle>
          <ArrayActions
            label="Add setup file"
            onAdd={() => setupFiles.append({ name: "", content: "" })}
          />
        </CardHeader>
        <CardContent className="space-y-4">
          {setupFiles.fields.length === 0 && (
            <p className="text-sm text-muted-foreground">
              No setup files configured.
            </p>
          )}
          {setupFiles.fields.map((field, index) => (
            <div key={field.id} className="space-y-4 rounded-md border p-4">
              <div className="grid gap-4 md:grid-cols-[1fr_auto]">
                <TextField
                  control={control}
                  name={`setup_files.${index}.name`}
                  label="Name"
                />
                <RowActions
                  index={index}
                  count={setupFiles.fields.length}
                  onMove={setupFiles.move}
                  onRemove={() => setupFiles.remove(index)}
                />
              </div>
              <TextField
                control={control}
                name={`setup_files.${index}.content`}
                label="Content"
                multiline
              />
            </div>
          ))}
        </CardContent>
      </Card>
      <Card className="rounded-md">
        <CardHeader className="flex-row items-center justify-between">
          <CardTitle>Timeline</CardTitle>
          <ArrayActions
            label="Add step"
            onAdd={() => timeline.append({ name: "", pattern: "" })}
          />
        </CardHeader>
        <CardContent className="space-y-4">
          <p className="text-sm text-muted-foreground">
            Steps run in order. A step starts running when its pattern appears
            in the run's logs — e.g. a line like "starting X analysis" begins
            the X analysis step — and stays active until the next step's pattern
            appears or the run ends. Patterns are matched case-insensitively as
            regular expressions.
          </p>
          {timeline.fields.length === 0 && (
            <p className="text-sm text-muted-foreground">
              No timeline steps configured.
            </p>
          )}
          {timeline.fields.map((field, index) => (
            <div
              key={field.id}
              className="grid gap-4 rounded-md border p-4 md:grid-cols-[1fr_1.5fr_auto]"
            >
              <TextField
                control={control}
                name={`timeline.${index}.name`}
                label="Name"
              />
              <TextField
                control={control}
                name={`timeline.${index}.pattern`}
                label="Log pattern"
              />
              <RowActions
                index={index}
                count={timeline.fields.length}
                onMove={timeline.move}
                onRemove={() => timeline.remove(index)}
              />
            </div>
          ))}
        </CardContent>
      </Card>
    </TabsContent>
  )
}

function TargetTypeField({
  control,
  index,
}: {
  control: Control<ToolFormData>
  index: number
}) {
  return (
    <FormField
      control={control}
      name={`targets.${index}.target_type`}
      render={({ field }) => (
        <FormItem>
          <FormLabel>Target type</FormLabel>
          <Select
            value={field.value || "unknown"}
            onValueChange={field.onChange}
          >
            <FormControl>
              <SelectTrigger className="w-full">
                <SelectValue placeholder="Select target type" />
              </SelectTrigger>
            </FormControl>
            <SelectContent>
              {fileTypes.map((type) => (
                <SelectItem key={type} value={type}>
                  {type}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <FormMessage />
        </FormItem>
      )}
    />
  )
}

function OutputsTab({ control }: { control: Control<ToolFormData> }) {
  const targets = useFieldArray({ control, name: "targets" })
  const rows = useWatch({ control, name: "targets" })
  return (
    <TabsContent value="outputs" className="space-y-6">
      <Card className="rounded-md">
        <CardHeader className="flex-row items-center justify-between">
          <CardTitle>Targets</CardTitle>
          <ArrayActions
            label="Add target"
            onAdd={() =>
              targets.append({
                path: "",
                target_type: "unknown",
                required: true,
                group: false,
                name: "",
              })
            }
          />
        </CardHeader>
        <CardContent className="space-y-4">
          {targets.fields.length === 0 && (
            <p className="text-sm text-muted-foreground">
              No targets configured.
            </p>
          )}
          {targets.fields.map((field, index) => (
            <div key={field.id} className="grid gap-4 rounded-md border p-4">
              <div className="grid gap-4 md:grid-cols-[1fr_1fr_auto]">
                <TextField
                  control={control}
                  name={`targets.${index}.path`}
                  label="Path"
                />
                <TargetTypeField control={control} index={index} />
                <div className="space-y-3">
                  <BooleanField
                    control={control}
                    name={`targets.${index}.required`}
                    label="Required"
                  />
                  <BooleanField
                    control={control}
                    name={`targets.${index}.group`}
                    label="Group"
                  />
                  <RowActions
                    index={index}
                    count={targets.fields.length}
                    onMove={targets.move}
                    onRemove={() => targets.remove(index)}
                  />
                </div>
              </div>
              {rows?.[index]?.group && (
                <TextField
                  control={control}
                  name={`targets.${index}.name`}
                  label="Group name"
                  description="Every matched file is added to this group."
                />
              )}
            </div>
          ))}
        </CardContent>
      </Card>
    </TabsContent>
  )
}

function AdminTab({ control }: { control: Control<ToolFormData> }) {
  return (
    <TabsContent value="admin">
      <Card className="rounded-md">
        <CardHeader>
          <CardTitle>Admin</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-4 md:grid-cols-2">
          <BooleanField control={control} name="enabled" label="Tool enabled" />
          <BooleanField
            control={control}
            name="llm_summary_enabled"
            label="AI summary enabled"
          />
          <FormField
            control={control}
            name="network"
            render={({ field }) => (
              <FormItem>
                <FormLabel>Network access</FormLabel>
                <Select value={field.value} onValueChange={field.onChange}>
                  <FormControl>
                    <SelectTrigger className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                  </FormControl>
                  <SelectContent>
                    {NETWORK_OPTIONS.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <p className="text-muted-foreground text-xs">
                  {
                    NETWORK_OPTIONS.find(
                      (option) => option.value === field.value,
                    )?.hint
                  }
                </p>
                <FormMessage />
              </FormItem>
            )}
          />
          <FormField
            control={control}
            name="status"
            render={({ field }) => (
              <FormItem>
                <FormLabel>Status</FormLabel>
                <Select value={field.value} onValueChange={field.onChange}>
                  <FormControl>
                    <SelectTrigger className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                  </FormControl>
                  <SelectContent>
                    {toolStatuses.map((status) => (
                      <SelectItem key={status} value={status}>
                        {status}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <FormMessage />
              </FormItem>
            )}
          />
          <FormField
            control={control}
            name="favourited_count"
            render={({ field }) => (
              <FormItem>
                <FormLabel>Favourited count</FormLabel>
                <FormControl>
                  <Input
                    type="number"
                    min={0}
                    {...field}
                    onChange={(event) =>
                      field.onChange(
                        Number.parseInt(event.target.value, 10) || 0,
                      )
                    }
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />
          <FormField
            control={control}
            name="run_count"
            render={({ field }) => (
              <FormItem>
                <FormLabel>Run count</FormLabel>
                <FormControl>
                  <Input
                    type="number"
                    min={0}
                    {...field}
                    onChange={(event) =>
                      field.onChange(
                        Number.parseInt(event.target.value, 10) || 0,
                      )
                    }
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />
          <div className="md:col-span-2">
            <TextField
              control={control}
              name="installation_log"
              label="Installation log"
              multiline
            />
          </div>
        </CardContent>
      </Card>
    </TabsContent>
  )
}

function ToolEditor() {
  const { name } = Route.useParams()
  const { version } = Route.useSearch()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const [jsonOpen, setJsonOpen] = useState(false)
  const [jsonConfig, setJsonConfig] = useState("")
  const [jsonError, setJsonError] = useState<string | null>(null)
  const {
    data: tool,
    isError,
    isPending,
  } = useQuery({
    ...readToolByNameOptions({
      path: { tool_name: name },
      query: version ? { version } : {},
    }),
  })

  const form = useForm<ToolFormData>({
    resolver: zodResolver(formSchema),
    mode: "onBlur",
    criteriaMode: "all",
    values: tool ? defaultValues(tool) : undefined,
  })

  useEffect(() => {
    if (tool) form.reset(defaultValues(tool))
  }, [form, tool])

  const mutation = useMutation({
    ...updateToolMutation(),
    onSuccess: (updatedTool) => {
      queryClient.invalidateQueries({
        queryKey: readToolByNameQueryKey({ path: { tool_name: name } }),
      })
      queryClient.invalidateQueries({
        queryKey: readToolByNameQueryKey({
          path: { tool_name: updatedTool.name },
        }),
      })
      queryClient.invalidateQueries({ queryKey: readToolsQueryKey() })
      showSuccessToast("Tool updated successfully")
      navigate({
        to: "/tools/$name",
        params: { name: updatedTool.name },
        search: { version: updatedTool.version ?? "" },
        resetScroll: true,
      })
    },
    onError: (error) => {
      handleError(error, showErrorToast)
      if (jsonOpen) handleError(error, setJsonError)
    },
  })

  const onJsonOpenChange = (open: boolean) => {
    if (mutation.isPending) return
    if (open) {
      setJsonConfig(
        JSON.stringify(
          {
            ...buildToolUpdate(form.getValues()),
            data: buildDataRefs(tool?.data ?? []),
          },
          null,
          2,
        ),
      )
      setJsonError(null)
    }
    setJsonOpen(open)
  }

  const onSubmitJson = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!tool || mutation.isPending) return

    let parsed: unknown
    try {
      parsed = JSON.parse(jsonConfig)
    } catch (error) {
      setJsonError(
        error instanceof Error
          ? `Invalid JSON: ${error.message}`
          : "Invalid JSON",
      )
      return
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      setJsonError("JSON must be an object.")
      return
    }
    const data = parsed as Record<string, unknown>
    for (const key of ["name", "command"] as const) {
      if (typeof data[key] !== "string" || !data[key].trim()) {
        setJsonError(`JSON must include a non-empty '${key}'.`)
        return
      }
    }

    // Keep the API representation intact; the server validates nested config.
    setJsonError(null)
    mutation.mutate({
      path: { tool_id: tool.id },
      body: data as ToolUpdate,
    })
  }

  const onSubmit: SubmitHandler<ToolFormData> = (data) => {
    if (!tool) return
    mutation.mutate({
      path: { tool_id: tool.id },
      body: buildToolUpdate(data),
    })
  }

  if (isError) {
    return (
      <div className="w-full px-4 py-8 md:px-6 lg:px-8">
        <h1 className="text-3xl font-bold">Tool Not Found</h1>
        <p>The requested tool could not be found.</p>
      </div>
    )
  }

  if (isPending || !tool) {
    return (
      <div className="w-full px-4 py-8 md:px-6 lg:px-8">
        <h1 className="text-3xl font-bold">Loading editor...</h1>
      </div>
    )
  }

  return (
    <div className="w-full px-4 py-6 md:px-6 lg:px-8 xl:px-12">
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <div>
          <Button variant="ghost" asChild className="mb-2 px-0">
            <RouterLink
              to="/tools/$name"
              params={{ name }}
              search={{ version }}
            >
              <ArrowLeft />
              Back
            </RouterLink>
          </Button>
          <h1 className="text-4xl font-bold">Edit {tool.name}</h1>
        </div>
        <div className="flex flex-wrap gap-2">
          <Dialog open={jsonOpen} onOpenChange={onJsonOpenChange}>
            <DialogTrigger asChild>
              <Button
                type="button"
                variant="outline"
                disabled={mutation.isPending}
              >
                <Braces />
                Edit JSON config
              </Button>
            </DialogTrigger>
            <DialogContent
              className="max-h-[90dvh] overflow-y-auto sm:max-w-4xl"
              showCloseButton={!mutation.isPending}
            >
              <DialogHeader>
                <DialogTitle>Edit JSON config</DialogTitle>
                <DialogDescription>
                  Edit the raw tool configuration, including unsaved form
                  changes. Save JSON saves directly to the tool. Cancel discards
                  only JSON edits.
                </DialogDescription>
              </DialogHeader>
              <form onSubmit={onSubmitJson} className="grid min-w-0 gap-4">
                <label
                  htmlFor="tool-json-config"
                  className="text-sm font-medium"
                >
                  Tool JSON config
                </label>
                <Textarea
                  id="tool-json-config"
                  className="h-[55dvh] min-h-64 resize-y font-mono text-sm"
                  value={jsonConfig}
                  onChange={(event) => {
                    setJsonConfig(event.target.value)
                    setJsonError(null)
                  }}
                  spellCheck={false}
                  autoCapitalize="off"
                  autoCorrect="off"
                  disabled={mutation.isPending}
                  aria-invalid={Boolean(jsonError)}
                  aria-describedby={jsonError ? "tool-json-error" : undefined}
                />
                {jsonError && (
                  <p
                    id="tool-json-error"
                    role="alert"
                    className="text-sm text-destructive"
                  >
                    {jsonError}
                  </p>
                )}
                <DialogFooter>
                  <Button
                    type="button"
                    variant="outline"
                    disabled={mutation.isPending}
                    onClick={() => onJsonOpenChange(false)}
                  >
                    Cancel
                  </Button>
                  <LoadingButton type="submit" loading={mutation.isPending}>
                    Save JSON
                  </LoadingButton>
                </DialogFooter>
              </form>
            </DialogContent>
          </Dialog>
          <Button variant="outline" asChild>
            <RouterLink
              to="/tools/$name"
              params={{ name }}
              search={{ version }}
            >
              Cancel
            </RouterLink>
          </Button>
          <LoadingButton
            type="submit"
            form="tool-editor-form"
            loading={mutation.isPending}
          >
            Save
          </LoadingButton>
        </div>
      </div>
      <Form {...form}>
        <form id="tool-editor-form" onSubmit={form.handleSubmit(onSubmit)}>
          <Tabs defaultValue="details" className="w-full">
            <TabsList className="mb-4 flex h-auto w-full flex-wrap justify-start">
              <TabsTrigger value="details">Details</TabsTrigger>
              <TabsTrigger value="installation">Installation</TabsTrigger>
              <TabsTrigger value="inputs">Inputs</TabsTrigger>
              <TabsTrigger value="outputs">Outputs</TabsTrigger>
              <TabsTrigger value="admin">Admin</TabsTrigger>
            </TabsList>
            <DetailsTab control={form.control} />
            <InstallationTab control={form.control} />
            <InputsTab control={form.control} tool={tool} />
            <OutputsTab control={form.control} />
            <AdminTab control={form.control} />
          </Tabs>
        </form>
      </Form>
    </div>
  )
}

export default ToolEditor
