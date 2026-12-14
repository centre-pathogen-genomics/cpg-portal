import type { UserPublic } from "../../src/client"
import { firstSuperuser, firstSuperuserPassword } from "../config"

const apiUrl = process.env.VITE_API_URL ?? "http://localhost:8000"

async function adminToken(): Promise<string> {
  const loginBody = new URLSearchParams({
    username: firstSuperuser,
    password: firstSuperuserPassword,
  })
  const loginResponse = await fetch(`${apiUrl}/api/v1/login/access-token`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: loginBody,
  })
  if (!loginResponse.ok) {
    throw new Error(`Admin login failed: ${loginResponse.status}`)
  }
  const { access_token: accessToken } = await loginResponse.json()
  return accessToken
}

async function adminRequest<T>(
  path: string,
  init: { method?: string; body?: unknown } = {},
): Promise<T> {
  const accessToken = await adminToken()
  const response = await fetch(`${apiUrl}/api/v1${path}`, {
    method: init.method ?? "GET",
    headers: {
      Authorization: `Bearer ${accessToken}`,
      ...(init.body === undefined
        ? {}
        : { "Content-Type": "application/json" }),
    },
    body: init.body === undefined ? undefined : JSON.stringify(init.body),
  })
  if (!response.ok) {
    throw new Error(`Admin request ${path} failed: ${response.status}`)
  }
  return (await response.json()) as T
}

export const createUser = async ({
  email,
  password,
}: {
  email: string
  password: string
}) => {
  return adminRequest<UserPublic>("/users/", {
    method: "POST",
    body: {
      email,
      password,
      full_name: "Test User",
      is_active: true,
    },
  })
}

export const createRole = async ({
  name,
  permissions,
}: {
  name: string
  permissions: string[]
}) => {
  return adminRequest<{ id: string }>("/rbac/roles", {
    method: "POST",
    body: { name, permissions },
  })
}

/** Add a role to a user, keeping the roles and direct grants they have. */
export const assignRole = async ({
  userId,
  roleId,
}: {
  userId: string
  roleId: string
}) => {
  const access = await adminRequest<{
    role_ids: string[]
    permissions: string[]
  }>(`/rbac/users/${userId}/access`)
  return adminRequest(`/rbac/users/${userId}/access`, {
    method: "PUT",
    body: {
      role_ids: [...access.role_ids, roleId],
      permissions: access.permissions,
    },
  })
}
