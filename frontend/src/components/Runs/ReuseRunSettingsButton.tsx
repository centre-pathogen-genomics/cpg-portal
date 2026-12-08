import { Copy } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip"

export default function ReuseRunSettingsButton({
  onClick,
}: {
  onClick: () => void
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button type="button" size="sm" variant="outline" onClick={onClick}>
          <Copy className="size-4" aria-hidden="true" />
          Reuse Settings
        </Button>
      </TooltipTrigger>
      <TooltipContent className="max-w-64">
        Prefills a new run form. Nothing runs until you submit, and this run
        stays unchanged.
      </TooltipContent>
    </Tooltip>
  )
}
