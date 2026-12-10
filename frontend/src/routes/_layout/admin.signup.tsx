import { createFileRoute, Link, Outlet, redirect } from "@tanstack/react-router"

export const Route = createFileRoute("/_layout/admin/signup")({
  component: SignupLayout,
  beforeLoad: ({ location }) => {
    if (location.pathname === "/admin/signup") {
      throw redirect({ to: "/admin/signup/allowlist" })
    }
  },
})

function SignupLayout() {
  return (
    <div className="mt-6">
      <nav
        className="mb-6 inline-flex rounded-lg border bg-muted/40 p-1"
        aria-label="Signup sections"
      >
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
      </nav>
      <Outlet />
    </div>
  )
}
