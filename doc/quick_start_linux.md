# Linux 快速上手

本文面向在 Linux（GNOME Wayland + XWayland）上使用官方微信采集文章的用户。

Linux 支持是 Windows 主流程的**并行实现**：解析、归档、SQLite、API 层全部复用，窗口自动化换用 AT-SPI + X11（xdotool）通路，代理与 CA 走 gsettings + NSS 信任库。Windows 代码路径不受影响。

如需了解程序整体架构，请先阅读 [快速入手](./quick_start.md)。

## 1. 前置条件

- **官方微信 Linux 版 4.1.1.4+**（`/opt/wechat/wechat`）。全部结论基于该版本；按钮名、控件树结构随版本可能变化（见第 7 节）。
- **微信已登录**。整条流程以登录态为前提：文章主文档 URL 的 `key` 参数、公众号主页、文章列表全部依赖登录。程序不主动检测登录态，未登录时的失败请对照第 7 节。
- **GNOME 桌面 + XWayland**。窗口自动化依赖 AT-SPI 控件树与 X11 键盘/鼠标事件合成（xdotool）。
- **系统依赖**（缺失时启动自检会给出安装指引）：

```bash
sudo apt install python3-gi gir1.2-atspi-2.0 x11-utils xdotool libnss3-tools
```

| 依赖 | 用途 | 缺失影响 |
|------|------|----------|
| python3-gi / gir1.2-atspi-2.0 | 读取微信控件树（AT-SPI） | 致命：无法识别窗口与文章 |
| gsettings | 读写系统无障碍开关与系统代理 | 致命 |
| xdotool | 键盘/鼠标事件合成（搜一搜自动化、滚动） | 致命 |
| libnss3-tools（certutil） | 把 MITM CA 装入 NSS 信任库 | 警告：CA 需手动安装 |
| x11-utils（xwininfo） | 窗口→微信进程匹配诊断 | 警告：仅诊断能力下降 |

> 注意：项目 venv **不安装** PyGObject——AT-SPI 读取通过系统 `python3` 辅助子进程完成，所以上表依赖装在系统侧而非 venv。

## 2. 安装与启动

```bash
uv sync
```

首次使用 Playwright 离线缓存功能前，把 Chromium 安装到项目目录：

```bash
PLAYWRIGHT_BROWSERS_PATH="$PWD/.playwright-browsers" uv run playwright install chromium
```

启动桌面程序：

```bash
uv run python main.py
```

也可以浏览器访问本地网页端 `http://127.0.0.1:8766/`；开发调试后端可单独 `uv run python dev_server.py`（不开桌面窗口）。

## 3. 启动自检：无障碍开关与 Orca

程序启动自检会检查 Linux 依赖、MITM CA、Playwright Chromium，并处理**系统无障碍开关**（`org.gnome.desktop.a11y.applications screen-reader-enabled`）：

- AT-SPI 控件树物化的硬前提是该开关为 `true`。为 `false` 时程序会**代你置位**，并在日志中告知「已代改系统无障碍开关」。
- 置位后系统可能拉起屏幕阅读器 **Orca** 朗读屏幕。如受影响，可执行以下命令抑制（不影响采集，控件树仍完整物化）：

```bash
systemctl --user mask orca.service && systemctl --user stop orca.service
```

- 任务结束后**不会**自动关回开关（避免频繁翻动导致已开窗口控件树失效）。开关常驻的影响：系统级屏幕朗读能力保持开启状态。
- 开关置位后，**之前已打开**的微信窗口控件树不会物化；置位后**新开**的窗口（搜一搜、公众号主页等）正常。遇到「找不到窗口」时先重开目标窗口（见第 7 节）。
- CA 信任与 a11y 开关不同：**CA 安装/变更后，已在运行的微信需要重启才生效**（见第 5 节）。

## 4. 发起采集任务

### 通路 A：自动打开指定公众号（Linux / Windows）

任务表单里有「**公众号标识（选填）**」输入框：

1. 填入公众号的微信号（如 `lhktzb`）或公众号名；
2. 点击开始运行后，程序自动完成：唤起搜一搜（Ctrl+F）→ 输入账号标识 → 搜索 → 点击账号结果 → 打开公众号主页窗口 → 扫描文章卡片 → 逐篇采集。

全程无需手动操作微信。一个任务对应一个账号；标识缺省时行为与原来一致（见通路 B）。

支持**一次填多个公众号**：用逗号、顿号、分号或换行分隔（如 `lhktzb、hhhttzb`），任务按顺序逐个自动打开采集；单个公众号失败不会中断其余账号，结束后日志与状态栏会汇报成功/失败清单。文章数量上限（记录数量）跨公众号累计。批量模式下程序跳过"查找已打开主页窗口"步骤、对每个账号都走搜一搜自动打开（避免误用上一个账号遗留的主页窗口）。

