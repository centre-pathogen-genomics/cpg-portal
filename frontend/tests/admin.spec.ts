import { expect, test } from "@playwright/test"
import { firstSuperuser, firstSuperuserPassword } from "./config.ts"
import { assignRole, createRole, createUser } from "./utils/privateApi"
import { randomEmail, randomPassword } from "./utils/random"
import { logInUser } from "./utils/user"

test("Admin dashboard shows every section a superuser can open", async ({
  page,
}) => {
  await page.goto("/admin")

  await expect(
    page.getByRole("heading", { name: "Admin", exact: true }),
  ).toBeVisible()
  for (const section of ["Overview", "Runs", "Users", "Signup", "Operations"]) {
    await expect(page.getByRole("link", { name: section })).toBeVisible()
  }
  await expect(page.getByText("Total Runs").first()).toBeVisible()
  await expect(page.getByText("Run Queue", { exact: true })).toBeVisible()
})

test("Admin dashboard shows date filters and recent activity", async ({
  page,
}) => {
  await page.goto("/admin")

  await expect(page.getByLabel("Start")).toBeVisible()
  await expect(page.getByLabel("End")).toBeVisible()
  await expect(page.getByRole("button", { name: "Today" })).toBeVisible()
  await expect(page.getByRole("button", { name: "7 days" })).toBeVisible()
  await expect(page.getByRole("button", { name: "30 days" })).toBeVisible()
  await expect(page.getByRole("button", { name: "90 days" })).toBeVisible()
  await expect(page.getByRole("button", { name: "All" })).toBeVisible()
  await expect(page.getByText("Recent Runs", { exact: true })).toBeVisible()
})

test("Admin users table has search and pagination controls", async ({
  page,
}) => {
  await page.goto("/admin/users")

  await expect(page.getByRole("heading", { name: "Users" })).toBeVisible()
  await expect(
    page.getByRole("textbox", { name: "Search users" }),
  ).toBeVisible()
  await expect(
    page.getByRole("combobox", { name: "Filter users by status" }),
  ).toBeVisible()
  await expect(
    page.getByRole("button", { name: "User bulk actions" }),
  ).toBeVisible()
  await expect(
    page.getByRole("button", { name: /Sort by Created/ }),
  ).toBeVisible()
  await expect(page.getByText("Rows per page")).toBeVisible()
  await expect(page.getByRole("button", { name: "Previous" })).toBeVisible()
  await expect(page.getByRole("button", { name: "Next" })).toBeVisible()
})

test("Admin operations page holds the queue and database controls", async ({
  page,
}) => {
  await page.goto("/admin/operations")

  await expect(page.getByText("LLM Settings", { exact: true })).toBeVisible()
  await expect(page.getByText("Queue Controls", { exact: true })).toBeVisible()
  await expect(page.getByRole("heading", { name: "Databases" })).toBeVisible()
  await expect(
    page.getByText(/Accepting|Draining|Paused|Loading/),
  ).toBeVisible()
})

test("Create Tool panel shows the create tool form", async ({ page }) => {
  await page.goto("/admin/operations")

  await expect(
    page.getByText("Create Tool", { exact: true }).first(),
  ).toBeVisible()
  await expect(page.getByRole("textbox", { name: "Name *" })).toBeVisible()
  await expect(page.getByRole("textbox", { name: "Command *" })).toBeVisible()
})

test("Admin can drain and resume the queue", async ({ page }) => {
  await page.goto("/admin/operations")

  const drainButton = page.getByRole("button", { name: "Drain" })
  const resumeButton = page.getByRole("button", { name: "Resume" })

  if (await drainButton.isVisible()) {
    await page.getByPlaceholder("Drain reason").fill("playwright check")
    await drainButton.click()
    await expect(page.getByText("Queue drain started.")).toBeVisible()
    await expect(resumeButton).toBeVisible()
  }

  await resumeButton.click()
  await expect(page.getByText("Queue resumed.")).toBeVisible()
  await expect(page.getByRole("button", { name: "Drain" })).toBeVisible()
})

test("Admin can open a user detail page", async ({ page }) => {
  await page.goto("/admin/users")

  await page.getByRole("link", { name: "View" }).first().click()

  await expect(page).toHaveURL(/\/admin\/users\/[0-9a-f-]+$/)
  await expect(page.getByText("Account", { exact: true })).toBeVisible()
  await expect(page.getByText("Usage", { exact: true })).toBeVisible()
})

