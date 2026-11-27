import { useEffect, useState, type FormEvent } from "react"
import { useNavigate } from "react-router-dom"
import { cn } from "cn"
import {
  api,
  ApiError,
  setAdminToken,
  setAuthenticated,
} from "@/lib/api"
import { useUI } from "@/lib/ui-context"

export function Login() {
  const navigate = useNavigate()
  const { toast } = useUI()
  const [username, setUsername] = useState("admin")
  const [password, setPassword] = useState("admin123")
  const [showPassword, setShowPassword] = useState(false)
  const [remember, setRemember] = useState(true)
  const [loading, setLoading] = useState(false)
  const [usernameError, setUsernameError] = useState(false)
  const [passwordError, setPasswordError] = useState<string | null>(null)
  const [securityModalOpen, setSecurityModalOpen] = useState(false)

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") setSecurityModalOpen(false)
    }
    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [])

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    const uEmpty = !username.trim()
    const pEmpty = !password.trim()
    setUsernameError(uEmpty)
    setPasswordError(pEmpty ? "请输入密码" : null)
    if (uEmpty || pEmpty) return

    setLoading(true)
    try {
      const res = await api.login({
        username: username.trim(),
        password,
        remember_me: remember,
      })
      setAdminToken(res.access_token, remember)
      setAuthenticated(remember, res.user.display_name || res.user.username)
      toast("登录成功", `欢迎回来，${res.user.display_name || res.user.username}`)
      navigate("/", { replace: true })
    } catch (err) {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        setPasswordError(err.message || "用户名或密码错误")
      } else {
        setPasswordError(
          err instanceof ApiError ? err.message : "无法连接网关认证服务，请确认后端已启动",
        )
      }
    } finally {
      setLoading(false)
    }
  }

  return (
    <main className="grid min-h-screen grid-cols-1 md:grid-cols-[42%_58%] lg:grid-cols-[minmax(480px,47%)_1fr]">
      {/* 左侧品牌与请求链路示意面板 */}
      <section
        aria-label="MaaS Gateway 产品介绍"
        className="relative isolate hidden flex-col overflow-hidden bg-[#11151e] px-8 pt-9 pb-8 text-white md:flex lg:px-[54px] lg:pt-[42px] lg:pb-[34px]"
      >
        {/* 背景径向光晕 */}
        <div
          aria-hidden
          className="pointer-events-none absolute top-[145px] -left-[210px] -z-10 size-[460px] rounded-full"
          style={{
            background: "radial-gradient(circle, rgba(89,85,222,0.26), transparent 68%)",
          }}
        />
        <div
          aria-hidden
          className="pointer-events-none absolute -right-[270px] -bottom-[170px] -z-10 size-[480px] rounded-full"
          style={{
            background: "radial-gradient(circle, rgba(41,170,139,0.15), transparent 68%)",
          }}
        />

        {/* Brand */}
        <header className="flex items-center gap-[13px]">
          <div
            aria-hidden
            className="flex size-[38px] items-end justify-center gap-[3px] rounded-[11px] bg-gradient-to-br from-[#7975f4] to-[#4d49cb] p-[9px] shadow-[0_7px_24px_rgba(93,89,222,0.28)]"
          >
            <span className="h-[11px] w-1 rounded bg-white" />
            <span className="h-[20px] w-1 rounded bg-white" />
            <span className="h-[15px] w-1 rounded bg-white" />
          </div>
          <div>
            <strong className="text-[20px] tracking-[0.01em]">MaaS</strong>
            <small className="mt-0.5 block text-[12px] tracking-[0.04em] text-[#858c9e]">
              Gateway Console
            </small>
          </div>
        </header>

        {/* Copy */}
        <div className="mt-[9vh] max-w-[610px] lg:mt-[11vh]">
          <p className="m-0 text-[12px] font-bold tracking-[0.14em] text-[#8d89f4]">
            Enterprise AI Infrastructure
          </p>
          <h1 className="mt-[18px] mb-6 text-[38px] leading-[1.16] font-bold tracking-[-0.035em] lg:text-[clamp(36px,4vw,56px)]">
            让每一次模型调用
            <br />
            可控、可见、可追溯
          </h1>
        </div>

        {/* Pipeline Orbit Visual — unified 560x330 coordinate system */}
        <div
          aria-label="请求处理链路示意"
          className="relative mt-8 aspect-[560/330] w-full max-w-[560px]"
        >
          {/* 同心轨道圆（以 MaaS Gateway 核心节点为圆心） */}
          <div className="pointer-events-none absolute top-1/2 left-[44.64%] size-[230px] -translate-x-1/2 -translate-y-1/2 rounded-full border border-[#7f7de0]/15" />
          <div className="pointer-events-none absolute top-1/2 left-[44.64%] size-[316px] -translate-x-1/2 -translate-y-1/2 rounded-full border border-[#44b397]/[0.09]" />

          {/* 连接路径（严格对齐节点中心，z-0 位于节点卡片下方） */}
          <svg
            viewBox="0 0 560 330"
            aria-hidden
            className="pointer-events-none absolute inset-0 z-0 size-full"
          >
            <defs>
              <linearGradient
                id="login-flow"
                gradientUnits="userSpaceOnUse"
                x1="68"
                y1="165"
                x2="478"
                y2="165"
              >
                <stop stopColor="#837ffc" />
                <stop offset="1" stopColor="#4ed2b2" />
              </linearGradient>
            </defs>
            {/* 01 Client -> MaaS Gateway */}
            <path
              d="M 68 165 C 128 165, 165 165, 250 165"
              fill="none"
              stroke="url(#login-flow)"
              strokeWidth="1.8"
              strokeDasharray="5 7"
              opacity="0.78"
              className="login-flow-path"
            />
            {/* MaaS Gateway -> 02 Safety */}
            <path
              d="M 250 165 C 325 125, 365 68, 456 68"
              fill="none"
              stroke="url(#login-flow)"
              strokeWidth="1.8"
              strokeDasharray="5 7"
              opacity="0.78"
              className="login-flow-path"
            />
            {/* MaaS Gateway -> 03 Router */}
            <path
              d="M 250 165 C 340 165, 390 165, 478 165"
              fill="none"
              stroke="url(#login-flow)"
              strokeWidth="1.8"
              strokeDasharray="5 7"
              opacity="0.78"
              className="login-flow-path"
            />
            {/* MaaS Gateway -> 04 Models */}
            <path
              d="M 250 165 C 325 205, 365 262, 456 262"
              fill="none"
              stroke="url(#login-flow)"
              strokeWidth="1.8"
              strokeDasharray="5 7"
              opacity="0.78"
              className="login-flow-path"
            />
          </svg>

          {/* 核心节点 MaaS Gateway (250, 165) */}
          <div className="absolute top-1/2 left-[44.64%] z-10 grid size-[112px] -translate-x-1/2 -translate-y-1/2 place-content-center rounded-full border border-[#827ef4]/45 bg-[#202334] text-center shadow-[0_0_0_11px_rgba(92,88,217,0.08),0_22px_50px_rgba(0,0,0,0.3)]">
            <span className="pointer-events-none absolute inset-[9px] rounded-full border border-white/[0.08]" />
            <strong className="text-[18px]">MaaS</strong>
            <small className="mt-[3px] text-[11px] text-[#969cac]">Gateway</small>
          </div>

          {/* 01 Client (68, 165) */}
          <div className="absolute top-1/2 left-[12.14%] z-10 flex -translate-x-1/2 -translate-y-1/2 items-center gap-2 whitespace-nowrap rounded-[9px] border border-[#343947] bg-[#1a1e29] px-3 py-[9px] text-[13px] text-[#c7cbd5] shadow-[0_10px_25px_rgba(0,0,0,0.22)]">
            <i className="text-[10px] font-bold not-italic text-[#7773ef]">01</i>
            <span>Client</span>
          </div>

          {/* 02 Safety (456, 68) */}
          <div className="absolute top-[20.61%] left-[81.43%] z-10 flex -translate-x-1/2 -translate-y-1/2 items-center gap-2 whitespace-nowrap rounded-[9px] border border-[#343947] bg-[#1a1e29] px-3 py-[9px] text-[13px] text-[#c7cbd5] shadow-[0_10px_25px_rgba(0,0,0,0.22)]">
            <i className="text-[10px] font-bold not-italic text-[#7773ef]">02</i>
            <span>Safety</span>
          </div>

          {/* 03 Router (478, 165) */}
          <div className="absolute top-1/2 left-[85.36%] z-10 flex -translate-x-1/2 -translate-y-1/2 items-center gap-2 whitespace-nowrap rounded-[9px] border border-[#343947] bg-[#1a1e29] px-3 py-[9px] text-[13px] text-[#c7cbd5] shadow-[0_10px_25px_rgba(0,0,0,0.22)]">
            <i className="text-[10px] font-bold not-italic text-[#7773ef]">03</i>
            <span>Router</span>
          </div>

          {/* 04 Models (456, 262) */}
          <div className="absolute top-[79.39%] left-[81.43%] z-10 flex -translate-x-1/2 -translate-y-1/2 items-center gap-2 whitespace-nowrap rounded-[9px] border border-[#343947] bg-[#1a1e29] px-3 py-[9px] text-[13px] text-[#c7cbd5] shadow-[0_10px_25px_rgba(0,0,0,0.22)]">
            <i className="text-[10px] font-bold not-italic text-[#7773ef]">04</i>
            <span>Models</span>
          </div>
        </div>

        {/* Trust Row */}
        <footer className="mt-auto flex flex-col gap-2 border-t border-[#292e3a] pt-6 text-[13px] text-[#9299a9] lg:flex-row lg:gap-7">
          <span>
            <i className="mr-1.5 not-italic text-[#4cc59d]">✓</i>私有化部署
          </span>
          <span>
            <i className="mr-1.5 not-italic text-[#4cc59d]">✓</i>多租户隔离
          </span>
          <span>
            <i className="mr-1.5 not-italic text-[#4cc59d]">✓</i>全链路审计
          </span>
        </footer>
      </section>

      {/* 右侧登录认证面板 */}
      <section className="flex min-h-screen min-w-0 flex-col bg-[#f7f8fa] px-[18px] py-5 md:px-7 md:py-7 lg:px-[50px] lg:pt-[30px] lg:pb-6">
        <div className="flex items-center justify-between gap-[22px] md:justify-end">
          <span className="rounded-full border border-[#e1e4eb] bg-white px-3 py-2 text-[10px] text-[#697080] md:text-[12px]">
            <i className="mr-2 inline-block size-[7px] rounded-full bg-[#2eb68a] shadow-[0_0_0_4px_rgba(46,182,138,0.12)]" />
            Private Cloud · cn-xinjiang
          </span>
          <button
            type="button"
            onClick={() => setSecurityModalOpen(true)}
            className="cursor-pointer border-0 bg-transparent text-[13px] font-semibold text-[#5e6472] hover:text-[#161923]"
          >
            安全说明
          </button>
        </div>

        <div className="m-auto w-full max-w-[440px] rounded-[16px] border border-[#e1e4eb] bg-white px-6 py-7 shadow-[0_18px_55px_rgba(29,34,48,0.07)] md:px-[34px] md:py-[34px] lg:px-[42px] lg:pt-[38px] lg:pb-8">
          {/* 移动端品牌头 */}
          <div className="mb-[34px] flex items-center gap-2.5 md:hidden">
            <div
              aria-hidden
              className="flex size-8 items-end justify-center gap-[3px] rounded-[9px] bg-gradient-to-br from-[#7975f4] to-[#4d49cb] p-[7px] shadow-[0_7px_24px_rgba(93,89,222,0.28)]"
            >
              <span className="h-[9px] w-1 rounded bg-white" />
              <span className="h-[16px] w-1 rounded bg-white" />
              <span className="h-[12px] w-1 rounded bg-white" />
            </div>
            <strong className="text-[16px]">MaaS Gateway</strong>
          </div>

          <p className="m-0 text-[12px] font-bold tracking-[0.14em] text-[#8b91a1]">
            ADMIN CONSOLE
          </p>
          <h2 className="mt-[9px] mb-2 text-[26px] font-bold tracking-[-0.025em] text-[#161923] md:text-[30px]">
            欢迎回来
          </h2>
          <p className="mb-6 text-[15px] text-[#747b8b]">
            使用管理员账号登录控制台
          </p>

          <form onSubmit={(e) => void handleSubmit(e)} noValidate>
            <label
              className="mb-[7px] block text-[13px] font-bold text-[#4e5462]"
              htmlFor="login-username"
            >
              用户名
            </label>
            <div
              className={cn(
                "flex h-12 items-center rounded-[9px] border bg-white px-3 transition-all focus-within:border-[#7773e8] focus-within:shadow-[0_0_0_3px_rgba(90,87,223,0.1)]",
                usernameError
                  ? "border-[#ca4d58] shadow-[0_0_0_3px_rgba(202,77,88,0.08)]"
                  : "border-[#d9dce4]",
              )}
            >
              <span className="w-6 text-[17px] text-[#797f8c]">◎</span>
              <input
                id="login-username"
                name="username"
                value={username}
                onChange={(e) => {
                  setUsername(e.target.value)
                  if (usernameError) setUsernameError(false)
                }}
                autoComplete="username"
                className="min-w-0 flex-1 border-0 bg-transparent text-[14px] text-[#282c36] outline-none"
              />
            </div>
            {usernameError && (
              <p role="alert" className="mt-[7px] text-[11px] text-[#ca4d58]">
                请输入用户名
              </p>
            )}

            <div className="mt-[19px] mb-[7px] flex items-center justify-between">
              <label
                className="text-[13px] font-bold text-[#4e5462]"
                htmlFor="login-password"
              >
                密码
              </label>
              <button
                type="button"
                onClick={() => setSecurityModalOpen(true)}
                className="cursor-pointer border-0 bg-transparent p-0 text-[11px] font-bold text-[#5653cc] hover:underline"
              >
                忘记密码？
              </button>
            </div>
            <div
              className={cn(
                "flex h-12 items-center rounded-[9px] border bg-white px-3 transition-all focus-within:border-[#7773e8] focus-within:shadow-[0_0_0_3px_rgba(90,87,223,0.1)]",
                passwordError
                  ? "border-[#ca4d58] shadow-[0_0_0_3px_rgba(202,77,88,0.08)]"
                  : "border-[#d9dce4]",
              )}
            >
              <span className="w-6 text-[17px] text-[#797f8c]">⌘</span>
              <input
                id="login-password"
                name="password"
                type={showPassword ? "text" : "password"}
                value={password}
                onChange={(e) => {
                  setPassword(e.target.value)
                  if (passwordError) setPasswordError(null)
                }}
                autoComplete="current-password"
                className="min-w-0 flex-1 border-0 bg-transparent text-[14px] text-[#282c36] outline-none"
              />
              <button
                type="button"
                onClick={() => setShowPassword((v) => !v)}
                aria-label={showPassword ? "隐藏密码" : "显示密码"}
                className="cursor-pointer border-0 bg-transparent p-1.5 text-[12px] font-bold text-[#5c61a5]"
              >
                {showPassword ? "隐藏" : "显示"}
              </button>
            </div>
            {passwordError && (
              <p role="alert" className="mt-1.5 text-[11px] text-[#ca4d58]">
                {passwordError}
              </p>
            )}

            <label className="my-[18px] flex w-max cursor-pointer items-center">
              <input
                type="checkbox"
                checked={remember}
                onChange={(e) => setRemember(e.target.checked)}
                className="sr-only"
              />
              <span
                className={cn(
                  "relative mr-2 inline-block size-[17px] rounded-[4px] border transition-colors",
                  remember
                    ? "border-[#5a57df] bg-[#5a57df]"
                    : "border-[#cfd2da] bg-white",
                )}
              >
                {remember && (
                  <span className="absolute top-[4px] left-[3px] h-1 w-2 -rotate-45 border-b-2 border-l-2 border-white" />
                )}
              </span>
              <b className="text-[12px] font-medium text-[#636a78]">
                在此设备保持登录 8 小时
              </b>
            </label>

            <button
              type="submit"
              disabled={loading}
              className="grid h-12 w-full cursor-pointer place-items-center rounded-[9px] border-0 bg-[#5a57df] text-[14px] font-bold text-white shadow-[0_8px_18px_rgba(90,87,223,0.2)] transition-colors hover:bg-[#4744c7] disabled:opacity-75"
            >
              {loading ? (
                <i
                  aria-hidden
                  className="block size-[18px] animate-spin rounded-full border-2 border-white/35 border-t-white"
                />
              ) : (
                <span>进入控制台</span>
              )}
            </button>
          </form>

          <div className="my-5 flex items-center gap-3 text-[11px] text-[#a2a7b2] before:h-px before:flex-1 before:bg-[#eceef2] after:h-px after:flex-1 after:bg-[#eceef2]">
            <span>或</span>
          </div>

          <button
            type="button"
            disabled
            className="flex h-[50px] w-full cursor-not-allowed items-center justify-center gap-2.5 rounded-[9px] border border-[#e1e3e9] bg-[#f8f9fb] text-[#8d93a0]"
          >
            <span className="grid size-[26px] place-items-center rounded-[6px] border border-[#d8dae1] text-[12px] font-extrabold">
              S
            </span>
            <span className="text-left">
              <strong className="block text-[12px]">使用企业 SSO</strong>
              <small className="mt-0.5 block text-[10px] font-normal">
                尚未配置
              </small>
            </span>
          </button>

          <p className="mt-5 mb-0 text-center text-[11px] text-[#8c929e]">
            无法访问？请联系平台管理员或查看{" "}
            <button
              type="button"
              onClick={() => setSecurityModalOpen(true)}
              className="cursor-pointer border-0 bg-transparent p-0 font-bold text-[#5653cc] hover:underline"
            >
              访问指南
            </button>
          </p>
        </div>

        <footer className="mt-6 flex justify-between text-[11px] text-[#a2a7b1] md:mt-0">
          <span>© 2026 MaaS Platform</span>
          <span>v0.1.0</span>
        </footer>
      </section>

      {/* 安全访问说明弹窗 */}
      {securityModalOpen && (
        <div
          className="fixed inset-0 z-20 flex items-center justify-center bg-[#0a0d14]/54 p-5 backdrop-blur-[3px]"
          onClick={(e) => {
            if (e.target === e.currentTarget) setSecurityModalOpen(false)
          }}
        >
          <section
            role="dialog"
            aria-modal="true"
            aria-labelledby="security-title"
            className="w-full max-w-[500px] rounded-[14px] bg-white p-[26px] shadow-[0_30px_80px_rgba(0,0,0,0.28)]"
          >
            <header className="flex justify-between">
              <div>
                <p className="m-0 text-[12px] font-bold tracking-[0.14em] text-[#8b91a1]">
                  SECURE ACCESS
                </p>
                <h2
                  id="security-title"
                  className="mt-1.5 mb-5 text-[22px] font-bold text-[#161923]"
                >
                  安全访问说明
                </h2>
              </div>
              <button
                type="button"
                aria-label="关闭"
                onClick={() => setSecurityModalOpen(false)}
                className="grid size-[30px] cursor-pointer place-items-center rounded-[7px] border-0 bg-[#f0f1f4] text-[20px] leading-none text-[#69707e]"
              >
                ×
              </button>
            </header>
            <div className="border-t border-[#e1e4eb]">
              <div className="flex gap-[13px] border-b border-[#e1e4eb] py-4">
                <span className="grid size-7 shrink-0 place-items-center rounded-[7px] bg-[#efefff] text-[10px] font-extrabold text-[#5653c8]">
                  01
                </span>
                <p className="m-0">
                  <strong className="text-[14px]">登录成功后应签发短期会话</strong>
                  <small className="mt-1 block text-[12px] leading-[1.6] text-[#858c99]">
                    浏览器不应直接持有长期 Admin Master Token。
                  </small>
                </p>
              </div>
              <div className="flex gap-[13px] border-b border-[#e1e4eb] py-4">
                <span className="grid size-7 shrink-0 place-items-center rounded-[7px] bg-[#efefff] text-[10px] font-extrabold text-[#5653c8]">
                  02
                </span>
                <p className="m-0">
                  <strong className="text-[14px]">控制面与数据面凭证必须隔离</strong>
                  <small className="mt-1 block text-[12px] leading-[1.6] text-[#858c99]">
                    管理员账号不可替代虚拟 Key 调用模型数据面接口。
                  </small>
                </p>
              </div>
              <div className="flex gap-[13px] border-b border-[#e1e4eb] py-4">
                <span className="grid size-7 shrink-0 place-items-center rounded-[7px] bg-[#efefff] text-[10px] font-extrabold text-[#5653c8]">
                  03
                </span>
                <p className="m-0">
                  <strong className="text-[14px]">异常访问需要进入审计链路</strong>
                  <small className="mt-1 block text-[12px] leading-[1.6] text-[#858c99]">
                    认证失败、来源 IP 与操作结果应写入安全审计事件。
                  </small>
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => setSecurityModalOpen(false)}
              className="mt-5 h-[42px] w-full cursor-pointer rounded-[8px] border-0 bg-[#161923] text-[13px] font-bold text-white"
            >
              我知道了
            </button>
          </section>
        </div>
      )}
    </main>
  )
}
