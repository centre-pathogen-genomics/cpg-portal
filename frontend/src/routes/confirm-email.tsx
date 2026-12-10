import { useMutation, useQueryClient } from "@tanstack/react-query"
import { createFileRoute } from "@tanstack/react-router"
import { LoaderCircle } from "lucide-react"
import { useEffect, useRef } from "react"
import { z } from "zod"

import { UsersService } from "@/client"
import { Button } from "@/components/ui/button"
import useCustomToast from "@/hooks/useCustomToast"
import { handleError } from "@/utils"

const searchSchema = z.object({
  token: z.string().catch(""),
})

export const Route = createFileRoute("/confirm-email")({
  component: ConfirmEmail,
  validateSearch: searchSchema,
  head: () => ({
    meta: [
      {
        title: "Confirm Email | CPG Portal",
      },
    ],
  }),
})

function ConfirmEmail() {
  const { token } = Route.useSearch()
  const queryClient = useQueryClient()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const mutation = useMutation({
    mutationFn: async () => {
      const response = await UsersService.confirmEmail({
        body: { token },
        throwOnError: true,
      })
      return response.data
    },
    onSuccess: (result) => {
      // Confirming signs the account out everywhere, this browser included.
      localStorage.removeItem("access_token")
      queryClient.clear()
      showSuccessToast(result.message)
    },
    onError: (error) => handleError(error, showErrorToast),
  })
  // The token is single-use: confirm once, even when effects run twice.
  const submitted = useRef(false)
  useEffect(() => {
    if (!token || submitted.current) return
    submitted.current = true
    mutation.mutate()
  }, [token, mutation.mutate])

  return (
    <div className="flex h-screen w-full items-center justify-center">
      <div className="mt-8 flex max-w-md flex-col items-center gap-6 text-center">
        <h1 className="text-2xl font-bold text-primary">Confirm Email</h1>
        {mutation.isPending && (
          <>
            <p>Confirming your new email address, please wait...</p>
            <LoaderCircle className="size-8 animate-spin" />
          </>
        )}
        {mutation.isSuccess && (
          <>
            <p>
              Your email address has been changed. Please log in with your new
              email.
            </p>
            <Button asChild>
              <a href="/login">Go to Login</a>
            </Button>
          </>
        )}
        {(!token || mutation.isError) && (
          <p>
            This confirmation link is invalid or has expired. Change your email
            again from your settings to get a new link.
          </p>
        )}
      </div>
    </div>
  )
}
