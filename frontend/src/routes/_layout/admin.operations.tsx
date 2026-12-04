import { createFileRoute } from "@tanstack/react-router"

import OperationsPanel from "@/components/Admin/OperationsPanel"

export const Route = createFileRoute("/_layout/admin/operations")({
  component: OperationsPanel,
})
