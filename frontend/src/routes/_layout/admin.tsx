import { createFileRoute, Link, Outlet, redirect } from "@tanstack/react-router"

import { UsersService } from "@/client"

export const Route = createFileRoute("/_layout/admin")({
  component: AdminLayout,
  beforeLoad: async () => {
    const response = await UsersService.readUserMe({ throwOnError: true })
    if (!response.data.is_superuser) {
      throw redirect({ to: "/" })
    }
  },
  head: () => ({
    meta: [{ title: "Admin Dashboard | CPG Portal" }],
  }),
})

function AdminLayout() {
  return (
    <div className="w-full px-4 py-6 md:px-6 lg:px-8 xl:px-12">
      <h1 className="text-4xl font-bold">Admin</h1>
      <nav className="mt-4 flex gap-1 border-b" aria-label="Admin sections">
        <Link
          to="/admin"
          activeOptions={{ exact: true }}
          className="border-b-2 border-transparent px-4 py-2 text-sm font-medium text-muted-foreground hover:text-foreground"
          activeProps={{ className: "border-primary text-foreground" }}
        >
          Overview
        </Link>
        <Link
          to="/admin/users"
          className="border-b-2 border-transparent px-4 py-2 text-sm font-medium text-muted-foreground hover:text-foreground"
          activeProps={{ className: "border-primary text-foreground" }}
        >
          Users
        </Link>
        <Link
          to="/admin/allowlist"
          className="border-b-2 border-transparent px-4 py-2 text-sm font-medium text-muted-foreground hover:text-foreground"
          activeProps={{ className: "border-primary text-foreground" }}
        >
          Signup Allowlist
        </Link>
        <Link
          to="/admin/operations"
          className="border-b-2 border-transparent px-4 py-2 text-sm font-medium text-muted-foreground hover:text-foreground"
          activeProps={{ className: "border-primary text-foreground" }}
        >
          Operations
        </Link>
      </nav>
      <Outlet />
    </div>
  )
}
