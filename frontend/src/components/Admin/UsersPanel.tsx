import {
  useMutation,
  useQueryClient,
  useSuspenseQuery,
} from "@tanstack/react-query"
import { getRouteApi } from "@tanstack/react-router"
import type { ColumnDef } from "@tanstack/react-table"
import { Eye, MoreVertical, Search, Trash2 } from "lucide-react"
import { Suspense, useCallback, useMemo, useState } from "react"

import { type UserPublic, UsersService } from "@/client"
import {
  getSystemStatsQueryKey,
  readUsersOptions,
  readUsersQueryKey,
} from "@/client/@tanstack/react-query.gen"
import AddUser from "@/components/Admin/AddUser"
import {
  columns,
  type UserTableData,
  userStatus,
} from "@/components/Admin/columns"
import DetailPanel from "@/components/Admin/DetailPanel"
import type { DrilldownSelection } from "@/components/Admin/shared"
import { ConfirmationDialog } from "@/components/Common/ConfirmationDialog"
import { DataTable } from "@/components/Common/DataTable"
import PendingUsers from "@/components/Pending/PendingUsers"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import useAuth from "@/hooks/useAuth"
import useCustomToast from "@/hooks/useCustomToast"
import { hasPermission } from "@/lib/permissions"

function getUsersQueryOptions() {
  // The table filters and searches in the browser, so it needs the whole user
  // list. Past ~10k accounts this has to become a server-side search.
  return readUsersOptions({ query: { skip: 0, limit: 10000 } })
}

export const USER_STATUS_FILTERS = [
  "all",
  "active",
  "inactive",
  "pending",
  "unconfirmed",
] as const
export type UserStatusFilter = (typeof USER_STATUS_FILTERS)[number]

const usersRoute = getRouteApi("/_layout/admin/users")

