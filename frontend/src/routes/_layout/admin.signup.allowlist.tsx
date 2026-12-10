import { createFileRoute } from "@tanstack/react-router"

import SignupPatternPanel from "@/components/Admin/SignupPatternPanel"

export const Route = createFileRoute("/_layout/admin/signup/allowlist")({
  component: () => <SignupPatternPanel mode="allow" />,
})
