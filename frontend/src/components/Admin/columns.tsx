import type { ColumnDef } from "@tanstack/react-table"

import type { UserPublic } from "@/client"
import { Badge } from "@/components/ui/badge"
import { cn } from "@/lib/utils"
import { humanReadableDate } from "@/utils"
import { UserActionsMenu } from "./UserActionsMenu"

export type UserTableData = UserPublic & {
  isCurrentUser: boolean
}

export type UserStatus = "active" | "pending" | "unconfirmed"

/** Inactive accounts either still owe an email confirmation or wait for an admin. */
export function userStatus(user: UserPublic): UserStatus {
  if (user.is_active) return "active"
  return user.email_verified ? "pending" : "unconfirmed"
}

const STATUS_LABELS: Record<UserStatus, string> = {
  active: "Active",
  pending: "Awaiting approval",
  unconfirmed: "Email unconfirmed",
}

export const columns: ColumnDef<UserTableData>[] = [
  {
    accessorKey: "full_name",
    header: "Full Name",
    cell: ({ row }) => {
      const fullName = row.original.full_name
      return (
        <div className="flex items-center gap-2">
          <span
            className={cn("font-medium", !fullName && "text-muted-foreground")}
          >
            {fullName || "N/A"}
          </span>
          {row.original.isCurrentUser && (
            <Badge variant="outline" className="text-xs">
              You
            </Badge>
          )}
        </div>
      )
    },
  },
  {
    accessorKey: "email",
    header: "Email",
    cell: ({ row }) => (
      <span className="text-muted-foreground">{row.original.email}</span>
    ),
  },
  {
    accessorKey: "is_superuser",
    header: "Role",
    cell: ({ row }) => (
      <Badge variant={row.original.is_superuser ? "default" : "secondary"}>
        {row.original.is_superuser ? "Superuser" : "User"}
      </Badge>
    ),
  },
  {
    accessorKey: "is_active",
    header: "Status",
    cell: ({ row }) => {
      const status = userStatus(row.original)
      return (
        <div className="flex items-center gap-2">
          <span
            className={cn(
              "size-2 rounded-full",
              status === "active" && "bg-green-500",
              status === "pending" && "bg-amber-500",
              status === "unconfirmed" && "bg-gray-400",
            )}
          />
          <span className={status === "active" ? "" : "text-muted-foreground"}>
            {STATUS_LABELS[status]}
          </span>
        </div>
      )
    },
  },
  {
    accessorKey: "created_at",
    header: "Created",
    sortingFn: (first, second) =>
      new Date(first.original.created_at).getTime() -
      new Date(second.original.created_at).getTime(),
    cell: ({ row }) => humanReadableDate(row.original.created_at),
  },
  {
    id: "actions",
    enableSorting: false,
    header: () => <span className="sr-only">Actions</span>,
    cell: ({ row }) => (
      <div className="flex justify-end">
        <UserActionsMenu user={row.original} />
      </div>
    ),
  },
]
