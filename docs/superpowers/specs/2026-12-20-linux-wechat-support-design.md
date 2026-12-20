# Linux 微信支持设计（并行实现 + 薄分发）

- 日期：2026-12-20
- 状态：已批准（2026-12-20，用户审阅通过）
- 相关 spike 数据：`data/tmp/linux-spike/`（flows.jsonl、flow_logger.py，临时产物，不进产品）

## 1. 意图与为什么

两个原始诉求：

1. **自动打开指定微信公众号**（例如微信号 `lhktzb` =「走进老河口统战」）并拉取文章。现状：程序只识别"用户已手动打开"的公众号主页窗口，无自动打开能力。
2. **支持 Linux 上的微信**。现状：项目 Windows-only（UIA 自动化 + 注册表系统代理 + Windows 证书体系）；用户日常在 Linux（GNOME/Wayland + XWayland）上开发使用，官方 Linux 微信 4.1.1.4 与 Windows 版同源架构（Qt 主窗口 + WeChatAppEx Chromium 内核）。

2026-12 的 Linux spike 已验证整条通路可行（结论见附录 A）。用户已拍板：

- 改造方案选 **A：Linux 并行实现 + 薄分发层**（B 完整抽象重构、C AT-SPI 直读正文均被否，理由见 §4）。
- 自动打开公众号能力 **先只做 Linux**，Windows 维持现状。

## 2. 目标 / 非目标 / 反目标

### 目标

- **G1**：Linux（GNOME + XWayland + 官方微信 4.x）上跑通完整采集主流程：定位/打开公众号主页 → 读文章卡片列表 → 点击文章 → 捕获文章 HTML → 解析 → 归档（复用现有解析/归档/SQLite/Huey/FastAPI/pywebview 层）。
- **G2**：自动打开指定公众号——账号标识经任务表单输入（用户拍板，见 §5.4），通过搜一搜页自动化（输入账号名 → 搜索 → 点账号结果 → 主页打开），仅 Linux。
- **G3**：Windows 行为零变化，现有流程无需回归重测（分发层默认走 Windows 现状代码路径）。
- **G4**：文章 HTML 捕获有双通路：MITM 主通路（点击文章 → 按"重新加载" → 捕获主文档）+ 重请求兜底通路（Chrome UA + 公开参数，已验证 200）。

### 非目标

- Windows 侧搜一搜自动化（G2 仅 Linux；将来若做，UIA 版另行设计）。〔更新 2026-12-20：Windows 版已实现，见 `src/modules/window/windows_search_automator.py`（Win32 枚举 + PostMessage 点击/WM_CHAR 输入，无物理鼠标），不再是延后项。〕
- 非 GNOME 桌面环境（KDE 等 gsettings 不可用）；纯 Wayland 无 XWayland 的会话（微信窗口不在 X11 上，xwininfo/xprop 不可见）。
- 其他 Linux 微信构建（3.x、wine/Proton 版）。
- 把 Windows 现有代码重构成平台接口（方案 B 被否；本设计的"薄分发"不做此事）。
- 评论采集的 Linux 适配：本期范围外。评论相关服务（comment_collect_service 等）依赖窗口交互的部分在 Linux 上不可用；纯 MITM XHR 捕获部分理论可复用，但列为后续独立设计。
- 离线缓存模块（offline_cache_*）的 Linux 适配：其平台依赖由实施者确认，若含 Windows 专用组件则同样列为后续。

### 反目标

- 不修改微信数据文件（~/.xwechat、xwechat_files），不绕过或伪造微信登录态。
- 不在主采集路径引入新的重型浏览器依赖（如 Playwright 驱动微信窗口）。
- 不长期占用用户系统代理：捕获窗口必须短，结束即恢复。

## 3. 约束（spike 实证，2026-12-19/20）

