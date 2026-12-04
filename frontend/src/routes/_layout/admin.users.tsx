import { createFileRoute } from "@tanstack/react-router"

import UsersPanel from "@/components/Admin/UsersPanel"

export const Route = createFileRoute("/_layout/admin/users")({
  component: UsersPanel,
})
