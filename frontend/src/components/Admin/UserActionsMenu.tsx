import { useMutation, useQueryClient } from "@tanstack/react-query"
import type { AxiosError } from "axios"
import { Check, EllipsisVertical, ListPlus } from "lucide-react"
import { useState } from "react"

import { AllowlistService, type UserPublic, UsersService } from "@/client"
import {
  readSignupAllowlistQueryKey,
  readUsersQueryKey,
} from "@/client/@tanstack/react-query.gen"
import { ConfirmationDialog } from "@/components/Common/ConfirmationDialog"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import useAuth from "@/hooks/useAuth"
import useCustomToast from "@/hooks/useCustomToast"
import { hasPermission } from "@/lib/permissions"
import { handleError } from "@/utils"
import DeleteUser from "./DeleteUser"
import EditUser from "./EditUser"

interface UserActionsMenuProps {
  user: UserPublic
}

// Domains anyone can get an address at: allowlisting one admits everybody.
const PUBLIC_MAIL_DOMAINS: Record<string, true> = {
  "gmail.com": true,
  "googlemail.com": true,
  "outlook.com": true,
  "hotmail.com": true,
  "live.com": true,
  "yahoo.com": true,
  "icloud.com": true,
  "me.com": true,
  "proton.me": true,
  "protonmail.com": true,
  "fastmail.com": true,
  "gmx.com": true,
  "aol.com": true,
}

export const UserActionsMenu = ({ user }: UserActionsMenuProps) => {
  const [open, setOpen] = useState(false)
  const [confirmDomainOpen, setConfirmDomainOpen] = useState(false)
  const { user: currentUser } = useAuth()
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const canUpdate = hasPermission(currentUser, "users:update")
  const canDelete = hasPermission(currentUser, "users:delete")
  const canAllowlist = hasPermission(currentUser, "signup_allowlist:create")
  const domain = user.email.split("@").pop()?.toLowerCase() ?? ""
  // A validated email domain always has a dot, so it never names an
  // Object.prototype member.
  const isPublicDomain = domain in PUBLIC_MAIL_DOMAINS

  // Approving also confirms the email, so an admin can let in an account
  // whose owner never clicked the link. With `allowDomain` the user's domain
  // goes on the signup allowlist first; already being there is fine.
  const approve = useMutation({
    mutationFn: async ({ allowDomain }: { allowDomain: boolean }) => {
      if (allowDomain) {
        try {
          await AllowlistService.createSignupAllowlistEntry({
            body: {
              pattern: `@${domain}`,
              note: `Approved with ${user.email}`,
            },
            throwOnError: true,
          })
        } catch (error) {
          if ((error as AxiosError).response?.status !== 400) throw error
        }
      }
      return UsersService.updateUser({
        path: { user_id: user.id },
        body: { is_active: true, email_verified: true },
        throwOnError: true,
      })
    },
    onSuccess: (_, { allowDomain }) => {
      showSuccessToast(
        allowDomain
          ? `${user.email} approved and @${domain} allowlisted`
          : `${user.email} approved`,
      )
      setOpen(false)
      setConfirmDomainOpen(false)
      queryClient.invalidateQueries({ queryKey: readUsersQueryKey() })
      if (allowDomain)
        queryClient.invalidateQueries({
          queryKey: readSignupAllowlistQueryKey(),
        })
    },
    onError: (error) => handleError(error, showErrorToast),
  })

  if (user.id === currentUser?.id) {
    return null
  }
  if (!canUpdate && !canDelete) {
    return null
  }

  return (
    <>
      <DropdownMenu open={open} onOpenChange={setOpen}>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="icon">
            <EllipsisVertical />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          {!user.is_active && canUpdate && (
            <>
              <DropdownMenuItem
                disabled={approve.isPending}
                onSelect={(event) => {
                  event.preventDefault()
                  approve.mutate({ allowDomain: false })
                }}
              >
                <Check />
                Approve
              </DropdownMenuItem>
              {canAllowlist && (
                <DropdownMenuItem
                  disabled={approve.isPending}
                  onSelect={() => setConfirmDomainOpen(true)}
                >
                  <ListPlus />
                  Approve and allowlist @{domain}
                </DropdownMenuItem>
              )}
            </>
          )}
          {canUpdate && (
            <EditUser user={user} onSuccess={() => setOpen(false)} />
          )}
          {canDelete && (
            <DeleteUser id={user.id} onSuccess={() => setOpen(false)} />
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      <ConfirmationDialog
        open={confirmDomainOpen}
        onOpenChange={setConfirmDomainOpen}
        title={`Allowlist @${domain}?`}
        description={
          <>
            <p>
              {user.email} is approved, and future signups at{" "}
              <strong>@{domain}</strong> activate without approval once they
              confirm their email.
            </p>
            {isPublicDomain && (
              <p className="mt-2 font-medium text-destructive">
                {domain} is a public mail provider: anyone can get an address
                there, so this would let every signup in. Use plain Approve
                instead.
              </p>
            )}
          </>
        }
        confirmLabel="Approve and allowlist"
        confirmVariant={isPublicDomain ? "destructive" : "default"}
        pending={approve.isPending}
        onConfirm={() => approve.mutate({ allowDomain: true })}
      />
    </>
  )
}
