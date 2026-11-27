# MaaS Gateway 控制台

基于 [MaaS Gateway PRD](../../PRD.md) 的企业级管理控制台前端，以 **React + TypeScript + Tailwind CSS v4 + shadcn/ui** 重实现。

> 原型参考：`../maas-gateway-console-prototype/`（原生 HTML/CSS/JS）。本工程保留其全部信息架构与交互，并升级为组件化、可扩展的生产级实现。

## 功能

- **总览**：实时指标、请求趋势、模型健康度、路由分布与实时事件
- **模型中心**：私有推理节点 / 公有云 API 的统一注册与健康管理
- **路由策略**：硬过滤 → 合规边界 → 加权打分 → Fallback 的规则编排
- **租户与 Key**：虚拟 Key、成本中心、模型权限与限流配额
- **用量与账单**：预算卡、费用趋势堆叠图
- **安全策略**：PII 检测 / 注入检测 / 内容审核 / 日志脱敏
- **请求追踪**：Trace 检索与请求链路详情抽屉
- **系统设置**：信息架构占位

## 技术栈

| 领域 | 选型 |
| :--- | :--- |
| 框架 | React 19 + TypeScript 7 |
| 构建 | Vite 8 |
| 样式 | Tailwind CSS v4（CSS-first 设计令牌） |
| 组件 | shadcn/ui（Radix UI + cva） |
| 路由 | react-router-dom 7 |
| 图标 | lucide-react |
| 字体 | Sora Variable（展示）/ JetBrains Mono（数据与标识） |

## 开发

```bash
npm install
npm run dev        # http://localhost:5173
npm run build      # tsc -b && vite build
npm run lint       # oxlint
npm run preview    # 预览生产构建
```

## 目录结构

```text
src/
├── components/
│   ├── ui/             # shadcn/ui 基础组件
│   ├── layout/         # AppShell / Sidebar / Topbar
│   ├── charts.tsx      # 自绘 SVG/CSS 图表（面积、环形、柱状、迷你图）
│   ├── ModelModal.tsx  # 注册模型对话框
│   ├── TraceDrawer.tsx # 请求链路抽屉
│   └── presentational.tsx
├── views/              # 八个路由视图
├── data/               # 静态演示数据与导航配置
└── lib/                # cn 工具、UI 上下文（toast / modal / drawer）
```

## 说明

- 演示数据为静态 mock，生产环境应替换为 `/admin/v1` 控制面 API 调用。
- 设计令牌集中在 `src/index.css`（`--background`、`--primary`、`--ink-*`、`--chart-*` 等），通过 `@theme inline` 映射为 Tailwind 工具类。
