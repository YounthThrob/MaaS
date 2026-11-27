import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react"
import { useLocation, useNavigate } from "react-router-dom"
import { Bell, ChevronDown, Search } from "lucide-react"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { titleForPath } from "@/data/nav"
import { api, clearAuth, getAuthUsername } from "@/lib/api"
import { useUI } from "@/lib/ui-context"

export function Topbar() {
  const { pathname } = useLocation()
  const navigate = useNavigate()
  const { toast } = useUI()
  const searchRef = useRef<HTMLInputElement>(null)
  const [query, setQuery] = useState("")

  const username = getAuthUsername()
  const avatarChar = username.slice(0, 1).toUpperCase()

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault()
        searchRef.current?.focus()
      }
    }
    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [])

  function handleSearchKeyDown(e: ReactKeyboardEvent<HTMLInputElement>) {
    if (e.key !== "Enter") return
    const q = query.trim()
    if (!q) return
    if (/^[0-9a-f]{6,}$/i.test(q)) {
      navigate("/traces")
      toast("已跳转请求追踪", `请在追踪列表检索 Trace：${q}`)
    } else {
      navigate("/models")
      toast("已跳转模型中心", `搜索关键词：${q}`)
    }
  }

  async function handleLogout() {
    try {
      await api.logout()
    } catch {
      // 网络异常或会话已失效时仍清除本地登录态
    }
    clearAuth()
    toast("已退出登录", "服务端会话已撤销，请重新登录控制台")
    navigate("/login", { replace: true })
  }

  return (
    <header className="sticky top-0 z-15 flex h-[70px] items-center justify-between border-b border-border bg-background/80 px-8 backdrop-blur-md">
      <div className="flex items-center gap-2 text-[13px]">
        <span className="text-muted-foreground">控制台</span>
        <b className="font-normal text-muted-foreground/70">/</b>
        <strong className="font-semibold">{titleForPath(pathname)}</strong>
      </div>

      <div className="flex items-center gap-2.5">
        <label className="flex h-9 w-[250px] items-center gap-2 rounded-lg border border-border bg-muted/50 px-2.5 text-muted-foreground transition-colors focus-within:border-ring focus-within:ring-[3px] focus-within:ring-ring/20">
          <Search className="size-4 shrink-0" />
          <input
            ref={searchRef}
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={handleSearchKeyDown}
            placeholder="搜索模型、Trace ID"
            className="w-full bg-transparent text-[13px] outline-none placeholder:text-muted-foreground"
          />
          <kbd className="shrink-0 whitespace-nowrap rounded border border-border bg-card px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
            ⌘ K
          </kbd>
        </label>

        <button
          type="button"
          aria-label="通知"
          onClick={() => toast("暂无新通知", "所有告警与安全事件均已处理")}
          className="relative grid size-9 cursor-pointer place-items-center rounded-lg border border-border bg-card text-muted-foreground transition-colors hover:text-foreground"
        >
          <Bell className="size-4" />
          <span className="absolute top-1.5 right-1.5 size-1.5 rounded-full border-2 border-card bg-destructive" />
        </button>

        <DropdownMenu>
          <DropdownMenuTrigger className="flex cursor-pointer items-center gap-2 rounded-lg px-1 py-0.5 text-left outline-none">
            <span className="grid size-9 place-items-center rounded-[9px] bg-accent font-bold text-accent-foreground">
              {avatarChar}
            </span>
            <span className="hidden flex-col md:flex">
              <strong className="text-[13px] leading-tight">{username}</strong>
              <small className="mt-0.5 text-[11px] text-muted-foreground">
                平台管理员
              </small>
            </span>
            <ChevronDown className="size-3.5 text-muted-foreground" />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-44">
            <DropdownMenuLabel>{username} · 平台管理员</DropdownMenuLabel>
            <DropdownMenuSeparator />
            <DropdownMenuItem onClick={() => navigate("/settings")}>
              账户与偏好
            </DropdownMenuItem>
            <DropdownMenuItem onClick={() => navigate("/keys")}>
              API 密钥管理
            </DropdownMenuItem>
            <DropdownMenuItem
              onClick={() =>
                toast("MaaS Gateway 文档", "控制面接口基于 OpenSpec /admin/v1 规范")
              }
            >
              帮助与文档
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem variant="destructive" onClick={() => void handleLogout()}>
              退出登录
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </header>
  )
}
