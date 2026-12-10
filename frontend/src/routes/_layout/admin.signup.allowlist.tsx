import { createFileRoute, redirect } from "@tanstack/react-router"

import SignupPatternPanel from "@/components/Admin/SignupPatternPanel"
import { hasPermission } from "@/lib/permissions"

export const Route = createFileRoute("/_layout/admin/signup/allowlist")({
  component: () => <SignupPatternPanel mode="allow" />,
  beforeLoad: ({ context }) => {
    if (!hasPermission(context.adminUser, "signup_allowlist:read")) {
      throw redirect({ to: "/admin/signup" })
    }
  },
})