- **C1 a11y 开关前置**：AT-SPI 控件树物化需要 `org.gnome.desktop.a11y.applications screen-reader-enabled=true`，且只对**开关打开后新开的**渲染进程生效；老进程即使开开关也不物化。产品必须检查/置位开关，并处理"已开窗口不物化"（提示重开页面，见 V8）。
- **C2 Orca 副作用**：开关置 true 后 systemd 会不断复活 Orca 屏幕阅读器（kill 无效，关开关才退出），朗读屏幕干扰用户。缓解手段待验证（V4）；无法抑制时必须显式告知用户。
- **C3 Qt 主窗口不可自动化**：微信主窗口（Qt 定制构建）无 AT-SPI 树，只能靠 X11 键盘事件模拟（XTest/xdotool，待验证 V3）；搜一搜页、公众号主页、文章页（均为 WeChatAppEx）有完整 AT-SPI 树，可自动化。
- **C4 文章主文档原生注入**：文章 `/s?` 主 HTML 的首次导航不走 Chromium 网络栈（微信原生层预取/注入，疑似 ilink 通道），MITM 捕获不到；**按文章窗口工具栏"重新加载"按钮可强制走真实网络**，主文档（实测 895KB，含全参数 URL）被完整捕获。公众号主页窗口没有"重新加载"按钮（特殊窗口类型，无浏览器工具栏）。
- **C5 系统代理**：WeChatAppEx 遵守 gsettings 系统代理（`org.gnome.system.proxy`）；gsettings 代理全局生效（浏览器等所有 GNOME 应用都走），改动须快照/恢复、窗口期短。
- **C6 CA 信任**：Chromium 系（WeChatAppEx）读 NSS 证书库 `~/.pki/nssdb`；用 certutil（libnss3-tools）装入 mitmproxy CA 后零 TLS 错误。`system.yaml` 现有 `ca_cert_path: .mitmproxy/mitmproxy-ca-cert.cer` 为 Windows 格式，Linux 需 `.pem`（路径处理见 §5.6）。
- **C7 重请求 UA**：MicroMessenger UA + 无微信会话 → 302 验证码页（wappoc_appmsgcaptcha）；**普通 Chrome UA → 200 完整 HTML**。已验证组合：公开参数（`__biz/mid/idx/sn/chksm`，去掉 key/sessionid 等）+ 项目现有 `CHROME_USER_AGENT` → 200、3.96MB、`js_content`×21、`createTime` 可解析。
- **C8 版本依赖**：全部结论基于官方微信 4.1.1.4（/opt/wechat/wechat；WeChatAppEx 位于 /opt/wechat/RadiumWMPF/runtime/WeChatAppEx）。按钮名（"重新加载""搜索"等）、树结构、原生注入行为随版本可能变化。
- **C9 X11 可见性**：微信窗口走 XWayland，xwininfo/xprop 可用；窗口→进程用 `_NET_WM_PID` 属性 → `/proc/<pid>/exe` 路径匹配 WeChatAppEx。AT-SPI 侧 WeChatAppEx 注册为独立 app，frame 名与窗口标题对应（"公众号"/"微信"等）。
- **C10 文章点击行为**：公众号主页点文章卡片 → 在**同窗口新标签页**打开（document web 标题变为文章标题），与 Windows"文章标签"行为类似但窗口组织不同（Windows 是独立文章窗口，Linux 实测为标签页）。
- **C11 控件树读取能力**：主页 21 篇文章卡片完整可读（标题+阅读数+点赞数+坐标）；按钮带 Action 接口（`get_n_actions()=2`、`do_action(0)` = press），点击无需坐标模拟。
- **C12 登录前提（评审轮新增）**：整条流程以**微信客户端已登录**为前提——主文档 URL 的 `key` 参数、公众号主页、文章列表全部依赖登录态；matcher 的非空 `key` 要求隐含依赖此前提。产品不主动检测登录态，但文档、诊断与失败提示须明示该前提。

## 4. 方案记录（用户已选 A）

- **A. Linux 并行实现 + 薄分发层（选用）**：不动 Windows 代码路径；在已存在的工厂注入点（`WindowRuntimeFactory` 的 `*_factory` 参数、`capture_runtime_factory`/`mitm_capture_process` 的 `system_proxy_factory`）按平台选 Windows 或 Linux 实现集合。优点：Windows 零风险、落地最快、解析/归档/队列/API 层全复用；缺点：编排层有少量重复。
- **B. 完整双平台抽象重构（否）**：抽 PlatformAdapter 接口、两平台都重构走接口。架构最干净但改动面大、Windows 流程需全量回归、周期最长。可将来 Linux 成一等公民时从 A 演化到 B。
- **C. AT-SPI 直读正文、不碰 MITM（否）**：丢失原始 HTML（项目以 origin/main.html 为证据归档）、拿不到图片 URL、评论结构不全；且 a11y 开关前置（C1/C2 副作用）依然躲不掉。MITM+reload 通路已验证（C4），C 的优势基本消失。

## 5. 架构设计

### 5.1 平台分发点（薄）

现有装配点（已确认，评审轮补全）：

- `src/app/main_orchestrator.py:77`：`window_factory = WindowRuntimeFactory(config)`
- `dev_server.py:3229`：`window_factory = WindowRuntimeFactory(backend.runtime.config)`
- `src/services/capture/capture_runtime_factory.py:26`：`system_proxy_factory: Callable = WindowsSystemProxy`（可注入；主流程走 in-process 控制路径 `create_in_process_control`）
- 任务层真实前台编排：`src/services/task/initial_content_storage_huey_service.py:944` `_run_foreground_capture_flow`（Windows 步骤序列硬编码，Linux 边界决定见 §5.3）
- `src/services/main_flow/home_scan_service.py:86` `HomeScanService.initialize`：找不到主页窗口时硬 raise——**G2 自动打开的挂接点**
- 旧路径（本期不适配，保持 Windows 行为）：`ArticleCaptureService`/`CaptureTaskManager`（`main_orchestrator.py` / `dev_server.py:463` 装配）；子进程捕获路径 `mitm_capture_process.run_mitm_capture_process`

