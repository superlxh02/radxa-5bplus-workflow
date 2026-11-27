# ROCK PANEL 视觉规范（0.3.0）

本文件是面板改版的唯一视觉契约。所有页面、组件、内联样式都从这里取 token，不再出现硬编码色值。

## 定位

ROCK 5B+ 是放在工作台上的单板计算机，使用者是天天开终端的人。界面气质取自**实验台仪器 + 运维控制台**：深色导轨、白色仪表盘面、细线分区、等宽数字。不要做成通用 SaaS 模板。

三条原则：

1. **结构承担信息**：分区靠 1px 细线和标题层级，不靠一块块圆角卡片堆叠。
2. **数字是主角**：指标、端口、路径、PID 用等宽 + `tabular-nums`，右对齐或列对齐。
3. **克制**：一个主强调色（墨绿），一个信号色（铜橙）只用于趋势/在线/温度这类"活"的信息；语义色只表达状态。

## Token（写在 `styles.css` 的 `:root`）

```
--ink:        #14181b   主文字
--ink-2:      #3d474c   次级文字
--muted:      #6a757a   说明文字 / 表头
--faint:      #98a1a5   占位、禁用文字
--line:       #dcdfdc   1px 分隔线 / 卡片描边
--line-soft:  #ecedea   表格内分隔
--surface:    #ffffff
--canvas:     #f2f3f1   页面底色
--rail:       #15191b   侧栏
--rail-2:     #1e2426   侧栏 hover / 内嵌块
--rail-line:  #2b3336   侧栏分隔线
--rail-ink:   #e6eae8   侧栏主文字
--rail-muted: #8b979a   侧栏次级

--accent:      #1d5f51  主强调（按钮、选中、链接）
--accent-deep: #164a3f  hover
--accent-soft: #e7f0ed  浅底
--signal:      #c0622c  铜橙：实时趋势、温度、需要注意的活数据
--signal-soft: #f7ece4
--ok:          #2e7d4f
--ok-soft:     #e8f2ec
--warn:        #a5761c
--warn-soft:   #f6efdf
--danger:      #b33a2b
--danger-soft: #f8ebe8
--data-1:      #1d5f51  图表系列 1
--data-2:      #c0622c  图表系列 2
--data-3:      #3f6b7d  图表系列 3（RX / 下行）
```

圆角：卡片/面板 `6px`，按钮/输入 `4px`，标签 `3px`。**不要**大圆角、不要彩色渐变、不要大阴影；仅浮层（下拉、弹窗）用 `0 10px 30px rgba(19,25,28,.14)`。

字体：

```
--sans: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Noto Sans SC", "Microsoft YaHei", sans-serif;
--mono: ui-monospace, "SF Mono", "JetBrains Mono", "Cascadia Mono", Menlo, Consolas, monospace;
```

字号阶梯：11（角标）、12（说明/表头）、13（表格/表单）、14（正文/导航）、15（区块标题）、20（页面标题）、28（指标值）。行高 1.5；标题 1.3。禁用大写字母拉宽的"eyebrow"样式。

间距阶梯：4 / 8 / 12 / 16 / 20 / 24 / 32 / 40。页面左右内边距 28px，区块间距 20px。

## 骨架

- 左侧导轨 232px 固定，深色 `--rail`，顶部 wordmark（`ROCK PANEL` + `5B+ 控制台`），中部导航按功能分两组（**监控**：总览、CPU、进程、存储、网络、温控；**运维**：文件、Docker、代理），底部连接状态 + 账号区。
- 顶栏 60px，吸附在内容区顶部：左侧页面标题 + 一句说明，右侧实时指示、采样时间、刷新、账号（角色标签 + 退出）。
- 内容区最大宽 1560px，页面用 `.page` 包裹。
- 导航项：34px 高、11px 水平内边距、4px 圆角；选中态 = `--rail-2` 底 + 左侧 2px `--accent-soft`? **不用**亮色块，选中用浅色 2px 左竖条 `--signal`，文字 `--rail-ink`。

