import { Link, useRouterState } from "@tanstack/react-router"
import { Menu } from "lucide-react"
import { useState } from "react"
import { Appearance } from "@/components/Common/Appearance"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import { canAccessAdmin } from "@/lib/admin"
import { hasPermission } from "@/lib/permissions"
import { cn } from "@/lib/utils"
import Logo from "/assets/images/cpg-logo.png"
import Icon from "/assets/images/cpg-logo-icon.png"
import useAuth from "../../hooks/useAuth"
import PortalSearch from "./PortalSearch"
import SidebarItems from "./SidebarItems"
import UserMenu from "./UserMenu"

function MainMenuBar() {
  const [mobileOpen, setMobileOpen] = useState(false)
  const { user: currentUser } = useAuth()
  const pathname = useRouterState().location.pathname

  const signedIn = currentUser !== undefined

  const userItems = signedIn
    ? [
        { title: "Tools", path: "/" },
        { title: "My Runs", path: "/runs" },
        { title: "My Files", path: "/files" },
        {
          title: "SAE",
          path: "/wasm/jupyterlite/index.html",
          isNew: false,
          newTab: true,
        },
        { title: "About", path: "/about" },
      ]
    : [{ title: "About", path: "/about" }]

  const items = [...userItems]
  if (canAccessAdmin(currentUser)) {
    items.push({ title: "Admin", path: "/admin" })
  }
  if (hasPermission(currentUser, "rbac:read")) {
    items.push({ title: "Access", path: "/rbac" })
  }
  if (hasPermission(currentUser, "runner:download")) {
    items.push({
      title: "Local Runner",
      path: "/local-runner",
      isNew: true,
      newTab: false,
    })
  }

  return (
    <header className="sticky top-0 z-40 flex w-full items-center justify-between bg-background py-2 pr-6 pl-4 text-foreground">
      <div className="mr-4 flex flex-1 items-center gap-4">
        <Link to="/" aria-label="CPG Portal home">
          <img
            src={Logo}
            alt="Centre for Pathogen Genomics"
            className="ml-3 hidden max-h-14 py-2 md:block"
          />
          <img
            src={Icon}
            alt="Centre for Pathogen Genomics"
            className="block max-h-14 py-2 md:hidden"
          />
        </Link>
        <PortalSearch />
        <nav className="hidden items-center gap-4 md:flex">
          {items.map(({ title, path, isNew, newTab }) => {
            const active =
              title === "Tools"
                ? pathname === "/" || pathname.startsWith("/tools")
                : pathname.startsWith(path)
            const className = cn(
              "flex items-center whitespace-nowrap font-semibold text-foreground hover:text-primary",
              active && !newTab && "underline",
            )
            return newTab ? (
              <a
                href={path}
                key={title}
                className={className}
                target="_blank"
                rel="noopener noreferrer"
              >
                {title}
                {isNew && <Badge className="ml-1">New</Badge>}
              </a>
            ) : (
              <Link to={path} key={title} className={className}>
                {title}
                {isNew && <Badge className="ml-1">New</Badge>}
              </Link>
            )
          })}
        </nav>
      </div>
      <div className="mx-2 hidden md:block">
        <Appearance />
      </div>
      {currentUser ? (
        <UserMenu />
      ) : (
        <div className="hidden gap-4 font-semibold md:flex">
          <Link to="/signup" className="hover:text-primary">
            Sign Up
          </Link>
          <Link
            to="/login"
            search={{ redirect: pathname }}
            className="hover:text-primary"
          >
            Log In
          </Link>
        </div>
      )}
      <Button
        variant="ghost"
        size="icon"
        className="md:hidden"
        aria-label="Open Menu"
        onClick={() => setMobileOpen(true)}
      >
        <Menu className="size-5" />
      </Button>
      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <SheetContent className="w-[250px] p-4" side="right">
          <SheetHeader>
            <SheetTitle className="sr-only">Navigation</SheetTitle>
          </SheetHeader>
          <img src={Logo} alt="Centre for Pathogen Genomics" className="p-4" />
          <SidebarItems onClose={() => setMobileOpen(false)} />
        </SheetContent>
      </Sheet>
    </header>
  )
}

export default MainMenuBar
