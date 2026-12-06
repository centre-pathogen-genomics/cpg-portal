import { Link, useNavigate } from "@tanstack/react-router"
import { Search } from "lucide-react"
import { type KeyboardEvent, useEffect, useRef, useState } from "react"
import type { ToolMinimalPublic } from "@/client"
import { readToolsOptions } from "@/client/@tanstack/react-query.gen"
import { Input } from "@/components/ui/input"
import { useDebouncedSearch } from "@/hooks/useDebouncedSearch"

export default function PortalSearch() {
  const navigate = useNavigate()
  const searchRef = useRef<HTMLElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const resultsRef = useRef<HTMLDivElement>(null)
  const [input, setInput] = useState("")
  const [open, setOpen] = useState(false)
  const [previousTools, setPreviousTools] = useState<ToolMinimalPublic[]>()
  const { query, data, isSearching, isError } = useDebouncedSearch(
    input,
    (query) =>
      readToolsOptions({
        query: { search: query, limit: 6, order_by: "run_count" },
      }),
    open,
  )
  const showResults = open && query !== ""
  const tools = data?.data ?? previousTools
  const status = isError
    ? "Tool suggestions are unavailable."
    : isSearching
      ? tools === undefined && "Searching…"
      : !tools?.length && "No matching tools."

  useEffect(() => {
    const search = searchRef.current
    if (!showResults || !search) return

    const dismissOnOutsidePress = (event: PointerEvent) => {
      if (event.target instanceof Node && !search.contains(event.target)) {
        setOpen(false)
      }
    }
    document.addEventListener("pointerdown", dismissOnOutsidePress, true)
    return () => {
      document.removeEventListener("pointerdown", dismissOnOutsidePress, true)
    }
  }, [showResults])

  function onKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (!showResults || event.nativeEvent.isComposing) return
    if (event.key === "Escape") {
      event.preventDefault()
      inputRef.current?.focus()
      setOpen(false)
      return
    }
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return
    const links = resultsRef.current?.querySelectorAll("a")
    if (!links?.length) return

    if (event.target === inputRef.current) {
      event.preventDefault()
      links[event.key === "ArrowDown" ? 0 : links.length - 1]?.focus()
      return
    }

    for (let index = 0; index < links.length; index++) {
      if (links[index] !== event.target) continue
      const next = index + (event.key === "ArrowDown" ? 1 : -1)
      const target = links[next] ?? inputRef.current
      event.preventDefault()
      target?.focus()
      return
    }
  }

  return (
    <search
      ref={searchRef}
      className="relative min-w-0 max-w-xl flex-1"
      onBlur={(event) => {
        // A touch tap can blur the input without focusing the link first.
        if (
          event.relatedTarget &&
          !event.currentTarget.contains(event.relatedTarget)
        ) {
          setOpen(false)
        }
      }}
      onKeyDown={onKeyDown}
    >
      <form
        onSubmit={(event) => {
          event.preventDefault()
          setOpen(false)
          if (query) {
            void navigate({ to: "/search/$query", params: { query } })
          } else {
            void navigate({ to: "/", resetScroll: true })
          }
        }}
      >
        <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input
          ref={inputRef}
          id="search"
          type="search"
          aria-label="Search the Portal"
          placeholder="Search the Portal"
          className="h-10 bg-secondary pl-9 text-base"
          autoComplete="off"
          value={input}
          onFocus={() => setOpen(true)}
          onChange={(event) => {
            // Keep only results that had arrived before the input changed.
            if (!event.target.value.trim()) setPreviousTools(undefined)
            else if (data) setPreviousTools(data.data)
            setInput(event.target.value)
            setOpen(true)
          }}
        />
      </form>
      {showResults && (
        <div
          ref={resultsRef}
          className="absolute inset-x-0 top-full mt-2 max-h-[50vh] overflow-y-auto overscroll-contain rounded-md border bg-popover text-sm text-popover-foreground shadow-md"
        >
          {status && (
            <p className="px-3 py-2 text-muted-foreground" role="status">
              {status}
            </p>
          )}
          {!status && !!tools?.length && (
            <ul aria-label="Matching tools" className="p-1">
              {tools.map((tool) => (
                <li key={tool.id}>
                  <Link
                    to="/tools/$name"
                    params={{ name: tool.name }}
                    className="flex items-center gap-2 rounded-sm px-2 py-1.5 hover:bg-accent hover:text-accent-foreground focus-visible:bg-accent focus-visible:text-accent-foreground"
                    onClick={() => setOpen(false)}
                  >
                    {tool.image ? (
                      <img
                        src={tool.image}
                        alt=""
                        className="size-8 shrink-0 rounded-md border object-cover"
                      />
                    ) : (
                      <span
                        aria-hidden="true"
                        className="grid size-8 shrink-0 place-items-center rounded-md border bg-muted font-semibold text-muted-foreground"
                      >
                        {tool.name.trim().charAt(0).toUpperCase()}
                      </span>
                    )}
                    <span className="min-w-0 flex-1">
                      <span className="block truncate font-medium">
                        {tool.name}
                      </span>
                      {tool.description && (
                        <span className="block truncate text-xs text-muted-foreground">
                          {tool.description}
                        </span>
                      )}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
          <Link
            to="/search/$query"
            params={{ query }}
            className="block border-t px-3 py-2 font-medium hover:bg-accent hover:text-accent-foreground focus-visible:bg-accent focus-visible:text-accent-foreground"
            onClick={() => setOpen(false)}
          >
            View all results
          </Link>
        </div>
      )}
    </search>
  )
}
