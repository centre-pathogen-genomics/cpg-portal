import { skipToken, useQuery } from "@tanstack/react-query"
import { LoaderCircle } from "lucide-react"
import { useState } from "react"
import {
  Command,
  CommandEmpty,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command"
import { useDebouncedSearch } from "@/hooks/useDebouncedSearch"
import { portalUrl } from "../lib/portal"
import { placeholderImage } from "./ToolImage"

/**
 * The portal's catalogue, searched through the portal's own search so a tool
 * beyond the first page is found too. Picking a row leaves the version choice
 * to the caller's dialog.
 */
export function PortalToolSearch({
  onPick,
  className,
}: {
  onPick: (target: { name: string; version: string }) => void
  className?: string
}) {
  const bridge = window.cpgRunner
  const portal = portalUrl()
  const [input, setInput] = useState("")
  const catalogue = useQuery({
    queryKey: ["portal-tools", portal],
    queryFn: bridge ? () => bridge.portalTools() : skipToken,
  })
  const search = useDebouncedSearch(
    input,
    (query) => ({
      queryKey: ["portal-tools", portal, query],
      queryFn: bridge ? () => bridge.portalSearch(query) : skipToken,
    }),
    !!bridge,
  )
  const offline = !bridge || (search.query ? search.isError : catalogue.isError)
  const shown = search.query ? search.data : catalogue.data

  return (
    <div className={className}>
      <Command shouldFilter={false} className="border bg-background">
        <CommandInput
          value={input}
          onValueChange={setInput}
          placeholder="Search the portal"
          disabled={!bridge}
        />
        <CommandList className="max-h-[min(45vh,300px)]">
          {!search.query && !offline && catalogue.isPending && (
            <div className="text-muted-foreground flex items-center gap-2 px-3 py-3 text-sm">
              <LoaderCircle className="animate-spin" />
              Reading the portal…
            </div>
          )}
          {offline && (
            <p className="text-muted-foreground px-3 py-3 text-sm">
              The portal is not reachable right now.
            </p>
          )}
          {search.isSearching && (
            <div className="text-muted-foreground flex items-center gap-2 px-3 py-2 text-xs">
              <LoaderCircle className="size-3.5 animate-spin" />
              Searching…
            </div>
          )}
          {!offline && shown?.length === 0 && (
            <CommandEmpty>
              {search.query
                ? `No portal tool matches “${search.query}”. The portal only lists the tools it has enabled.`
                : "The portal lists no tools."}
            </CommandEmpty>
          )}
          {!offline &&
            shown?.map((tool) => (
              <CommandItem
                key={`${tool.name}-${tool.version}`}
                value={`${tool.name}-${tool.version}`}
                onSelect={() =>
                  onPick({ name: tool.name, version: tool.version })
                }
              >
                <img
                  src={tool.image ?? placeholderImage(tool.name)}
                  alt=""
                  className="size-8 shrink-0 rounded-md border object-cover"
                />
                <span className="min-w-0 flex-1">
                  <span className="flex items-baseline gap-2">
                    <span className="truncate text-sm font-medium">
                      {tool.name}
                    </span>
                    {tool.version && (
                      <span className="text-muted-foreground shrink-0 text-xs">
                        {tool.version}
                      </span>
                    )}
                  </span>
                  {tool.description && (
                    <span className="text-muted-foreground block truncate text-xs">
                      {tool.description}
                    </span>
                  )}
                </span>
              </CommandItem>
            ))}
        </CommandList>
      </Command>
    </div>
  )
}
