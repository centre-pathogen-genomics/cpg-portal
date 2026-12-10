import {
  createFileRoute,
  Link,
  Outlet,
  redirect,
} from "@tanstack/react-router";

import { UsersService } from "@/client";
import { canAccessAdmin, visibleAdminSections } from "@/lib/admin";

export const Route = createFileRoute("/_layout/admin")({
  component: AdminLayout,
  beforeLoad: async () => {
    const response = await UsersService.readUserMe({ throwOnError: true });
    if (!canAccessAdmin(response.data)) {
      throw redirect({ to: "/" });
    }
    // Children and the dashboard read this instead of fetching /users/me again.
    return { adminUser: response.data };
  },
  head: () => ({
    meta: [{ title: "Admin Dashboard | CPG Portal" }],
  }),
});

function AdminLayout() {
  const { adminUser } = Route.useRouteContext();
  const sections = visibleAdminSections(adminUser);

  return (
    <div className="w-full px-4 py-6 md:px-6 lg:px-8 xl:px-12">
      <h1 className="text-4xl font-bold">Admin</h1>
      <nav
        className="no-scroll mt-4 flex gap-1 overflow-x-auto border-b"
        aria-label="Admin sections"
      >
        {sections.map((section) => (
          <Link
            key={section.id}
            to={section.to}
            activeOptions={section.exact ? { exact: true } : undefined}
            className="border-b-2 border-transparent px-4 py-2 text-sm font-medium whitespace-nowrap text-muted-foreground hover:text-foreground"
            activeProps={{ className: "border-primary text-foreground" }}
          >
            {section.label}
          </Link>
        ))}
      </nav>
      <Outlet />
    </div>
  );
}
