import { createFileRoute } from "@tanstack/react-router"

import UsersPanel, {
  USER_STATUS_FILTERS,
  type UserStatusFilter,
} from "@/components/Admin/UsersPanel"

export const Route = createFileRoute("/_layout/admin/users")({
  component: UsersPanel,
  // The approval email links to ?status=pending.
  validateSearch: (
    search: Record<string, unknown>,
  ): { status?: UserStatusFilter } => ({
    status: USER_STATUS_FILTERS.includes(search.status as UserStatusFilter)
      ? (search.status as UserStatusFilter)
      : undefined,
  }),
})
