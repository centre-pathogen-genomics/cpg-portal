import type { UserMe } from "@/client"

export function hasPermission(
  user: Pick<UserMe, "is_superuser" | "permissions"> | undefined,
  permission: string,
): boolean {
  return (
    user?.is_superuser === true ||
    (user?.permissions ?? []).includes(permission)
  )
}

/** True when the user holds at least one of `permissions`. */
export function hasAnyPermission(
  user: Pick<UserMe, "is_superuser" | "permissions"> | undefined,
  permissions: readonly string[],
): boolean {
  return permissions.some((permission) => hasPermission(user, permission))
}
