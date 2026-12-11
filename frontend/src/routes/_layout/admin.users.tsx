import { createFileRoute, Outlet } from "@tanstack/react-router"

export const Route = createFileRoute("/_layout/admin/users")({
  component: UsersLayout,
})

function UsersLayout() {
  return <Outlet />
}
