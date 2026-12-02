import { expect, test } from "@playwright/test"
import { firstSuperuser, firstSuperuserPassword } from "./config"

const apiUrl = process.env.VITE_API_URL ?? "http://localhost:8000"

async function adminToken() {
  const response = await fetch(`${apiUrl}/api/v1/login/access-token`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      username: firstSuperuser,
      password: firstSuperuserPassword,
    }),
  })
  if (!response.ok) throw new Error(`Admin login failed: ${response.status}`)
  const data = await response.json()
  return data.access_token as string
}

function authHeaders(token: string) {
  return {
    "Content-Type": "application/json",
    Authorization: `Bearer ${token}`,
  }
}

/** A tool whose one parameter takes several files, ready to run. */
async function createFileTool(token: string, name: string) {
  const response = await fetch(`${apiUrl}/api/v1/tools/`, {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify({
      name,
      version: "1.0",
      is_default: true,
      enabled: true,
      command: "true",
      params: [
        { name: "reads", param_type: "file", multiple: true, required: false },
      ],
      targets: [],
    }),
  })
  if (!response.ok) throw new Error(`Tool creation failed: ${response.status}`)
  const tool = (await response.json()) as { id: string; name: string }
  // A new tool is uninstalled, which disables the run form.
  const patched = await fetch(`${apiUrl}/api/v1/tools/${tool.id}`, {
    method: "PATCH",
    headers: authHeaders(token),
    body: JSON.stringify({ status: "installed" }),
  })
  if (!patched.ok) throw new Error(`Tool install failed: ${patched.status}`)
  return tool
}

async function deleteTool(token: string, toolId: string) {
  await fetch(`${apiUrl}/api/v1/tools/${toolId}`, {
    method: "DELETE",
    headers: { Authorization: `Bearer ${token}` },
  })
}

async function deleteUploadedFiles(token: string, names: string[]) {
  for (const name of names) {
    const response = await fetch(
      `${apiUrl}/api/v1/files/?name=${encodeURIComponent(name)}`,
      { headers: { Authorization: `Bearer ${token}` } },
    )
    if (!response.ok) continue
    const { data } = await response.json()
    for (const file of data as { id: string }[]) {
      await fetch(`${apiUrl}/api/v1/files/${file.id}`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${token}` },
      })
    }
  }
}

const fasta = (name: string) =>
  Buffer.from(`>${name}\nACGTACGTACGTACGTACGT\n`)

const uploadedNames = ["alpha.fasta", "beta.fasta"]

test("uploading several files at once keeps every file", async ({ page }) => {
  const token = await adminToken()
  const toolName = `tool-upload-${Date.now()}`
  const tool = await createFileTool(token, toolName)
  try {
    await page.goto(`/tools/${toolName}`)
    await page
      .locator('input[type="file"][multiple]')
      .first()
      .setInputFiles([
        {
          name: "alpha.fasta",
          mimeType: "text/plain",
          buffer: fasta("alpha"),
        },
        { name: "beta.fasta", mimeType: "text/plain", buffer: fasta("beta") },
      ])
    // Both uploads are started from one render; the form has to accumulate
    // their completions rather than let the last one overwrite the other.
    await expect(page.getByText("2 files selected")).toBeVisible({
      timeout: 20_000,
    })
    await expect(page.getByText(/alpha\.fasta/).first()).toBeVisible()
    await expect(page.getByText(/beta\.fasta/).first()).toBeVisible()
  } finally {
    // Best effort: cleanup must never hide the assertion that failed.
    await deleteUploadedFiles(token, uploadedNames).catch(() => {})
    await deleteTool(token, tool.id).catch(() => {})
  }
})