Windows 同样支持该输入框（2026-12-20 起）：程序通过 Win32 枚举定位微信主窗口，PostMessage 模拟点击搜索框 → WM_CHAR 输入标识 → 点击搜索建议行 → 在搜一搜结果页点击账号名称原页内打开主页。全程不使用物理鼠标（远程桌面 mstsc 下点击不会被输入捕获窗口截获）；文章采集完成后也靠点击公众号名称原页内返回主页，而非 Ctrl+W。

自动打开失败时（如微信未登录、搜一搜未唤起），日志会给出指引：确认微信已登录，或手动打开搜一搜后重试，也可以直接手动打开公众号主页窗口。

### 通路 B：手动打开主页窗口（与 Windows 习惯一致）

「公众号标识」留空。先手动打开公众号主页窗口（微信内搜到账号并点开主页），再启动任务，程序扫描当前已打开的主页窗口。

### 采集过程中会发生什么

- 程序把**系统代理**临时指向本地 MITM（`127.0.0.1:18000`），捕获文章请求；任务结束（含异常）按快照恢复原代理。gsettings 代理是全局的：捕获窗口期内你的浏览器等 GNOME 应用流量也会经过 MITM，属正常现象。
- 点击文章卡片后，程序对文章窗口执行「重新加载」强制主文档走真实网络（微信原生注入的首次导航捕获不到），再解析归档。
- 产物与 Windows 相同：`storages/` 归档目录 + SQLite 索引。

## 5. MITM CA 证书（NSS 信任库）

微信内置浏览器（Chromium 系）读系统 NSS 证书库 `~/.pki/nssdb`。程序通过 `certutil`（libnss3-tools）把 `.mitmproxy/mitmproxy-ca-cert.pem` 装入信任库：

- 安装入口：系统配置 → 诊断工具 → MITM 管理 → CA 证书安装；启动预检也会自动安装。
- Linux 用 **`.pem`** 文件（Windows 的 `system.yaml ca_cert_path` 指向 `.cer`，Linux 侧按同目录 `.pem` 解析）。
- 程序**不会**在任务结束后卸载 CA（常驻无害）；如需清理，手动执行：

```bash
certutil -d sql:$HOME/.pki/nssdb -D -n <CA昵称>
```

- **重要（实测）**：CA 装入后，**已在运行的微信进程不会立刻信任**（表现为网页内容打不开、TLS 握手失败）。若装 CA 时微信已在运行，请**退出微信重新打开登录**后再试。

## 6. 运行方式速查

```bash
uv run python main.py          # 桌面程序（推荐）
uv run python dev_server.py    # 仅后端 API（调试用）
uv run pytest tests/ -q        # 测试（含 Linux 模块单元测试）
```

测试结束后确认：`127.0.0.1:8766` / `18000` 无遗留服务，系统代理已恢复，无遗留 mitmdump/xdotool 进程。

## 7. 常见失败对照

| 现象 | 原因与处理 |
|------|------------|
| 自动打开公众号失败，提示确认登录 | 微信未登录，或搜一搜未唤起。登录微信；或手动 Ctrl+F 打开搜一搜后重试 |
| 找不到公众号主页窗口 | ① 窗口是在无障碍开关置位**前**打开的老窗口（控件树未物化）——关掉重开；② 窗口标题/结构随微信版本变化——见下条 |
| 按钮/控件识别失败（按钮漂移） | 全部结论基于微信 4.1.1.4；升级微信后按钮名、树结构可能变化。用自检/诊断日志核对控件树，必要时回退微信版本 |
| 网页内容打不开、文章捕获不到（TLS 失败） | CA 未信任：装 CA 时微信已在运行 → 重启微信；或 certutil/libnss3-tools 缺失 → CA 未装入 |
| 系统代理没有恢复 | 任务异常终止极少数情况可能遗留。手动检查：设置 → 网络 → 代理，或 `gsettings get org.gnome.system.proxy mode` 应为原状态 |
| Orca 一直朗读屏幕 | 执行第 3 节的 `systemctl --user mask orca.service` 抑制命令 |
| 自检报缺 gi/Atspi | 系统 python3 缺 PyGObject：`sudo apt install python3-gi gir1.2-atspi-2.0`（注意不是 venv 里装） |

## 8. 开发定位建议（Linux 侧）

- 窗口识别/控件树读取：`src/modules/window/atspi_*`、`src/services/capture/platform_runtime.py`
- 搜一搜自动打开：`src/modules/window/atspi_search_automator.py`
- 主页扫描 Linux 挂接：`src/services/main_flow/home_scan_service.py`（`target_account` 非空且 Linux 时自动打开）
- 代理/CA/开关：`src/services/capture/linux_system_proxy.py`、`src/modules/system/linux_ca_store.py`、`src/modules/system/linux_a11y_switch.py`
- 预检与自检 Linux 分支：`src/services/runtime/preflight_service.py`、`src/services/runtime/startup_self_check_service.py`