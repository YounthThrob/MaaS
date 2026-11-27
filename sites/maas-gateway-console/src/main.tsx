import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import { BrowserRouter } from "react-router-dom"
import "@fontsource-variable/sora"
import "@fontsource/jetbrains-mono/400.css"
import "@fontsource/jetbrains-mono/500.css"
import "@fontsource/jetbrains-mono/600.css"
import "@fontsource/jetbrains-mono/700.css"
import "./index.css"
import { TooltipProvider } from "@/components/ui/tooltip"
import { UIProvider } from "@/lib/ui-context"
import App from "./App"

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <TooltipProvider>
        <UIProvider>
          <App />
        </UIProvider>
      </TooltipProvider>
    </BrowserRouter>
  </StrictMode>,
)
