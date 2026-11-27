import type { ReactNode } from "react"
import { Sidebar } from "./Sidebar"
import { Topbar } from "./Topbar"

export function AppShell({ children }: { children: ReactNode }) {
  return (
    <div className="min-h-screen">
      <Sidebar />
      <div className="ml-[236px] max-md:ml-[68px]">
        <Topbar />
        <main className="dot-grid min-h-[calc(100vh-70px)]">
          <div className="mx-auto max-w-[1600px] px-8 py-7 pb-14 max-md:px-4">
            {children}
          </div>
        </main>
      </div>
    </div>
  )
}