修正（评审轮）：原文将 `mitm_capture_process.py:62` 的 `system_proxy_factory` 列为"现有注入点"有误导——该参数只在 `build_proxy_lifecycle` 签名上（默认 `WindowsSystemProxy`），`run_mitm_capture_process` 内部调用**未透传**，Linux 下会静默使用 Windows 代理控制器。决定（作者拍板）：**Linux 捕获只走 in-process 路径**；旧子进程捕获路径本期范围外，将来若要在 Linux 启用，必须先修补透传缺口。

设计：新增一个平台分发模块（如 `src/services/capture/platform_runtime.py`，命名可由实施者定），提供 `build_window_runtime_factory(config)` 与 `build_capture_runtime_factory(config)`：`sys.platform == "linux"` 时返回 Linux 工厂集合，否则返回现状 Windows 默认集合。`WindowRuntimeFactory`/`CaptureRuntimeFactory` 类本身不改（其构造参数已是注入式）。两处装配点改为调用分发模块。Windows 路径逐字节保持现状。

### 5.2 新模块清单（遵循现有扁平命名习惯：`uia_` 前缀 → `atspi_`/`x11_`/`linux_` 前缀）

窗口层 `src/modules/window/`（与 Windows UIA 模块平行，接口对齐现有被注入类）：

| 模块 | 对应 Windows 模块 | 职责 |
|---|---|---|
| `linux_home_window_finder.py` | `wechat_home_window_finder.py` | X11 找窗口（xwininfo/xprop 子进程）+ `_NET_WM_PID`→exe 匹配 WeChatAppEx + AT-SPI frame 匹配；导出 `find_wechat_home_window` 同签名函数与 `rect_to_tuple` 兼容物 |
| `atspi_article_card_reader.py` | `uia_article_card_reader.py` | AT-SPI 树读文章卡片（标题/阅读/点赞/坐标） |
| `atspi_article_clicker.py` | `article_clicker.py` | `do_action('press')` 点击卡片 |
| `atspi_home_scroller.py` | `wechat_home_scroller.py` | 主页滚动（手段待验证 V2；候选：Atspi scroll 组件 / xdotool 滚轮 / 键盘） |
| `atspi_home_reader.py` | `wechat_home_reader.py` | 主页结构读取 |
| `atspi_document_reader.py` | `wechat_document_reader.py` | document web 标题/内容读取（文章加载检测） |
| `atspi_browser_tabs.py` | `wechat_browser_tabs.py` | 标签页服务适配：标题变化检测、关标签（V7） |
| `atspi_window_test_reader.py` | `uia_window_test_reader.py` | 诊断快照读取 |
| `atspi_search_automator.py` | （无对应，G2 新能力） | 搜一搜页自动化：entry 输入账号名（Atspi text 接口，V1）→ 点"搜索" → 点账号结果按钮 |
| `linux_home_window_guard.py` | `home_window_activation.py`（WindowsHomeWindowGuard） | Linux 守卫：点击走 `do_action('press')`、无坐标前台依赖 → 默认 **no-op 实现**（消除"仅支持 Windows" raise，`home_scan_service._activate_home_window` 与 `main_orchestrator.restore_home_focus` 调用点不动）；AT-SPI 读/点是否要求窗口聚焦/可见待 V10，若需要则 `xdotool windowactivate`（XWayland 窗口一般可激活） |
| `home_article_cursor.py` 等游标/日期过滤 | 同名 | 先评估平台无关性：逻辑若纯（基于 reader 输出），直接复用；若含 UIA 调用，抽 Linux 版（评审确认 cursor 无 UIA 依赖、可直接复用；日期过滤依赖 V9 结论） |

系统层 `src/modules/system/`：

| 模块 | 职责 |
|---|---|
| `linux_system_proxy.py` | 实现 `proxy_lifecycle.py` 的 `SystemProxyController` 协议（`snapshot/current/enable/restore`），复用 `proxy_state.py` 的 `ProxySnapshot`；gsettings 子进程读写 `org.gnome.system.proxy`（mode/http/https/socks/ignore-hosts 全量快照恢复） |
| `linux_ca_store.py` | certutil 管理 `~/.pki/nssdb`：检查/创建库（`-N --empty`）、装/删 mitmproxy CA、信任属性；certutil 缺失时报错并给 `apt install libnss3-tools` 指引 |
| `linux_a11y_switch.py` | `screen-reader-enabled` 检查/置位；Orca 抑制尝试（V4）；无法抑制时输出用户告知文案 |

