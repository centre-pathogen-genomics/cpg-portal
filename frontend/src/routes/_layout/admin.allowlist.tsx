import { createFileRoute } from "@tanstack/react-router"

import SignupAllowlistPanel from "@/components/Admin/SignupAllowlistPanel"

export const Route = createFileRoute("/_layout/admin/allowlist")({
  component: SignupAllowlistPanel,
})
