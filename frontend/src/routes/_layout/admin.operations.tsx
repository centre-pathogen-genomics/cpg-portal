import { createFileRoute, redirect } from "@tanstack/react-router"

import OperationsPanel from "@/components/Admin/OperationsPanel"
import { canAccessSection } from "@/lib/admin"

export const Route = createFileRoute("/_layout/admin/operations")({
  component: OperationsPanel,
  beforeLoad: ({ context }) => {
    if (!canAccessSection(context.adminUser, "operations")) {
      throw redirect({ to: "/admin" })
    }
  },
})