第三方依赖：PyGObject（gi + Atspi typelib）。安装方式由实施者定（pip + 系统 glib dev 包，或发行版 python3-gi），需在文档/自检中说明。X11/gsettings/certutil 一律子进程调用现有命令（xwininfo/xprop/xdotool/gsettings/certutil），不引入重量级 Python X11 库；缺命令时自检报错给安装指引。

### 5.3 Linux 单篇采集流程（对照 Windows 流程逐步映射）

Windows 现状：刷新卡片 → MITM 子进程 → READY → 点击 → 检测标题 → 关标签 → STOP_CAPTURE → RESULT → 解析保存。

Linux 设计：

1. **前置自检**：a11y 开关（关→置位+走 C1/V8 的重开处理）；CA 已装（`linux_ca_store` 检查，缺则装）；`startup_self_check_service` 的证书自检适配 Linux（Windows 逻辑见该文件，Linux 分支查 NSS 库）。
2. **定位公众号主页窗口**（`linux_home_window_finder`）；找不到 → 走 §5.4 自动打开通路，或（V3 不可行时）提示用户手动打开一次搜一搜/主页。
3. **读文章卡片列表**（`atspi_article_card_reader`）；滚动/回弹参数复用 `system.yaml` 现有 window 段。
4. **MITM 子进程 READY**：复用 `mitm_capture_process`/`ProxyLifecycle`，注入 `LinuxSystemProxy`；代理指向 127.0.0.1:18000。
5. **点击文章卡片**（`atspi_article_clicker`，press action）→ 同窗口新标签打开（C10）→ 轮询 `atspi_document_reader` 的 document 标题变化判定加载完成（对应 Windows"检测标题"步骤）。
6. **触发主文档捕获**：在该窗口 AT-SPI 树找"重新加载"按钮 → press → 等 MITM 捕获主文档。**matcher 无需改动**（评审轮修正）：现有 `_analyze_article_url` 已要求 `__biz|biz` + `mid/idx/sn` + 非空 `key`，spike 捕获的 reload URL 含 `key`（登录态前提，C12），Linux 直接复用；从 flow 提取 URL（全参数）+ HTML 响应体。
7. **关标签**（V7 手段）→ STOP_CAPTURE → RESULT。
8. **解析保存**：`article_parser`/`html_parse_save_service`/archive 层原样复用（HTML 与 Windows 捕获的同构）。
9. **兜底通路（G4）**：主文档捕获失败时，用捕获到的 URL 参数走重请求——`build_chrome_document_headers`（现有 `chrome_headers.py`，Chrome UA）+ 公开参数（去 key/sessionid 等会话参数），已验证 200（C7）。注意：现有 `article_html_requester` 回放的是捕获请求头（`build_wechat_document_headers`，MicroMessenger UA）——该路径 Windows 保持不动；Linux 兜底用 Chrome UA 变体（新函数或参数分支，实施者定）。

**步骤序列边界决定（作者拍板，评审轮）**：Linux 与 Windows 序列的差异 = 在"确认标签加载完成"与"关标签"之间插入"找重新加载按钮 → press → 等主文档到达"（Windows `capture_once` 现状是点完立即关标签，`close_as_capture_deadline: true`，system.yaml:72）。决定：该差异用**标签页服务适配器上的新协议钩子**封装——Linux tab 适配器的"关闭"实现内部先做 reload 触发 + 等主文档捕获（带超时），再关标签；任务层 `_run_foreground_capture_flow` 与 `SingleArticleCaptureService.capture_once` 保持共享、不复制。若实施中证明钩子无法表达该序列，退化为给该流程做 Linux 变体（仍在方案 A"编排层少量重复"的代价内，实施者决定并记录）。

### 5.4 自动打开指定公众号（G2，仅 Linux）

- **账号标识输入通道（用户拍板 2026-12-20）：任务表单输入**。任务创建界面加「公众号标识」输入框（接受微信号如 `lhktzb`，或公众号名）；一任务一账号（与现有任务模型一致），自动打开在主页扫描环节触发（挂接点 `HomeScanService.initialize`，见 §5.1）。配套范围：`MainFlowCommand`（main_flow_models.py:21）加字段 + `/api/task/start` payload + Vue 前端（vue-project/src/App.vue，构建产物进 src/webview/assets）。标识缺省时行为维持现状（用户先手动打开窗口，程序扫描当前账号）。
- **基线通路（spike 已验证组件）**：复用已打开的搜一搜窗口（X11 标题"微信"+ WeChatAppEx 匹配）→ AT-SPI：entry 输入账号名（V1 验证 text 插入）→ 点"搜索"按钮 → 点账号结果按钮 → 公众号主页窗口打开 → 进入 §5.3 步骤 3。
- **全自动缺口（C3）**：从微信主窗口发起搜一搜需要 Qt 层键盘模拟（xdotool/XTest 发快捷键，V3 验证）。可行 → 全程无人工；不可行 → 降级为**半自动**：首次需用户手动打开搜一搜页，之后程序可反复自动切换公众号（输入→搜索→点结果），主页/搜一搜窗口不主动关闭、跨任务复用。
- 无论 V3 结果如何，基线通路必须成立；V3 是增强项。产品提示文案按实际达成的自动化程度区分。

