import { createFileRoute } from "@tanstack/react-router"

import Overview from "@/components/Admin/Overview"

export const Route = createFileRoute("/_layout/admin/")({
  component: Overview,
})