function UsersTableContent({
  onSelectUser,
}: {
  onSelectUser: (user: UserPublic) => void
}) {
  const { user: currentUser } = useAuth()
  const queryClient = useQueryClient()
  const showToast = useCustomToast()
  const canStats = hasPermission(currentUser, "stats:read")
  const canDelete = hasPermission(currentUser, "users:delete")
  const [search, setSearch] = useState("")
  const { status: initialStatus } = usersRoute.useSearch()
  const [statusFilter, setStatusFilter] = useState<UserStatusFilter>(
    initialStatus ?? "all",
  )
  const [deleteVisibleOpen, setDeleteVisibleOpen] = useState(false)
  const [visibleTableUsers, setVisibleTableUsers] = useState<UserTableData[]>(
    [],
  )
  const { data: users } = useSuspenseQuery(getUsersQueryOptions())
  const tableData: UserTableData[] = useMemo(
    () =>
      users.data.map((user: UserPublic) => ({
        ...user,
        isCurrentUser: currentUser?.id === user.id,
      })),
    [currentUser?.id, users.data],
  )
  const filteredTableData = useMemo(() => {
    const query = search.trim().toLowerCase()
    return tableData.filter((user) => {
      const status = userStatus(user)
      if (statusFilter === "inactive" && status === "active") return false
      if (
        statusFilter !== "all" &&
        statusFilter !== "inactive" &&
        statusFilter !== status
      )
        return false
      if (!query) return true
      const role = user.is_superuser ? "superuser" : "user"
      return [user.full_name ?? "", user.email, role, status].some((value) =>
        value.toLowerCase().includes(query),
      )
    })
  }, [search, statusFilter, tableData])
  const deletableVisibleUsers = visibleTableUsers.filter(
    (user) => user.id !== currentUser?.id,
  )
  const updateVisibleTableUsers = useCallback((nextUsers: UserTableData[]) => {
    setVisibleTableUsers((currentUsers) => {
      const currentIds = currentUsers.map((user) => user.id).join(",")
      const nextIds = nextUsers.map((user) => user.id).join(",")
      return currentIds === nextIds ? currentUsers : nextUsers
    })
  }, [])
  const bulkDeleteMutation = useMutation({
    mutationFn: async (usersToDelete: UserTableData[]) => {
      await Promise.all(
        usersToDelete.map((user) =>
          UsersService.deleteUser({
            path: { user_id: user.id },
            throwOnError: true,
          }),
        ),
      )
    },
    onSuccess: (_, usersToDelete) => {
      showToast(
        "Success",
        `Deleted ${usersToDelete.length} user${
          usersToDelete.length === 1 ? "" : "s"
        }.`,
        "success",
      )
      setDeleteVisibleOpen(false)
      queryClient.invalidateQueries({ queryKey: readUsersQueryKey() })
      queryClient.invalidateQueries({ queryKey: getSystemStatsQueryKey() })
    },
    onError: () => {
      showToast("Error", "Failed to delete visible users.", "error")
    },
  })
  const deleteVisibleUsers = () => {
    bulkDeleteMutation.mutate(deletableVisibleUsers)
  }
  const tableColumns = useMemo<ColumnDef<UserTableData>[]>(() => {
    if (!canStats) return columns
    return [
      ...columns,
      {
        id: "stats",
        enableSorting: false,
        header: () => <span className="sr-only">Stats</span>,
        cell: ({ row }) => (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => onSelectUser(row.original)}
          >
            <Eye />
            Stats
          </Button>
        ),
      },
    ]
  }, [canStats, onSelectUser])
  return (
    <>
      <div className="mb-4 flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
        <div className="flex w-full flex-col gap-3 sm:flex-row sm:items-center">
          <div className="relative w-full sm:w-[280px]">
            <Search className="absolute top-2.5 left-3 h-4 w-4 text-muted-foreground" />
            <Input
              className="pl-9"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Search users"
              aria-label="Search users"
            />
          </div>
          <select
            className="h-9 w-full rounded-md border bg-background px-3 sm:w-[180px]"
            value={statusFilter}
            onChange={(event) =>
              setStatusFilter(event.target.value as UserStatusFilter)
            }
            aria-label="Filter users by status"
          >
            <option value="all">All statuses</option>
            <option value="active">Active</option>
            <option value="inactive">Inactive</option>
            <option value="pending">Awaiting approval</option>
            <option value="unconfirmed">Email unconfirmed</option>
          </select>
        </div>
        {canDelete && (
          <div className="flex items-center gap-3 sm:justify-end">
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  type="button"
                  variant="outline"
                  size="icon"
                  aria-label="User bulk actions"
                >
                  <MoreVertical className="size-4" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem
                  variant="destructive"
                  disabled={deletableVisibleUsers.length === 0}
                  onSelect={() => setDeleteVisibleOpen(true)}
                >
                  <Trash2 />
                  Delete Visible ({deletableVisibleUsers.length})
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        )}
      </div>
      <ConfirmationDialog
        open={deleteVisibleOpen}
        onOpenChange={setDeleteVisibleOpen}
        title="Delete Visible Users"
        description={`Are you sure you want to delete ${
          deletableVisibleUsers.length
        } visible user${deletableVisibleUsers.length === 1 ? "" : "s"} and all associated items? This action cannot be undone.`}
        confirmLabel="Delete Visible"
        pending={bulkDeleteMutation.isPending}
        onConfirm={deleteVisibleUsers}
      />
      <DataTable
        columns={tableColumns}
        data={filteredTableData}
        onVisibleDataChange={updateVisibleTableUsers}
      />
    </>
  )
}

function UsersTable({
  onSelectUser,
}: {
  onSelectUser: (user: UserPublic) => void
}) {
  return (
    <Suspense fallback={<PendingUsers />}>
      <UsersTableContent onSelectUser={onSelectUser} />
    </Suspense>
  )
}

export default function UsersPanel() {
  const { user } = useAuth()
  const [selection, setSelection] = useState<DrilldownSelection | null>(null)
  const canCreate = hasPermission(user, "users:create")

  return (
    <>
      <section>
        <div className="mb-5 flex items-center justify-between gap-4">
          <div>
            <h2 className="text-2xl font-bold">Users</h2>
            <p className="text-sm text-muted-foreground">
              Manage user accounts and permissions
            </p>
          </div>
          {canCreate && <AddUser />}
        </div>
        <UsersTable
          onSelectUser={(user) =>
            setSelection({
              type: "user",
              id: user.id,
              label: user.full_name || user.email,
            })
          }
        />
      </section>

      <Sheet
        open={selection !== null}
        onOpenChange={(open) => {
          if (!open) setSelection(null)
        }}
      >
        <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
          <SheetHeader>
            <SheetTitle>{selection?.label}</SheetTitle>
            <SheetDescription>User analytics</SheetDescription>
          </SheetHeader>
          <DetailPanel selection={selection} startDate="" endDate="" />
        </SheetContent>
      </Sheet>
    </>
  )
}