### 5.5 a11y 开关与 Orca（C1/C2）

- 开关是控件树物化硬前提：产品启动/任务开始时检查 `screen-reader-enabled`，为 false 时置 true 并记录"已代改系统无障碍开关"的告知。
- Orca 抑制候选（V4，实施者验证）：`systemctl --user mask/disable` Orca 相关单元；其他 gsettings/dbus 手段。均不可行 → 启动告知用户"屏幕阅读器将被激活"，由用户自行静音。
- 开关恢复策略：任务结束**不**自动关开关（用户可能连续跑多个任务；频繁翻开关会反复触发 C1 的"老进程不物化"问题）。文档中说明开关常驻的影响。

### 5.6 代理与 CA（C5/C6）

- `LinuxSystemProxy.enable("127.0.0.1:18000")`：快照原 mode/http/https/socks/ignore-hosts → 置 mode=manual、http/https 指向捕获端口。恢复走现有 `ProxyLifecycle` 快照机制（异常路径已覆盖）。gsettings 全局生效的副作用与 Windows 注册表系统代理同性质，捕获窗口短是可接受前提（与现状一致）。
- **快照保真（作者拍板，评审轮）**：现有 `ProxySnapshot` 仅 4 字段（enabled/server/bypass/auto_config_url）且是横切契约（跨进程序列化 to_dict/from_dict、用户可见消息、前端 proxyDisplay.ts）。gsettings 的保真需求（mode/http/https 分离、socks、ignore-hosts、PAC）无法无损塞进 4 字段——有损编码会在恢复时静默丢掉用户的 SOCKS/PAC 配置（正确性事故）。决定：Linux 快照用 **ProxySnapshot 的扩展形态**（子类或可选字段，实施者择形）携带 gsettings 全量原始状态；基类 4 字段保持 wire/展示兼容（`server` 可编码 `http=…;https=…` 供展示）；恢复只用原始保真字段；Linux 捕获只走 in-process 路径（快照对象驻内存、不经序列化），保真不受损；将来若 Linux 启用子进程路径，须同时处理快照序列化保真。`proxy_points_to` 的 Linux 语义：mode=manual 且 http/https 均指向捕获地址。
- CA：`linux_ca_store` 装 `.mitmproxy/mitmproxy-ca-cert.pem`（Linux 用 pem；`system.yaml` 的 `ca_cert_path` 配置项做平台化解析或新增 linux 字段，实施者定）；任务结束是否卸载 CA：**不卸载**（常驻无害、避免重复装删；卸载留作用户手动清理函数）。此决定写入实施文档。**CA 生效需重启微信（V6 直播实证，2026-12-20）**：CA 装入 NSS 后，已在运行的微信进程仍报 certificate unknown（TLS handshake failed），退出重开微信后信任才生效——安装/变更 CA 后的告知文案应包含"若微信已在运行，需重启微信后生效"。

### 5.7 自检/诊断 Linux 最小适配集（作者拍板，评审轮）

原则：不展开成诊断 UI 大改造；只适配"Linux 用户能跑任务、能看懂失败"的最小集：

- `CapturePreflightService`（preflight_service.py:49-51）：Linux 分支——CA 检查改 `.pem`/NSS 库存在性，Windows 专属项跳过或标注"仅 Windows"，不误报。
- CA 安装诊断端点（dev_server.py:3065,3127 现执行 Windows `certutil -user -addstore Root`）与 CA_INSTALL_GUIDE 文案：Linux 分支用 certutil NSS 命令与对应指引。
- 代理快照消息（dev_server.py:2120）与前端代理展示：适配 Linux 快照编码形态（与 §5.6 决定配套）。
- Playwright 自检动作文案（现为 PowerShell 命令）等纯文案项：改平台条件文案，不展开。
- 旧子进程捕获路径相关端点：保持 Windows 行为，Linux 下明确返回"本期不支持"而非误导输出。

## 6. 待验证项（实施前小 spike，全部列入计划）

