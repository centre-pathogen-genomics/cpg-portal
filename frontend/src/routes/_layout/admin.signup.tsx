import { createFileRoute, Link, Outlet, redirect } from "@tanstack/react-router"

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
  const { adminUser } = Route.useRouteContext()
  const canReadAllowlist = hasPermission(adminUser, "signup_allowlist:read")
  const canReadBlocklist = hasPermission(adminUser, "signup_blocklist:read")

  return (
    <div className="mt-6">
      <nav
        className="mb-6 inline-flex rounded-lg border bg-muted/40 p-1"
        aria-label="Signup sections"
      >
        {canReadAllowlist && (
          <Link
            to="/admin/signup/allowlist"
            className="rounded-md px-3 py-1.5 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground"
            activeProps={{
              className:
                "rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground shadow-sm",
              "aria-current": "page",
            }}
          >
            Allowlist
          </Link>
        )}
        {canReadBlocklist && (
          <Link
            to="/admin/signup/blocklist"
            className="rounded-md px-3 py-1.5 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground"
            activeProps={{
              className:
                "rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground shadow-sm",
              "aria-current": "page",
            }}
          >
            Blocklist
          </Link>
        )}
      </nav>
      <Outlet />
    </div>
  )
}
