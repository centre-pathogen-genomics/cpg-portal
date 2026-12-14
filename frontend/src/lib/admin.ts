import type { UserMe } from "@/client"
import { hasAnyPermission } from "@/lib/permissions"

type UserAccess = Pick<UserMe, "is_superuser" | "permissions"> | undefined

/** Permissions that render at least one panel of the Operations section. */
export const ADMIN_OPERATIONS_PERMISSIONS = [
  "admin:read",
  "settings:read",
  "databases:read",
  "tools:create",
] as const

/** Holding any of these opens the admin area; each section checks its own. */
export const ADMIN_ACCESS_PERMISSIONS = [
  "stats:read",
  "runs:read_all",
  "users:list",
  "signup_allowlist:read",
  "signup_blocklist:read",
  ...ADMIN_OPERATIONS_PERMISSIONS,
] as const

export type AdminSectionPath =
  | "/admin"
  | "/admin/runs"
  | "/admin/users"
  | "/admin/signup"
  | "/admin/operations"

export interface AdminSection {
  id: "overview" | "runs" | "users" | "signup" | "operations"
  label: string
  to: AdminSectionPath
  exact?: boolean
  /** Empty means every visitor of the admin area. */
  permissions: readonly string[]
}

export const ADMIN_SECTIONS: readonly AdminSection[] = [
  {
    id: "overview",
    label: "Overview",
    to: "/admin",
    exact: true,
    permissions: [],
  },
  {
    id: "runs",
    label: "Runs",
    to: "/admin/runs",
    permissions: ["runs:read_all"],
  },
  {
    id: "users",
    label: "Users",
    to: "/admin/users",
    permissions: ["users:list"],
  },
  {
    id: "signup",
    label: "Signup",
    to: "/admin/signup",
    permissions: ["signup_allowlist:read", "signup_blocklist:read"],
  },
  {
    id: "operations",
    label: "Operations",
    to: "/admin/operations",
    permissions: ADMIN_OPERATIONS_PERMISSIONS,
  },
]

export function canAccessAdmin(user: UserAccess): boolean {
  return hasAnyPermission(user, ADMIN_ACCESS_PERMISSIONS)
}

export function canAccessSection(
  user: UserAccess,
  id: AdminSection["id"],
): boolean {
  const section = ADMIN_SECTIONS.find((candidate) => candidate.id === id)
  if (!section) return false
  return (
    section.permissions.length === 0 ||
    hasAnyPermission(user, section.permissions)
  )
}

/** The admin tabs this user may open, in nav order. */
export function visibleAdminSections(user: UserAccess): AdminSection[] {
  return ADMIN_SECTIONS.filter((section) => canAccessSection(user, section.id))
}