- ~~V1~~ **已验证 ✅**（2026-12-20 直播验证）：Atspi text 接口路径**不可用**——搜一搜 entry `is_editable_text=False`，`insert_text`/`set_text_contents`/`delete_text` 调用返回成功但静默无效（UI 不变）。**实际有效路径是 xdotool 键盘合成（XTEST）**：① **获焦**——用 AT-SPI 实时 rect 坐标程序化点击 entry（`xdotool mousemove`+`click 1`）成功获得键盘焦点（`windowactivate` 单独不转移焦点到 entry；此前点击失败系窗口移动后坐标过期）；② `xdotool type` 中英文混合输入有效（实测「聚焦test」完整落入）；③ `xdotool key Return` 成功执行搜索。结论：Task 14 搜一搜 automator 走**坐标点击获焦 + xdotool type/Return** 路径；atspi_ops.py 现有 `insert-text` op 对搜一搜 entry 无效，Task 14 需替换为坐标点击+键盘合成。
- ~~V2~~ **已验证 ✅**（2026-12-20）：三手段实测——① Atspi `Component.scroll_to_point(Atspi.CoordType.WINDOW, x, y)`（注意参数序为 type 在前）返回 True 但视口零移动（截图前后全同），无效；② xdotool 滚轮（`click 5`，遮挡区与未遮挡条带共 38 次）零移动，无效（XWayland/WeChatAppEx 不接受合成滚轮事件）；③ **键盘 `Page_Down` 有效**：实测约 610px/步（≈一个视口），连按 5 步触底即触发懒加载（卡片 10→20）。结论：Task 9 scroller 以 Page_Down 循环为主手段，终止条件用"卡片计数不再增长"（懒加载停），像素换算仅作诊断参考；**发键事件需目标窗口持键盘焦点**（xdotool `windowactivate` 先行，见 V10）。End 键未单独确认（PageDown 循环已足够）。
- ~~V3~~ **已验证 ✅**（2026-12-20 直播验证）：向 Qt 主窗口（X11 键盘事件，`windowactivate` 先行）发 `xdotool key ctrl+f` **能唤起搜一搜**——① 搜一搜已开时置顶；② **搜一搜关闭时重新打开**（手动关闭→Ctrl+F→弹出确认）。结论：**G2 可全自动**（零人工）——Ctrl+F 唤起搜一搜 → 坐标点击 entry 获焦 → type 账号名 → Enter → 坐标点击账号结果（V1 链路全部验证），无需降级半自动。主窗口无 AT-SPI 树（C3），但 XTest 键盘事件对其同样有效。
- ~~V4~~ **已验证 ✅**（2026-12-20）：Orca 由 systemd **user** 单元 `orca.service` 拉起（父进程 `systemd --user`；GNOME A11ySettings 守护与 gsettings 开关联动）。`systemctl --user mask orca.service` + `stop` 后 Orca 退出，且**控件树仍完整物化**（重跑 V9 脚本节点数与日期命中完全一致）——Chromium a11y 由开关/AT-SPI 总线驱动，而非 Orca。实施：LinuxA11ySwitch 置位开关后可 mask/stop Orca（采集不受影响、不再朗读屏幕），还原用 unmask；C2 缓解手段成立，R3 兜底告知降级为可选。
- ~~V5~~ **已验证 ✅**：公开参数 + Chrome UA 重请求 → 200 完整 HTML。
- ~~V6~~ **已验证 ✅**（2026-12-20 直播验证，lhktzb 主页 + mitmproxy 18000 抓包对照时间线）：三条候选通路中**没有一条能让列表数据走 HTTP 抓包**——① xdotool 下拉拖拽模拟：窗口期内零网络请求，PC 版主页无下拉刷新机制，无效；② 滚动到底：只触发封面图懒加载（mmbiz.qpic.cn）与 jsmonitor 上报，**无任何列表数据分页 API**；③ 重开主页窗口：开启瞬间同样只有头像/字体/图片/监控请求。根因：**主页列表数据不走 HTTP(S) 代理**（Task 13 与本次抓包中 mp.weixin.qq.com 均只有 jsmonitor/geticon/静态资源，列表 API 缺席——微信列表数据走私有通道），"抓列表 API"路线不可达。可用的替代是**软刷新**：关闭旧主页窗口→经 G2 重开，微信会重新渲染最新列表（数据通道不可见但 UI 更新），可作"强制刷新"的可选增强。对 R6 的影响：两级策略（标题去重为主、逐篇点击取 (mid, idx) 兜底）维持不变，V6 不门控任何任务。**意外收获（C5 相关）**：mitmproxy CA 装入 NSS 后，**已在运行的微信进程仍报 certificate unknown**（TLS handshake failed），退出重开微信后 CA 信任才生效——LinuxCaStore 安装/变更 CA 后应提示"若微信已在运行，需重启微信生效"。
- ~~V7~~ **已验证 ✅**（2026-12-20）：标签条在**文章窗口标题栏区**：`page tab list` → 嵌套 panel 链 → `page tab`（tab 名 = 文章标题）；**close 按钮（`button name='关闭'`，actions=2，`do_action(0)`=press）仅存在于活动标签**——非活动标签在树中无 close 子节点，关非活动标签须先对其 `page tab` `do_action(0)` 激活；关闭后窗口回到剩余标签，主页窗口（并行 frame）不受影响。**C10 修正**：文章实际打开在**新的 WeChatAppEx 窗口**（独立 frame，自带标签条与"重新加载/后退/前进"按钮），而非"同窗口新标签页"；主页窗口与文章窗口是并列 frame。
- ~~V8~~ **已验证 ✅**（2026-12-20 直播验证）：**无需重启微信**。直播中微信进程在开关置位前已启动（老进程），但置位后：新开的搜一搜/主页窗口（WeChatAppEx 为每个新窗口派生**独立渲染进程**、新 pid）均**完整物化可读**（entry/搜索按钮/账号结果按钮/日期组卡片全可读）；老进程主窗口 frame（聊天列表）亦可读。C1 的"老进程不物化"对 G2/主页采集通路不构成障碍——这些通路操作的都是新开的 WeChatAppEx 窗口（新渲染进程，读到已置位的开关）。结论：产品置位开关后直接操作即可，**无需提示用户重启微信或手动重开窗口**。
- ~~V9~~ **已验证 ✅**（2026-12-20 直播验证，lhktzb「走进老河口统战」主页）：树中**有**日期组，结构为 `section`（日期组）→ `paragraph`（日期文本）+ `button`(文章卡片)。日期文本两种形态：7 天内显示 `星期X`、更早显示 `M月D日`——**均不带年份**，reader 需推断年份（跨年边界需处理）。卡片 button 的 name 为「标题 阅读 赞」拼接（数字间以 U+2006/U+2004/U+2005 特殊空格分隔），子节点为封面 `section` 与标题 `section`（含 ￼ 图片占位符）；**日期段落位于树深度 13–14**（遍历深度上限需 ≥14）。**无"余下 N 篇"入口**：Windows 的展开逻辑（home_scan_service.py:222-237）在 Linux 无对应物，加载更多靠滚动 + 懒加载（列表尾部有"正在加载..."文本）。头部字段同样可读：公众号名（`走进老河口统战` section）、功能介绍 paragraph、"11篇原创内容"、"全部/文章" page tab、"已关注/私信/搜索/更多操作/查看头像" button。结构样例（摘自 v9_dump.txt）：

  ```text
  [section] '￼￼' (784, 1483, 352, 249)           ← 日期组
    [paragraph] '12月12日' (784, 1483, 352, 33)   ← 日期文本（7 天内为 '星期五' 等星期形态）
      [static] '12月12日' (798, 1494, 48, 15)
    [button] '弦歌汇雅韵\xa0同心启新程——我市举办各界人士迎新春音乐会 阅读 246 赞 6' (784, 1515, 352, 217)  ← 文章卡片
      [section] '￼' (784, 1515, 352, 151)          ← 封面区
      [section] '弦歌汇雅韵\xa0同心启新程——我市举办各界人士迎新春音乐会￼' (784, 1665, 352, 67)  ← 标题区
  ```

  结论：日期过滤可行，Linux reader 按"日期组 → 卡片"结构对齐 Windows 设计（article_card_reader.py:102,215-231 语义可映射）；§10 的降级复选不再需要。
