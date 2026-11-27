import { useEffect, useState } from "react"
import { NavLink } from "react-router-dom"
import { cn } from "cn"
import { navSections } from "@/data/nav"
import { api } from "@/lib/api"
import { useUI } from "@/lib/ui-context"

function BrandMark() {
  return (
    <span className="grid size-9 shrink-0 place-items-center rounded-[10px] bg-gradient-to-br from-[#706bf2] to-[#4c48c8]">
      <span className="flex items-end gap-[3px]">
        <i className="h-2.5 w-1 rounded-sm bg-white" />
        <i className="h-[18px] w-1 rounded-sm bg-white" />
        <i className="h-3.5 w-1 rounded-sm bg-white" />
      </span>
    </span>
  )
}

export function Sidebar() {
  const { dataVersion } = useUI()
  const [modelCount, setModelCount] = useState<number | undefined>(undefined)

  useEffect(() => {
    let cancelled = false
    api
      .listModels(100)
      .then((res) => {
        if (!cancelled) setModelCount(res.data.length)
      })
      .catch(() => {
        // 离线时静默忽略，不阻塞侧边栏渲染
      })
    return () => {
      cancelled = true
    }
  }, [dataVersion])

  return (
    <aside className="fixed inset-y-0 left-0 z-20 flex w-[236px] max-md:w-[68px] flex-col bg-ink-900 px-4 max-md:px-2.5 py-6 text-ink-foreground">
      <div className="flex items-center gap-3 px-2.5 pb-6 max-md:justify-center max-md:px-0">
        <BrandMark />
        <div className="max-md:hidden">
          <strong className="text-[18px] font-semibold tracking-[0.02em]">MaaS</strong>
          <small className="block font-mono text-[10px] tracking-[0.08em] text-ink-muted">
            GATEWAY CONSOLE
          </small>
        </div>
      </div>

      <nav className="flex flex-col gap-0.5" aria-label="主导航">
        {navSections.map((section) => (
          <div key={section.title}>
            <p className="mx-3 mt-5 mb-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-ink-300 max-md:hidden">
              {section.title}
            </p>
            {section.items.map((item) => {
              const badgeCount = item.to === "/models" ? modelCount : item.count
              return (
                <NavLink
                  key={item.to}
                  to={item.to}
                  end={item.to === "/"}
                  title={item.label}
                  className={({ isActive }) =>
                    cn(
                      "group relative flex items-center gap-2.5 rounded-lg px-3 max-md:justify-center max-md:px-2 py-2.5 text-[14px] text-[#aeb3c1] transition-colors hover:bg-ink-800 hover:text-white",
                      isActive && "bg-ink-700 font-semibold text-white",
                    )
                  }
                >
                  {({ isActive }) => (
                    <>
                      {isActive && (
                        <span className="absolute -left-4 max-md:-left-2.5 h-[22px] w-[3px] rounded-r-[3px] bg-[#7772f3]" />
                      )}
                      <item.icon
                        className={cn(
                          "size-[17px] shrink-0",
                          isActive ? "text-[#8b87ff]" : "text-ink-muted",
                        )}
                      />
                      <span className="max-md:hidden">{item.label}</span>
                      {badgeCount !== undefined && (
                        <span className="ml-auto rounded-full bg-ink-600 px-1.5 py-px font-mono text-[10px] text-ink-muted max-md:hidden">
                          {badgeCount}
                        </span>
                      )}
                      {item.alert && (
                        <span className="ml-auto size-1.5 rounded-full bg-[#f0a64a] max-md:hidden" />
                      )}
                    </>
                  )}
                </NavLink>
              )
            })}
          </div>
        ))}
      </nav>

      <div className="mt-auto border-t border-ink-800 px-2.5 pt-4 max-md:hidden">
        <div className="flex items-center gap-2 text-[13px] text-[#aab0be]">
          <span className="pulse-dot size-1.5 rounded-full bg-[#39c28b]" />
          网关运行正常
        </div>
        <p className="mt-2 pl-4 font-mono text-[10px] text-ink-300">
          v0.1.0 · cn-xinjiang
        </p>
      </div>
    </aside>
  )
}
