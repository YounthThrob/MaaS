import type { ReactNode } from "react"
import { Navigate, Route, Routes } from "react-router-dom"
import { AppShell } from "@/components/layout/AppShell"
import { ModelModal } from "@/components/ModelModal"
import { TraceDrawer } from "@/components/TraceDrawer"
import { isAuthenticated } from "@/lib/api"
import { Billing } from "@/views/Billing"
import { Keys } from "@/views/Keys"
import { Login } from "@/views/Login"
import { Models } from "@/views/Models"
import { Overview } from "@/views/Overview"
import { Routing } from "@/views/Routing"
import { Safety } from "@/views/Safety"
import { Settings } from "@/views/Settings"
import { Traces } from "@/views/Traces"

function RequireAuth({ children }: { children: ReactNode }) {
  if (!isAuthenticated()) {
    return <Navigate to="/login" replace />
  }
  return <>{children}</>
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route
        path="/*"
        element={
          <RequireAuth>
            <AppShell>
              <Routes>
                <Route path="/" element={<Overview />} />
                <Route path="/models" element={<Models />} />
                <Route path="/routing" element={<Routing />} />
                <Route path="/keys" element={<Keys />} />
                <Route path="/billing" element={<Billing />} />
                <Route path="/safety" element={<Safety />} />
                <Route path="/traces" element={<Traces />} />
                <Route path="/settings" element={<Settings />} />
                <Route path="*" element={<Navigate to="/" replace />} />
              </Routes>
              <ModelModal />
              <TraceDrawer />
            </AppShell>
          </RequireAuth>
        }
      />
    </Routes>
  )
}