- ~~V10~~ **已验证 ✅**（2026-12-20）：主页窗口置后（`xdotool windowactivate` 切到微信主窗口）时，AT-SPI **读取**（paragraph/卡片计数、节点名、rect）与 **press**（对"展开"link `do_action(0)`，link 名 展开↔收起 翻转生效）与前台完全一致——**读取与点击不要求焦点/可见**，Task 7 guard 在 Linux 可 no-op；`xdotool windowactivate` 在 XWayland 下可靠（returncode 0 且 `_NET_ACTIVE_WINDOW` 随之切换）。但**发键事件（Page_Down 等）要求键盘焦点在目标窗口**（xdotool key 发给焦点窗口），scroller/键盘自动化须先 windowactivate。

## 7. 风险

- **R1 微信版本升级破坏 UI 结构**（按钮名、树形状、C4 注入行为）：匹配逻辑全部走防御式（名称模糊匹配+角色约束），失败时输出 AT-SPI 树诊断快照（复用 `window_diagnostic_trace_store`）。
- **R2 系统代理全局窗口期影响用户其他应用**：捕获窗口短 + 异常必恢复（ProxyLifecycle 现有机制）+ 文档告知。
- **R3 Orca 朗读干扰**：V4；兜底为显式告知。
- **R4 原生注入行为变化**（未来版本 reload 也不走代理）：G4 重请求兜底已验证（C7）。
- **R5 PyGObject/X11 工具链安装摩擦**：启动自检给明确缺项与安装命令。
- **R6 文章去重精度**：V6 未通时主页只能按标题识别文章（弱去重）；兜底为逐篇点击+reload 拿 `(mid, idx)` 精确去重（慢但可靠）。设计接受"标题去重为主、URL 去重按需"的两级策略。

