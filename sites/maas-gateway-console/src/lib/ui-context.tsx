import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react"
import { AlertCircle, Check } from "lucide-react"
import { cn } from "cn"

type ToastVariant = "success" | "error"

interface ToastMessage {
  id: number
  title: string
  message: string
  variant: ToastVariant
}

interface UIContextValue {
  toast: (title: string, message: string, variant?: ToastVariant) => void
  modelOpen: boolean
  openModel: () => void
  closeModel: () => void
  traceId: string | null
  openTrace: (id: string) => void
  closeTrace: () => void
  dataVersion: number
  notifyDataChanged: () => void
}

const UIContext = createContext<UIContextValue | null>(null)

function Toast({ message }: { message: ToastMessage | null }) {
  const open = message !== null

  return (
    <div
      aria-live="polite"
      className={cn(
        "fixed right-6 z-[80] flex items-center gap-3 rounded-xl bg-ink-900 px-4 py-3 text-white shadow-[0_12px_32px_rgba(0,0,0,0.22)] transition-all duration-300",
        open ? "translate-y-0 opacity-100" : "pointer-events-none translate-y-3 opacity-0",
      )}
      style={{ bottom: open ? "24px" : "-100px" }}
    >
      {message && (
        <>
          <span
            className={cn(
              "grid size-6 shrink-0 place-items-center rounded-full text-white",
              message.variant === "error" ? "bg-destructive" : "bg-success",
            )}
          >
            {message.variant === "error" ? (
              <AlertCircle className="size-3.5" strokeWidth={2.5} />
            ) : (
              <Check className="size-3.5" strokeWidth={3} />
            )}
          </span>
          <div>
            <strong className="block text-xs font-semibold">{message.title}</strong>
            <p className="mt-0.5 text-[10px] text-ink-muted">{message.message}</p>
          </div>
        </>
      )}
    </div>
  )
}

export function UIProvider({ children }: { children: ReactNode }) {
  const [toastMsg, setToastMsg] = useState<ToastMessage | null>(null)
  const [modelOpen, setModelOpen] = useState(false)
  const [traceId, setTraceId] = useState<string | null>(null)
  const [dataVersion, setDataVersion] = useState(0)
  const timerRef = useRef<number | null>(null)

  const toast = useCallback(
    (title: string, message: string, variant: ToastVariant = "success") => {
      if (timerRef.current) window.clearTimeout(timerRef.current)
      setToastMsg({ id: Date.now(), title, message, variant })
      timerRef.current = window.setTimeout(() => setToastMsg(null), 3200)
    },
    [],
  )

  const openModel = useCallback(() => setModelOpen(true), [])
  const closeModel = useCallback(() => setModelOpen(false), [])
  const openTrace = useCallback((id: string) => setTraceId(id), [])
  const closeTrace = useCallback(() => setTraceId(null), [])
  const notifyDataChanged = useCallback(() => setDataVersion((v) => v + 1), [])

  const value = useMemo<UIContextValue>(
    () => ({
      toast,
      modelOpen,
      openModel,
      closeModel,
      traceId,
      openTrace,
      closeTrace,
      dataVersion,
      notifyDataChanged,
    }),
    [
      toast,
      modelOpen,
      openModel,
      closeModel,
      traceId,
      openTrace,
      closeTrace,
      dataVersion,
      notifyDataChanged,
    ],
  )

  return (
    <UIContext.Provider value={value}>
      {children}
      <Toast message={toastMsg} />
    </UIContext.Provider>
  )
}

export function useUI(): UIContextValue {
  const ctx = useContext(UIContext)
  if (!ctx) throw new Error("useUI 必须在 UIProvider 内使用")
  return ctx
}
