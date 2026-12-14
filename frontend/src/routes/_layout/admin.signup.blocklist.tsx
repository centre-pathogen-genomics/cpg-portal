import { createFileRoute, redirect } from "@tanstack/react-router"

import SignupPatternPanel from "@/components/Admin/SignupPatternPanel"
import { hasPermission } from "@/lib/permissions"

export const Route = createFileRoute("/_layout/admin/signup/blocklist")({
  component: () => <SignupPatternPanel mode="block" />,
  beforeLoad: ({ context }) => {
    if (!hasPermission(context.adminUser, "signup_blocklist:read")) {
      throw redirect({ to: "/admin/signup" })
    }
  },
})