## 8. 留给实施者（builder）的

- 具体文件命名与目录细节（遵循 §5.2 的前缀习惯，可微调）。
- PyGObject 安装与导入兜底（系统包 vs pip）。
- gsettings/xprop/certutil 子进程封装细节：超时、错误映射、缺命令自检文案。
- `home_article_cursor`/`article_date_filter` 等平台无关模块的复用 vs 抽离判断。
- `system.yaml` 配置扩展方式（linux 段 vs 现有字段平台化解析）。
- 诊断/日志接入方式（复用 window_diagnostic_trace_store 与现有 trace 回调）。
- §6 各 V 项的具体验证脚本与结论回填本档。

## 9. 作者拍板记录（2026-12-20 评审轮，供用户阅读时核对）

评审 subagent 提出 7 个问题；5 个由作者直接拍板（均已在对应章节标注），2 个已由用户拍板（§10）：

1. **步骤序列边界**（§5.1/§5.3）：reload 差异用标签适配器新协议钩子封装，任务层流程保持共享；钩子不可表达时退化为 Linux 变体。旧子进程捕获路径本期范围外；`mitm_capture_process` 透传缺口已在 §5.1 修正。
2. **快照保真**（§5.6）：ProxySnapshot 扩展形态携带 gsettings 全量保真，基类 4 字段保持 wire 兼容；Linux 只走 in-process 路径；`proxy_points_to` 语义已定义。
3. **窗口守卫**（§5.2）：Linux 守卫为 no-op 实现；聚焦依赖待 V10 验证。
4. **诊断最小集**（§5.7）：preflight 防误报、CA 端点 Linux 分支、代理消息适配；不展开诊断 UI 改造。
5. **matcher 不改 + 登录前提**（§5.3 步骤 6、C12）：现有 matcher 已覆盖 reload URL（key 在登录态下必带）；"微信客户端已登录"明示为流程前提。

## 10. 用户拍板（2026-12-20）

1. **G2 账号标识输入通道**：任务表单输入（详见 §5.4）——任务界面加「公众号标识」字段，一任务一账号；配套命令模型/API/Vue 前端范围。
2. **日期过滤降级策略**：**先验证再定**——V9 前置到实施计划最前；若主页树含日期，设计对齐 Windows、此题作废；若真无日期，届时把「先捕获后过滤」与「Linux 暂关日期过滤」两个选项带回用户选择（实施中不预先承诺降级方案）。

## 附录 A：spike 关键数据（2026-12-19/20）

- 环境：官方微信 4.1.1.4（/opt/wechat/wechat，Qt 主窗口无 AT-SPI）；WeChatAppEx（/opt/wechat/RadiumWMPF/runtime/WeChatAppEx，Chromium 内核）；GNOME Wayland 会话 + XWayland；mitmproxy 12.3.2（端口 18000）。
- AT-SPI：公众号主页 21 篇文章卡片完整可读（标题/阅读/点赞/坐标）；按钮 `get_n_actions()=2`、`do_action(0)`=press；搜一搜页 entry+搜索按钮+账号结果按钮齐全；文章在搜一搜窗口内以标签打开（document 标题变文章标题）。
- MITM：WeChatAppEx 遵守 gsettings 代理；NSS 装 CA 后零 TLS 错误；子资源与 XHR API（jsmonitor/audiolyrics/tts/geticon 等，含 uin/key/biz/mid/appmsgid）全捕获；文章主文档首次导航不走代理（C4）；按"重新加载"后捕获 `mp.weixin.qq.com/s?__biz=MzAxMzcxODAxMQ==&mid=2651115589&idx=1&sn=…&chksm=…&key=…` 全参数 URL + 895KB HTML（200）。
- 重请求：完整捕获 URL + 普通 Chrome UA → 200（3.97MB）；公开参数（去 key 等）+ Chrome UA → 200（3.96MB，`js_content`×21，`createTime=2026-12-17 19:35`）；MicroMessenger UA + 无会话 → 302 wappoc_appmsgcaptcha。
- 流量证据：`data/tmp/linux-spike/flows.jsonl`（186+ 条 reload 后记录）。
- 系统状态：spike 改动已全部恢复（代理→127.0.0.1:7897、测试 CA 已删、screen-reader-enabled=false、Orca 已退出、mitmdump 已停）。