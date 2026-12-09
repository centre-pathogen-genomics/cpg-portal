import {
  useMutation,
  useQueryClient,
  useSuspenseQuery,
} from "@tanstack/react-query"
import { Plus, Trash2 } from "lucide-react"
import { type FormEvent, Suspense, useState } from "react"

import { AllowlistService, type SignupAllowlistEntryPublic } from "@/client"
import {
  readSignupAllowlistOptions,
  readSignupAllowlistQueryKey,
} from "@/client/@tanstack/react-query.gen"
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
import useCustomToast from "@/hooks/useCustomToast"
import { handleError, humanReadableDate } from "@/utils"

function describePattern(pattern: string): string {
  if (pattern.startsWith("@")) return `Any address at ${pattern.slice(1)}`
  if (pattern.includes("*")) return `Domains matching ${pattern}`
  if (pattern.startsWith("."))
    return `Any address at ${pattern.slice(1)} or its subdomains`
  return "This mailbox (including +tags)"
}

function AddEntryForm() {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const [pattern, setPattern] = useState("")
  const [note, setNote] = useState("")
  const [confirmOpen, setConfirmOpen] = useState(false)

  const mutation = useMutation({
    mutationFn: () =>
      AllowlistService.createSignupAllowlistEntry({
        body: { pattern: pattern.trim(), note: note || null },
        throwOnError: true,
      }),
    onSuccess: (response) => {
      showSuccessToast(`${response.data.pattern} added to the allowlist`)
      setPattern("")
      setNote("")
      setConfirmOpen(false)
      queryClient.invalidateQueries({ queryKey: readSignupAllowlistQueryKey() })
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
    // nobody here controls (.edu, *.org), so it needs an explicit confirmation.
    if (trimmed.startsWith(".") || trimmed.includes("*")) setConfirmOpen(true)
    else mutation.mutate()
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
          placeholder="alice@uni.edu, @uni.edu, .uni.edu or *.edu"
          aria-label="Allowlist pattern"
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

function AllowlistTable() {
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const { data } = useSuspenseQuery(readSignupAllowlistOptions())
  const [toDelete, setToDelete] = useState<SignupAllowlistEntryPublic | null>(
    null,
  )

  const deleteMutation = useMutation({
    mutationFn: (entry: SignupAllowlistEntryPublic) =>
      AllowlistService.deleteSignupAllowlistEntry({
        path: { entry_id: entry.id },
        throwOnError: true,
      }),
    onSuccess: (_, entry) => {
      showSuccessToast(`${entry.pattern} removed from the allowlist`)
      setToDelete(null)
      queryClient.invalidateQueries({ queryKey: readSignupAllowlistQueryKey() })
    },
    onError: (error) => handleError(error, showErrorToast),
  })

  if (data.data.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        The allowlist is empty: every new signup waits for approval.
      </p>
    )
  }

  return (
    <>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Pattern</TableHead>
            <TableHead>Matches</TableHead>
            <TableHead>Note</TableHead>
            <TableHead>Added</TableHead>
            <TableHead>
              <span className="sr-only">Actions</span>
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {data.data.map((entry) => (
            <TableRow key={entry.id}>
              <TableCell className="font-mono">{entry.pattern}</TableCell>
              <TableCell className="text-muted-foreground">
                {describePattern(entry.pattern)}
              </TableCell>
              <TableCell className="text-muted-foreground">
                {entry.note}
              </TableCell>
              <TableCell>{humanReadableDate(entry.created_at)}</TableCell>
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
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <ConfirmationDialog
        open={toDelete !== null}
        onOpenChange={(open) => {
          if (!open) setToDelete(null)
        }}
        title="Remove allowlist entry"
        description={`New signups matching ${toDelete?.pattern} will need approval. Existing accounts are not affected.`}
        confirmLabel="Remove"
        pending={deleteMutation.isPending}
        onConfirm={() => toDelete && deleteMutation.mutate(toDelete)}
      />
    </>
  )
}

export default function SignupAllowlistPanel() {
  return (
    <section>
      <div className="mb-5">
        <h2 className="text-2xl font-bold">Signup allowlist</h2>
        <p className="text-sm text-muted-foreground">
          Self-signups matching an entry are activated once they confirm their
          email. Everyone else waits for approval under Users.
        </p>
      </div>
      <AddEntryForm />
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <AllowlistTable />
      </Suspense>
    </section>
  )
}