## 组件契约（styles.css 已实现，组件直接套类名）

- `.metric-strip` > `.metric-cell`：一条带描边的横向指标带，格子之间 1px 竖线。`.metric-label` 12px muted，`.metric-value` 28px mono，`.metric-sub` 12px muted。**替代**首页四张散卡片。
- `.card` / `.card-head`（标题 + 右侧操作）/ `.card-body`：白底、1px 描边、6px 圆角、无阴影。
- `.btn`（描边白底，32px 高）/ `.btn.primary` / `.btn.ghost` / `.btn.danger` / `.btn.sm`（28px）/ `.icon-btn`（32px 方形）。
- `.field`（label + input/select）、`.input`、`.select`、`.switch`（34×20，开启 `--accent`）、`.seg`（分段控件）、`.tabs`（下划线式，不用胶囊）。
- `.tag`（状态角标，12px，浅底深字：`.ok` `.warn` `.danger` `.accent` `.muted`）。
- `.data-table`：13px，表头 12px muted 粘性，行高 36px，hover `#f7f8f6`，数字列右对齐 mono。
- `.kv`（键值对行）、`.rule`（1px 分隔）、`.empty`（空态：一句说明 + 一个操作）。
- 只读态：根节点加 `.read-only`；动作按钮 `disabled`，`title="只读账号：仅可查看数据"`；顶部显示 `.tag.warn` 「只读」。

## 图标

`src/Icon.vue` 提供 1.6px 描边的内联 SVG 图标集（board / chip / memory / network / thermometer / gauge / layers / ssd / sdcard / hdd / usb / container / fan / shield / folder / file / link / server / terminal / clock / sliders / power / refresh / upload / download 等），统一 `currentColor`，尺寸 13-18px。所有指标标签、卡片标题、页面标题、侧栏导航与主要动作都必须配图标；禁止使用 emoji 或第三方图标包（CSP 禁外链）。

## 布局

主区左右留白自适应：`clamp(16px, 2.6vw, 56px)`，内容不限最大宽度铺满；窗口越宽留白随之增长但封顶，保证不同窗口比例下横向间隙观感一致。

## 登录页

居中布局：顶部居中 brand（`board` 图标 + ROCK 5B+ 控制台）；背景 `#eef0ea`、中央 412px 暖白卡（`#f6f7f1`，1px `#c8cec4` 描边 + 顶部 22px 墨绿短线 + 极浅投影，输入框 `#fcfcf8`）承载「账号登录」表单（用户名、密码、登录）与账号说明/限流提示；卡下方为设备、平台、面板三格规格。背景为浅色网格 + 大号板卡线稿（opacity .085）+ 四角 mono 标签（RK3588 / 8 核、Arch Linux arm64、eth0 192.168.50.100、面板 0.3.0）。禁止渐变光斑、禁止插画。

## 参考

改版方法论参考 [anthropics/skills](https://github.com/anthropics/skills) 的 `frontend-design` 与 `theme-factory`（MIT）：先定 token 再动手、结构承担信息、动效只在有因果时使用、拒绝通用 SaaS 模板。此处只吸收方法，不引入任何外部依赖或外链字体。

## 反例（出现即返工）

- 彩色渐变、玻璃拟态、发光边框、emoji 图标
- 每块内容都套一张圆角大卡片 + 灰阴影
- 10px 以下小字、`#8bcab6` 这类低对比浅绿文字
- 满屏胶囊标签、`A · B · C` 元信息串
- 图表里出现 4 种以上颜色；状态色和强调色混用

## 无障碍与响应

- 所有交互元素可见 focus 环：`outline: 2px solid var(--accent); outline-offset: 2px`。
- 文字对比 ≥ 4.5:1（`--muted` 已满足白底）。
- 断点：1600（内容收窄）、1200（侧栏 200px、网格降列）、900（侧栏抽屉、单列）、640（指标带两列、表格横滚）。
- `prefers-reduced-motion` 下关闭脉冲与过渡。
