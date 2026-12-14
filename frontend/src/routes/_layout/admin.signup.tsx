import { createFileRoute, Outlet, redirect } from "@tanstack/react-router"

import { hasPermission } from "@/lib/permissions"

export const Route = createFileRoute("/_layout/admin/signup")({
  component: SignupLayout,
  beforeLoad: ({ location, context }) => {
    if (location.pathname !== "/admin/signup") return

    if (hasPermission(context.adminUser, "signup_allowlist:read")) {
      throw redirect({ to: "/admin/signup/allowlist" })
    }
    if (hasPermission(context.adminUser, "signup_blocklist:read")) {
      throw redirect({ to: "/admin/signup/blocklist" })
    }
    throw redirect({ to: "/admin" })
  },
})

function SignupLayout() {
  return <Outlet />
}
