import {
  keepPreviousData,
  type QueryKey,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query"
import { Link } from "@tanstack/react-router"
import { Plus, Trash2 } from "lucide-react"
import { type FormEvent, useDeferredValue, useState } from "react"

import {
  AllowlistService,
  BlocklistService,
  type SignupAllowlistEntryPublic,
  type SignupBlocklistEntryPublic,
} from "@/client"
import {
  readSignupAllowlistOptions,
  readSignupAllowlistQueryKey,
  readSignupBlocklistOptions,
  readSignupBlocklistQueryKey,
} from "@/client/@tanstack/react-query.gen"
import { AdminSectionHeader } from "@/components/Admin/shared"
import { ConfirmationDialog } from "@/components/Common/ConfirmationDialog"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { LoadingButton } from "@/components/ui/loading-button"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import useAuth from "@/hooks/useAuth"
import useCustomToast from "@/hooks/useCustomToast"
import { hasPermission } from "@/lib/permissions"
import { handleError, humanReadableDate } from "@/utils"

type PatternEntry = SignupAllowlistEntryPublic | SignupBlocklistEntryPublic

interface PatternConfig {
  heading: string
  description: string
  placeholder: string
  emptyMessage: string
  describeRemoval: (pattern: string | undefined) => string
  addToast: (pattern: string) => string
  removeToast: (pattern: string) => string
  confirmSuffix: boolean
  queryKey: () => QueryKey
  create: (pattern: string, note: string | null) => Promise<PatternEntry>
  remove: (id: string) => Promise<unknown>
}

const CONFIG: Record<"allow" | "block", PatternConfig> = {
  allow: {
    heading: "Signup allowlist",
    description:
      "Self-signups matching an entry are activated once they confirm their email, even if the blocklist also matches. Everyone else activates on confirmation unless the blocklist holds them for approval.",
    placeholder: "alice@uni.edu, @uni.edu, .uni.edu or *.edu",
    emptyMessage:
      "The allowlist is empty: confirmed signups activate unless the blocklist holds them for approval.",
    describeRemoval: (pattern) =>
      `New signups matching ${pattern} will no longer bypass the blocklist. Existing accounts are not affected.`,
    addToast: (pattern) => `${pattern} added to the allowlist`,
    removeToast: (pattern) => `${pattern} removed from the allowlist`,
    confirmSuffix: true,
    queryKey: readSignupAllowlistQueryKey,
    create: async (pattern, note) =>
      (
        await AllowlistService.createSignupAllowlistEntry({
          body: { pattern, note },
          throwOnError: true,
        })
      ).data,
    remove: async (id) =>
      AllowlistService.deleteSignupAllowlistEntry({
        path: { entry_id: id },
        throwOnError: true,
      }),
  },
  block: {
    heading: "Signup blocklist",
    description:
      "Self-signups matching an entry wait for admin approval, even after confirming their email. Allowlist entries still activate.",
    placeholder: "spam.example, @spam.example, .spam.example or *.spam.example",
    emptyMessage:
      "The blocklist is empty: confirmed signups activate without approval.",
    describeRemoval: (pattern) =>
      `New signups matching ${pattern} will no longer be held for approval.`,
    addToast: (pattern) => `${pattern} added to the blocklist`,
    removeToast: (pattern) => `${pattern} removed from the blocklist`,
    confirmSuffix: false,
    queryKey: readSignupBlocklistQueryKey,
    create: async (pattern, note) =>
      (
        await BlocklistService.createSignupBlocklistEntry({
          body: { pattern, note },
          throwOnError: true,
        })
      ).data,
    remove: async (id) =>
      BlocklistService.deleteSignupBlocklistEntry({
        path: { entry_id: id },
        throwOnError: true,
      }),
  },
}

const PAGE = 100

function describePattern(pattern: string): string {
  if (pattern.startsWith("@")) return `Any address at ${pattern.slice(1)}`
  if (pattern.includes("*")) return `Domains matching ${pattern}`
  if (pattern.startsWith("."))
    return `Any address at ${pattern.slice(1)} or its subdomains`
  return "This mailbox (including +tags)"
}

function AddEntryForm({ config }: { config: PatternConfig }) {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const [pattern, setPattern] = useState("")
  const [note, setNote] = useState("")
  const [confirmOpen, setConfirmOpen] = useState(false)

  const mutation = useMutation({
    mutationFn: () => config.create(pattern.trim(), note || null),
    onSuccess: (entry) => {
      showSuccessToast(config.addToast(entry.pattern))
      setPattern("")
      setNote("")
      setConfirmOpen(false)
      queryClient.invalidateQueries({ queryKey: config.queryKey() })
    },
    onError: (error) => {
      setConfirmOpen(false)
      handleError(error, showErrorToast)
    },
  })

  const trimmed = pattern.trim()
  const submit = (event: FormEvent) => {
    event.preventDefault()
    // A suffix or wildcard admits every address under it, including domains
    // nobody here controls (.edu, *.org), so it needs an explicit
    // confirmation when it opens accounts up. Blocklist entries only restrict.
    if (
      config.confirmSuffix &&
      (trimmed.startsWith(".") || trimmed.includes("*"))
    ) {
      setConfirmOpen(true)
    } else mutation.mutate()
  }

  return (
    <>
      <form
        onSubmit={submit}
        className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center"
      >
        <Input
          className="sm:w-[320px]"
          value={pattern}
          onChange={(event) => setPattern(event.target.value)}
          placeholder={config.placeholder}
          aria-label={`${config.heading} pattern`}
          required
        />
        <Input
          className="sm:w-[280px]"
          value={note}
          onChange={(event) => setNote(event.target.value)}
          placeholder="Note (optional)"
          aria-label="Note"
          maxLength={255}
        />
        <LoadingButton type="submit" loading={mutation.isPending}>
          <Plus />
          Add
        </LoadingButton>
      </form>
      <ConfirmationDialog
        open={confirmOpen}
        onOpenChange={setConfirmOpen}
        title="Allow a whole domain suffix?"
        description={
          <p>
            <strong>{trimmed}</strong> lets anyone with an address matching it
            activate an account without approval. Broad patterns such as .edu,
            *.edu or .org admit people you have never heard of; anyone can
            register a .org domain.
          </p>
        }
        confirmLabel="Allow pattern"
        confirmVariant="default"
        pending={mutation.isPending}
        onConfirm={() => mutation.mutate()}
      />
    </>
  )
}

function PatternTable({
  config,
  entries,
  total,
  skip,
  limit,
  query,
  onQuery,
  onSkip,
  canDelete,
}: {
  config: PatternConfig
  entries: PatternEntry[]
  total: number
  skip: number
  limit: number
  query: string
  onQuery: (value: string) => void
  onSkip: (value: number) => void
  canDelete: boolean
}) {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const [toDelete, setToDelete] = useState<PatternEntry | null>(null)

  const deleteMutation = useMutation({
    mutationFn: (entry: PatternEntry) => config.remove(entry.id),
    onSuccess: (_, entry) => {
      showSuccessToast(config.removeToast(entry.pattern))
      setToDelete(null)
      queryClient.invalidateQueries({ queryKey: config.queryKey() })
    },
    onError: (error) => handleError(error, showErrorToast),
  })

  return (
    <>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <Input
          className="sm:w-[320px]"
          value={query}
          onChange={(event) => onQuery(event.target.value)}
          placeholder="Filter patterns"
          aria-label={`Filter ${config.heading}`}
        />
        <span className="text-sm text-muted-foreground">
          {total} pattern{total === 1 ? "" : "s"}
        </span>
      </div>
      {entries.length === 0 ? (
        <div className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">
          {query ? `No patterns match “${query}”.` : config.emptyMessage}
        </div>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Pattern</TableHead>
              <TableHead>Matches</TableHead>
              <TableHead>Note</TableHead>
              <TableHead>Added</TableHead>
              {canDelete && (
                <TableHead>
                  <span className="sr-only">Actions</span>
                </TableHead>
              )}
            </TableRow>
          </TableHeader>
          <TableBody>
            {entries.map((entry) => (
              <TableRow key={entry.id}>
                <TableCell className="font-mono text-xs sm:text-sm">
                  {entry.pattern}
                </TableCell>
                <TableCell className="text-muted-foreground">
                  {describePattern(entry.pattern)}
                </TableCell>
                <TableCell
                  className="max-w-[280px] truncate text-muted-foreground"
                  title={entry.note ?? undefined}
                >
                  {entry.note}
                </TableCell>
                <TableCell>{humanReadableDate(entry.created_at)}</TableCell>
                {canDelete && (
                  <TableCell className="text-right">
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      aria-label={`Remove ${entry.pattern}`}
                      onClick={() => setToDelete(entry)}
                    >
                      <Trash2 />
                    </Button>
                  </TableCell>
                )}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {total > limit && (
        <div className="mt-3 flex items-center justify-between gap-3">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={skip === 0}
            onClick={() => onSkip(Math.max(0, skip - limit))}
          >
            Previous
          </Button>
          <span className="text-sm text-muted-foreground">
            {skip + 1}–{Math.min(skip + entries.length, total)} of {total}
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={skip + limit >= total}
            onClick={() => onSkip(skip + limit)}
          >
            Next
          </Button>
        </div>
      )}
      <ConfirmationDialog
        open={toDelete !== null}
        onOpenChange={(open) => {
          if (!open) setToDelete(null)
        }}
        title="Remove entry"
        description={config.describeRemoval(toDelete?.pattern)}
        confirmLabel="Remove"
        pending={deleteMutation.isPending}
        onConfirm={() => toDelete && deleteMutation.mutate(toDelete)}
      />
    </>
  )
}

function AllowlistTable({ canDelete }: { canDelete: boolean }) {
  const [skip, setSkip] = useState(0)
  const [query, setQuery] = useState("")
  const deferredQuery = useDeferredValue(query)
  const { data } = useQuery({
    ...readSignupAllowlistOptions({
      query: { skip, limit: PAGE, q: deferredQuery || undefined },
    }),
    // Keep the current page visible while the next one loads.
    placeholderData: keepPreviousData,
  })
  if (!data) {
    return <p className="text-sm text-muted-foreground">Loading…</p>
  }
  return (
    <PatternTable
      config={CONFIG.allow}
      entries={data.data}
      total={data.count}
      skip={skip}
      limit={PAGE}
      query={query}
      onQuery={(value) => {
        setQuery(value)
        setSkip(0)
      }}
      onSkip={setSkip}
      canDelete={canDelete}
    />
  )
}

function BlocklistTable({ canDelete }: { canDelete: boolean }) {
  const [skip, setSkip] = useState(0)
  const [query, setQuery] = useState("")
  const deferredQuery = useDeferredValue(query)
  const { data } = useQuery({
    ...readSignupBlocklistOptions({
      query: { skip, limit: PAGE, q: deferredQuery || undefined },
    }),
    // Keep the current page visible while the next one loads.
    placeholderData: keepPreviousData,
  })
  if (!data) {
    return <p className="text-sm text-muted-foreground">Loading…</p>
  }
  return (
    <PatternTable
      config={CONFIG.block}
      entries={data.data}
      total={data.count}
      skip={skip}
      limit={PAGE}
      query={query}
      onQuery={(value) => {
        setQuery(value)
        setSkip(0)
      }}
      onSkip={setSkip}
      canDelete={canDelete}
    />
  )
}

export default function SignupPatternPanel({
  mode,
}: {
  mode: "allow" | "block"
}) {
  const { user } = useAuth()
  const config = CONFIG[mode]
  const resource = mode === "allow" ? "signup_allowlist" : "signup_blocklist"
  const canCreate = hasPermission(user, `${resource}:create`)
  const canDelete = hasPermission(user, `${resource}:delete`)
  const canReadAllowlist = hasPermission(user, "signup_allowlist:read")
  const canReadBlocklist = hasPermission(user, "signup_blocklist:read")

  return (
    <section className="mt-6">
      <AdminSectionHeader
        title={config.heading}
        description={config.description}
        actions={
          canReadAllowlist &&
          canReadBlocklist && (
            <nav
              className="inline-flex rounded-lg border bg-muted/40 p-1"
              aria-label="Signup lists"
            >
              <Link
                to="/admin/signup/allowlist"
                className="rounded-md px-3 py-1.5 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground"
                activeProps={{
                  className:
                    "rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground shadow-sm",
                  "aria-current": "page",
                }}
              >
                Allowlist
              </Link>
              <Link
                to="/admin/signup/blocklist"
                className="rounded-md px-3 py-1.5 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground"
                activeProps={{
                  className:
                    "rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground shadow-sm",
                  "aria-current": "page",
                }}
              >
                Blocklist
              </Link>
            </nav>
          )
        }
      />
      {canCreate && <AddEntryForm config={config} />}
      {mode === "allow" ? (
        <AllowlistTable canDelete={canDelete} />
      ) : (
        <BlocklistTable canDelete={canDelete} />
      )}
    </section>
  )
}