test("Admin run ledger shows filters, summary and breakdown", async ({
  page,
}) => {
  await page.goto("/admin/runs")

  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible()
  await expect(page.getByLabel("Start")).toBeVisible()
  await expect(page.getByLabel("Status")).toBeVisible()
  await expect(page.getByLabel("Tool")).toBeVisible()
  await expect(page.getByText("Breakdown", { exact: true })).toBeVisible()
  await expect(page.getByText("Duration p95", { exact: true })).toBeVisible()
})

test.describe("Admin user management", () => {
  test("Create a new user successfully", async ({ page }) => {
    await page.goto("/admin/users")

    const email = randomEmail()
    const password = randomPassword()
    const fullName = "Test User Admin"

    await page.getByRole("button", { name: "Add User" }).click()

    await page.getByPlaceholder("Email").fill(email)
    await page.getByPlaceholder("Full name").fill(fullName)
    await page.getByPlaceholder("Password").first().fill(password)
    await page.getByPlaceholder("Password").last().fill(password)

    await page.getByRole("button", { name: "Save" }).click()

    await expect(page.getByText("User created successfully")).toBeVisible()

    await expect(page.getByRole("dialog")).not.toBeVisible()

    const userRow = page.getByRole("row").filter({ hasText: email })
    await expect(userRow).toBeVisible()
  })

  test("Create a superuser", async ({ page }) => {
    await page.goto("/admin/users")

    const email = randomEmail()
    const password = randomPassword()

    await page.getByRole("button", { name: "Add User" }).click()

    await page.getByPlaceholder("Email").fill(email)
    await page.getByPlaceholder("Password").first().fill(password)
    await page.getByPlaceholder("Password").last().fill(password)
    await page.getByLabel("Is superuser?").check()
    await page.getByLabel("Is active?").check()

    await page.getByRole("button", { name: "Save" }).click()

    await expect(page.getByText("User created successfully")).toBeVisible()

    await expect(page.getByRole("dialog")).not.toBeVisible()

    const userRow = page.getByRole("row").filter({ hasText: email })
    await expect(userRow.getByText("Superuser")).toBeVisible()
  })

  test("Edit a user successfully", async ({ page }) => {
    await page.goto("/admin/users")

    const email = randomEmail()
    const password = randomPassword()
    const originalName = "Original Name"
    const updatedName = "Updated Name"

    await page.getByRole("button", { name: "Add User" }).click()
    await page.getByPlaceholder("Email").fill(email)
    await page.getByPlaceholder("Full name").fill(originalName)
    await page.getByPlaceholder("Password").first().fill(password)
    await page.getByPlaceholder("Password").last().fill(password)
    await page.getByRole("button", { name: "Save" }).click()

    await expect(page.getByText("User created successfully")).toBeVisible()
    await expect(page.getByRole("dialog")).not.toBeVisible()

    const userRow = page.getByRole("row").filter({ hasText: email })
    await userRow.getByRole("button").click()

    await page.getByRole("menuitem", { name: "Edit User" }).click()

    const navbarZIndex = await page
      .locator("header")
      .evaluate((element) =>
        Number.parseInt(getComputedStyle(element).zIndex, 10),
      )
    const overlayZIndex = await page
      .locator('[data-slot="dialog-overlay"]')
      .evaluate((element) =>
        Number.parseInt(getComputedStyle(element).zIndex, 10),
      )
    expect(overlayZIndex).toBeGreaterThan(navbarZIndex)

    await page.getByPlaceholder("Full name").fill(updatedName)
    await page.getByLabel("Max Concurrent Runs").fill("12")
    await page.getByLabel("Max Storage (bytes)").fill("53687091200")
    await page.getByLabel("Max Storage Files").fill("750")
    await page.getByRole("button", { name: "Save" }).click()

    await expect(page.getByText("User updated successfully")).toBeVisible()
    await expect(page.getByText(updatedName)).toBeVisible()

    await userRow.getByRole("button").click()
    await page.getByRole("menuitem", { name: "Edit User" }).click()
    await expect(page.getByLabel("Max Concurrent Runs")).toHaveValue("12")
    await expect(page.getByLabel("Max Storage (bytes)")).toHaveValue(
      "53687091200",
    )
    await expect(page.getByLabel("Max Storage Files")).toHaveValue("750")
  })

  test("Delete a user successfully", async ({ page }) => {
    await page.goto("/admin/users")

    const email = randomEmail()
    const password = randomPassword()

    await page.getByRole("button", { name: "Add User" }).click()
    await page.getByPlaceholder("Email").fill(email)
    await page.getByPlaceholder("Password").first().fill(password)
    await page.getByPlaceholder("Password").last().fill(password)
    await page.getByRole("button", { name: "Save" }).click()

    await expect(page.getByText("User created successfully")).toBeVisible()

    await expect(page.getByRole("dialog")).not.toBeVisible()

    const userRow = page.getByRole("row").filter({ hasText: email })
    await userRow.getByRole("button").click()

    await page.getByRole("menuitem", { name: "Delete User" }).click()

    await page.getByRole("button", { name: "Delete" }).click()

    await expect(
      page.getByText("The user was deleted successfully"),
    ).toBeVisible()

    await expect(
      page.getByRole("row").filter({ hasText: email }),
    ).not.toBeVisible()
  })

  test("Cancel user creation", async ({ page }) => {
    await page.goto("/admin/users")

    await page.getByRole("button", { name: "Add User" }).click()
    await page.getByPlaceholder("Email").fill("test@example.com")

    await page.getByRole("button", { name: "Cancel" }).click()

    await expect(page.getByRole("dialog")).not.toBeVisible()
  })

  test("Email is required and must be valid", async ({ page }) => {
    await page.goto("/admin/users")

    await page.getByRole("button", { name: "Add User" }).click()

    await page.getByPlaceholder("Email").fill("invalid-email")
    await page.getByPlaceholder("Email").blur()

    await expect(page.getByText("Invalid email address")).toBeVisible()
  })

  test("Password must be at least 8 characters", async ({ page }) => {
    await page.goto("/admin/users")

    await page.getByRole("button", { name: "Add User" }).click()

    await page.getByPlaceholder("Email").fill(randomEmail())
    await page.getByPlaceholder("Password").first().fill("short")
    await page.getByPlaceholder("Password").last().fill("short")
    await page.getByRole("button", { name: "Save" }).click()

    await expect(
      page.getByText("Password must be at least 8 characters"),
    ).toBeVisible()
  })

  test("Passwords must match", async ({ page }) => {
    await page.goto("/admin/users")

    await page.getByRole("button", { name: "Add User" }).click()

    await page.getByPlaceholder("Email").fill(randomEmail())
    await page.getByPlaceholder("Password").first().fill(randomPassword())
    await page.getByPlaceholder("Password").last().fill("different12345")
    await page.getByPlaceholder("Password").last().blur()

    await expect(page.getByText("The passwords don't match")).toBeVisible()
  })
})

test.describe("Admin page access control", () => {
  test.use({ storageState: { cookies: [], origins: [] } })

  test("A user without admin permissions is redirected out", async ({
    page,
  }) => {
    const email = randomEmail()
    const password = randomPassword()

    await createUser({ email, password })
    await logInUser(page, email, password)

    await page.goto("/admin")

    await expect(page.getByRole("heading", { name: "Admin" })).not.toBeVisible()
    await expect(page).not.toHaveURL(/\/admin/)
  })

  test("Superuser can access the admin dashboard", async ({ page }) => {
    await logInUser(page, firstSuperuser, firstSuperuserPassword)

    await page.goto("/admin")

    await expect(
      page.getByRole("heading", { name: "Admin", exact: true }),
    ).toBeVisible()
  })

  test("Stats permission shows stats and hides management sections", async ({
    page,
  }) => {
    const email = randomEmail()
    const password = randomPassword()

    const user = await createUser({ email, password })
    const role = await createRole({
      name: `stats-viewer-${Date.now()}`,
      permissions: ["stats:read"],
    })
    await assignRole({ userId: user.id, roleId: role.id })

    await logInUser(page, email, password)
    await page.goto("/admin")

    await expect(
      page.getByRole("heading", { name: "Admin", exact: true }),
    ).toBeVisible()
    await expect(page.getByRole("link", { name: "Users" })).not.toBeVisible()
    await expect(page.getByRole("link", { name: "Runs" })).not.toBeVisible()
    await expect(
      page.getByRole("link", { name: "Operations" }),
    ).not.toBeVisible()
    await expect(page.getByText("Total Runs").first()).toBeVisible()

    await page.goto("/admin/users")
    await expect(page).toHaveURL(/\/admin$/)

    await page.goto("/admin/runs")
    await expect(page).toHaveURL(/\/admin$/)

    await page.goto("/admin/operations")
    await expect(page).toHaveURL(/\/admin$/)
  })
})

test("Signup admin tab groups allowlist and blocklist", async ({ page }) => {
  await page.goto("/admin/signup")
  await expect(page).toHaveURL(/\/admin\/signup\/allowlist$/)
  await expect(
    page.getByRole("heading", { name: "Signup allowlist" }),
  ).toBeVisible()

  await page.getByRole("link", { name: "Blocklist" }).click()
  await expect(page).toHaveURL(/\/admin\/signup\/blocklist$/)
  await expect(
    page.getByRole("heading", { name: "Signup blocklist" }),
  ).toBeVisible()
})
