# Linux 微信支持实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 Access WeChat Article 在 Linux（GNOME/Wayland+XWayland + 官方微信 4.1.1.4）上跑通完整采集主流程，并支持经任务表单指定公众号自动打开（搜一搜自动化），Windows 行为零变化。

**Architecture:** 方案 A「Linux 并行实现 + 薄分发」：不动 Windows 代码路径，在现有工厂注入点（`WindowRuntimeFactory`/`CaptureRuntimeFactory` 的 `*_factory` 参数）按平台选 Linux 实现集合；解析/归档/SQLite/Huey/FastAPI 层全复用。AT-SPI 操作经系统 python3 辅助脚本子进程完成（项目 venv 不导入 gi），X11/gsettings/certutil 一律子进程调用。

**Tech Stack:** Python 3（uv 管理）、pytest（本计划新建）、PyGObject/Atspi（仅系统 python3 辅助脚本内）、xwininfo/xprop/xdotool、gsettings、certutil（libnss3-tools）、mitmproxy 12.3.2（现有）、pywebview[qt]（现有 Linux 铺垫）、Vue 3 前端（vue-project）。

**Spec:** `docs/superpowers/specs/2026-12-20-linux-wechat-support-design.md`（已批准；约束编号 C1–C12、待验证项 V1–V10、拍板记录 §9/§10 均以该文档为准，实施时两份文档对照读）

## Global Constraints

- 验证环境：官方微信 Linux 4.1.1.4（/opt/wechat/wechat）+ GNOME/Wayland + XWayland；其他微信构建、非 GNOME 桌面、纯 Wayland 不在范围（spec §2）。
- G3 Windows 零变化：平台分发默认走现状 Windows 代码；共享文件（`proxy_state.py`、`home_scan_service.py`、`main_orchestrator.py`、`dev_server.py`、`article_html_requester.py`）只做向后兼容的增量修改。
- G2（自动打开公众号）仅 Linux；`target_account` 在 Windows 下被忽略，不报错。
- Linux 捕获只走 in-process 路径（`create_in_process_control`）；旧子进程捕获路径本期范围外，相关端点在 Linux 下返回"本期不支持"（spec §5.1/§5.7）。
- 重请求兜底只用 Chrome UA（`build_chrome_document_headers`）+ 公开参数（`__biz/mid/idx/sn/chksm`）；禁用 MicroMessenger UA（spec C7：微信 UA 无会话 → 302 验证码）。
- CA 常驻不卸载；a11y 开关任务结束不自动恢复（spec §5.5/§5.6 拍板）。
- 系统代理仅捕获窗口期指向 `127.0.0.1:18000`，结束必须无损恢复用户原值（含 socks/PAC/ignore-hosts；本机用户原值 127.0.0.1:7897 manual）（spec §5.6）。
- 流程前提是微信客户端已登录（spec C12）；所有"找不到窗口/捕获失败"类提示文案必须包含登录或重开窗口的指引。
- 项目 venv 永不导入 gi/PyGObject（镜像源无 wheel，仓库 pyproject 注释已记录）；AT-SPI 一律经 `/usr/bin/python3` 子进程。
- 所有 Linux 窗口/系统模块的构造函数必须零参可构造（factory 以 `reader_factory()`、`guard_factory(activation_wait_seconds=...)` 等方式调用），可测性靠关键字可选注入（`bridge=`/`runner=`，默认真实实现）。
- spike 脚本放 `data/tmp/linux-spike/`（已 gitignore，一次性产物）；结论回填设计文档 §6 并提交。
- 测试：pytest（Task 1 新建基建）；单测命令 `uv run pytest tests/ -v`。
- 提交信息风格：仓库现状为简短英文祈使句（如 "add main page more cards"），不用 conventional-commit 前缀。
- 直播环境类任务（Task 2/3/13/18/19）需要用户在场配合开关窗口；开启 screen-reader-enabled 会让 Orca 朗读屏幕，执行前必须提醒用户。

## Review Focus

spec  implied 但单靠模块测试盖不住、最可能咬到用户的五类输入/失效，及各自的锚定测试：

1. **微信未启动/未登录/主页未打开** → 用户应看到明确中文指引，而不是裸超时或"未知错误"（锚定：Task 7 finder 超时行为测试、Task 16 钩子指引测试）。
2. **a11y 开关刚置位、窗口是老渲染进程** → 控件树不物化（spec C1）→ 应提示"关闭并重新打开窗口"，而不是无限轮询到超时（锚定：Task 8 空树指引测试）。
3. **关标签过早取消在途主文档请求** → reload 触发的主文档还没到达就关标签 → 捕获为空 → 必须落到 G4 重请求兜底而不是丢文章（锚定：Task 10 关闭时序测试、Task 11 兜底单测、Task 19 E2E 通路 C）。
4. **用户代理配置含 SOCKS/PAC/ignore-hosts** → 捕获结束恢复后必须原样无损（锚定：Task 4 往返保真测试）。
5. **微信版本升级按钮改名**（"重新加载"/"搜索"等，spec R1/C8）→ 匹配失败时输出 AT-SPI 树诊断快照（复用 `window_diagnostic_trace_store`），而不是裸异常（锚定：Task 8/10 失败路径测试、Task 17 诊断分支）。

---

### Task 1: 测试基建与 Linux GUI 铺垫提交

**Files:**
- Modify: `pyproject.toml`（dev 依赖 pytest；已含未提交的 `pywebview[qt]` Linux 铺垫）
- Modify: `main.py`（已含未提交的 Linux `gui='qt'` 条件改动）
- Create: `tests/conftest.py`、`tests/test_smoke.py`
- Modify: `pyproject.toml` 追加 `[tool.pytest.ini_options]`

**Interfaces:**
- Consumes: 无（首个任务）
- Produces: `uv run pytest tests/ -v` 可用；后续所有任务的测试命令基于此

- [ ] **Step 1: 提交既有 Linux GUI 铺垫**

`pyproject.toml`（pywebview[qt] marker）与 `main.py`（Linux gui 条件）的未提交改动是本项目 Linux 化的既有铺垫，先独立提交：

```bash
git add pyproject.toml main.py
git commit -m "add pywebview qt backend for linux"
```

- [ ] **Step 2: 加 pytest dev 依赖与 ini 配置**

Run: `uv add --dev pytest`
在 `pyproject.toml` 追加：

```toml
[tool.pytest.ini_options]
pythonpath = ["."]
testpaths = ["tests"]
```

- [ ] **Step 3: 写冒烟测试（对现有纯函数的 sanity）**

`tests/test_smoke.py`：

```python
from src.modules.request.chrome_headers import build_chrome_document_headers

def test_chrome_headers_ua():
    headers = build_chrome_document_headers()
    assert "MicroMessenger" not in headers["User-Agent"]
```

- [ ] **Step 4: 运行验证**

Run: `uv run pytest tests/ -v`
Expected: 1 passed。若后续想给 `rect_to_tuple` 加冒烟：`wechat_home_window_finder` 模块级导入 `uiautomation` 若在 Linux 失败，则该测试跳过（Linux 模块一律不导入 Windows 窗口模块，见决策记录 #4）。

- [ ] **Step 5: 提交**

```bash
git add pyproject.toml uv.lock tests/
git commit -m "add pytest test infrastructure"
```

---

### Task 2: V9+V4 直播验证（主页日期结构 + Orca 抑制）【需用户在场】

**Files:**
- Create: `data/tmp/linux-spike/v9_home_dates.py`、`data/tmp/linux-spike/v4_orca.sh`（spike 产物，gitignored）
- Modify: `docs/superpowers/specs/2026-12-20-linux-wechat-support-design.md`（§6 回填 V9/V4 结论）

**Interfaces:**
- Consumes: 无代码依赖
- Produces: V9 结论（树中有无日期组/日期文本/"余下 N 篇"）→ Task 8 reader 的日期处理分支；V4 结论（Orca 可否抑制）→ Task 17 的告知文案

- [ ] **Step 1: 环境准备（提醒用户：Orca 将朗读屏幕）**

```bash
gsettings set org.gnome.desktop.a11y.applications screen-reader-enabled true
```

请用户关闭并重新打开公众号主页窗口（新渲染进程才会物化控件树，spec C1）。

- [ ] **Step 2: 写并运行 V9 脚本**

`v9_home_dates.py`：经 gi Atspi 枚举 WeChatAppEx app → 找 frame「公众号」→ 全量遍历（role/name/text/rect，深度 ≤12）→ 输出：① 全部文本节点清单；② 日期模式命中（`\d+月\d+日`、`20\d{2}年`、`星期`、`余下\s*\d+\s*篇`）；③ 文章卡片节点除标题/阅读/点赞外还可读什么字段。运行：`timeout 120 python3 data/tmp/linux-spike/v9_home_dates.py`。**把 dump 出的卡片节点结构样例粘贴进 spec §6 V9 结论**（Task 8 的夹具与定位常量依赖它）。

- [ ] **Step 3: 写并运行 V4 脚本（Orca 抑制调查）**

`v4_orca.sh`：`systemctl --user list-units | grep -i orca`、`ps -o ppid= -p $(pgrep -x orca)` 查明拉起方式；若是 user 单元，尝试 `systemctl --user mask <unit>` 后确认 Orca 退出、且**控件树仍物化**（重跑 Step 2 脚本验证树还在——Chromium a11y 由开关驱动而非 Orca 驱动，此为待验证假设）；测完 `systemctl --user unmask <unit>` 还原。

- [ ] **Step 4: 环境还原**

```bash
gsettings set org.gnome.desktop.a11y.applications screen-reader-enabled false
```

确认 Orca 退出。

- [ ] **Step 5: 结论回填设计文档并提交**

在 spec §6 V9/V4 条目下回填结论。若 V9 结论是"树中无日期"：按 spec §10 用户拍板「先验证再定」，**停下来把降级选项（先捕获后过滤 / Linux 暂关日期过滤）带回用户选择**，得到答案前不得开工 Task 8 的日期分支。

```bash
git add docs/superpowers/specs/
git commit -m "record V9 and V4 spike conclusions"
```

---

### Task 3: V2/V7/V10 直播验证（滚动 + 关标签 + 焦点依赖）【需用户在场】

**Files:**
- Create: `data/tmp/linux-spike/v2_scroll.py`、`v7_tab_close.py`、`v10_focus.py`
- Modify: `docs/superpowers/specs/2026-12-20-linux-wechat-support-design.md`（§6 回填）

**Interfaces:**
- Consumes: 无代码依赖
- Produces: V2 结论（滚动手段与 `wheel_steps` 换算）→ Task 9 scroller；V7 结论（标签条 close 按钮定位与 press 时序）→ Task 10 tab adapter；V10 结论（读/点是否要求焦点，`xdotool windowactivate` 可行性）→ Task 7 guard 是否 no-op、Task 9 scroller 是否需激活

- [ ] **Step 1: 环境准备**

开关置 true（提醒用户 Orca 朗读）；请用户打开搜一搜页与公众号主页；在主页点一篇文章形成标签页。

- [ ] **Step 2: V2 滚动验证**

依次尝试：① Atspi 滚动组件（检查节点的 scroll 接口）；② `xdotool` 滚轮（先 `windowactivate` 再 `click 4/5`，或 `mousemove`+click）；③ 键盘（PageDown/End，需焦点）。记录：哪种生效、每次"一步"对应的操作量、与 Windows `scroll_wheel_steps` 的换算。

- [ ] **Step 3: V7 关标签验证**

在文章标签页上：AT-SPI 树定位标签条 close 按钮（role/name 模式记录）→ `do_action(0)` → 确认标签关闭、回到原页面。记录定位模式与是否需要先切到该标签。

- [ ] **Step 4: V10 焦点验证**

把搜一搜/主页窗口置后（覆盖或不聚焦），经 AT-SPI 读树（document-title、卡片计数）并试一次 press；再试 `xdotool windowactivate <xid>` 后重测。记录：读取/点击是否要求焦点或可见；windowactivate 在 XWayland 下是否可靠。

- [ ] **Step 5: 环境还原 + 结论回填提交**

```bash
gsettings set org.gnome.desktop.a11y.applications screen-reader-enabled false
```

结论回填 spec §6，提交：`git commit -m "record V2 V7 V10 spike conclusions"`。

---

### Task 4: ProxySnapshot raw 字段 + LinuxSystemProxy

**Files:**
- Modify: `src/modules/proxy/proxy_state.py:8-32`（`ProxySnapshot` 加字段）
- Create: `src/modules/system/linux_system_proxy.py`
- Test: `tests/modules/proxy/test_proxy_snapshot_raw.py`、`tests/modules/system/test_linux_system_proxy.py`

**Interfaces:**
- Consumes: `SystemProxyController` 协议（`src/modules/proxy/proxy_lifecycle.py:15`，方法 `snapshot/current/enable/restore`）；`ProxyLifecycle` 调用方式 `snapshot()` → `enable(server)` → `restore(snapshot)`，server 形如 `"127.0.0.1:18000"`
- Produces: `LinuxSystemProxy(runner=None)`（零参可构造，Task 12 分发装配用）；`ProxySnapshot.raw: Mapping[str, Any] | None`

- [ ] **Step 1: 写失败测试——快照往返保真（Review Focus #4）**

`tests/modules/system/test_linux_system_proxy.py` 用假 runner（记录全部 gsettings 调用、按 key 返回预置值）：

```python
def test_restore_preserves_socks_and_pac():
    runner = FakeRunner(initial={"mode": "auto", "pac_url": "http://example/proxy.pac",
                                 "socks_host": "127.0.0.1", "socks_port": 1080,
                                 "ignore_hosts": "localhost;127.0.0.0/8"})
    proxy = LinuxSystemProxy(runner=runner)
    snap = proxy.snapshot()
    proxy.enable("127.0.0.1:18000")
    proxy.restore(snap)
    writes = runner.writes_after_restore()
    assert writes["mode"] == "auto"
    assert writes["autohost_url"] == "http://example/proxy.pac"
    assert writes["socks_port"] == 1080
```

`tests/modules/proxy/test_proxy_snapshot_raw.py`：不带 raw 的 `ProxySnapshot.to_dict()` 与现状逐字段一致（Windows wire 兼容）；带 raw 时 `to_dict/from_dict` 往返相等。

- [ ] **Step 2: 运行验证失败**

Run: `uv run pytest tests/modules/ -v`
Expected: FAIL（`LinuxSystemProxy` 不存在、`raw` 字段不存在）

- [ ] **Step 3: 实现 `ProxySnapshot.raw` 字段**

`src/modules/proxy/proxy_state.py`：frozen slots dataclass 末尾追加 `raw: Mapping[str, Any] | None = None`；`to_dict` 仅在 raw 非 None 时附加 `"raw": dict(raw)`；`from_dict` 读 `data.get("raw")`。Windows 路径不受影响（默认 None）。

- [ ] **Step 4: 实现 `LinuxSystemProxy`**

```python
CommandRunner = Callable[[Sequence[str]], str]  # 子进程执行 gsettings 并返回 stdout 字符串

class LinuxSystemProxy:
    SCHEMA = "org.gnome.system.proxy"
    def __init__(self, runner: CommandRunner | None = None) -> None: ...
    def snapshot(self) -> ProxySnapshot: ...
    def current(self) -> ProxySnapshot: ...
    def enable(self, server: str) -> None: ...   # "host:port" → mode=manual + http/https host/port
    def restore(self, snapshot: ProxySnapshot) -> None: ...  # 只认 snapshot.raw
```

raw 形状（钉死）：`{"mode": str, "pac_url": str, "http": {"host": str, "port": int}, "https": {...}, "socks": {...}, "ignore_hosts": list[str]}`。gsettings key：`mode`、`http host`、`http port`、`https host`、`https port`、`socks host`、`socks port`、`ignore-hosts`、`autohost url`（PAC）。基类字段映射：`enabled = (mode == "manual")`；`server = f"http={http_host}:{http_port};https={https_host}:{https_port}"`；`bypass = ";".join(ignore_hosts)`；`auto_config_url = pac_url if mode == "auto" else ""`。`restore` 时 raw 缺失则 raise `ValueError`（防御）。

- [ ] **Step 5: 运行验证通过**

Run: `uv run pytest tests/ -v`
Expected: PASS

- [ ] **Step 6: 提交**

```bash
git add src/modules/proxy/proxy_state.py src/modules/system/linux_system_proxy.py tests/
git commit -m "add linux gsettings system proxy controller"
```

---

### Task 5: LinuxCaStore + LinuxA11ySwitch

**Files:**
- Create: `src/modules/system/linux_ca_store.py`、`src/modules/system/linux_a11y_switch.py`
- Test: `tests/modules/system/test_linux_ca_store.py`、`tests/modules/system/test_linux_a11y_switch.py`

**Interfaces:**
- Consumes: `CommandRunner` 同型别名（Task 4）；V4 结论（Task 2，决定告知文案是否含"Orca 可抑制"）
- Produces: `LinuxCaStore(runner=None, nss_dir=None)`、`LinuxA11ySwitch(runner=None)`（Task 17 自检装配用）

- [ ] **Step 1: 写失败测试**

`test_linux_ca_store.py`（假 runner 记录 certutil 参数）——核心断言：缺库先 `-N --empty`；安装参数含 `-A -t C,, -n awa-mitmproxy-ca -i <pem>`；`-L` 输出含昵称即 `is_installed() is True`；certutil 缺失（FileNotFoundError）→ raise 带 `apt install libnss3-tools` 指引。

`test_linux_a11y_switch.py`：

```python
def test_ensure_enabled_flips_and_reports():
    runner = FakeRunner(current="false")
    switch = LinuxA11ySwitch(runner=runner)
    assert switch.ensure_enabled() is True
    assert runner.last_set == ("org.gnome.desktop.a11y.applications", "screen-reader-enabled", "true")

def test_ensure_enabled_noop_when_already_on():
    assert LinuxA11ySwitch(runner=FakeRunner(current="true")).ensure_enabled() is False
```

- [ ] **Step 2: 运行验证失败**

Run: `uv run pytest tests/modules/system/ -v`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现两个模块**

```python
CA_NICKNAME = "awa-mitmproxy-ca"

class LinuxCaStore:
    def __init__(self, runner: CommandRunner | None = None, nss_dir: Path | None = None) -> None: ...
        # nss_dir 默认 Path.home() / ".pki/nssdb"
    def is_installed(self) -> bool: ...      # certutil -d sql:<dir> -L 输出含 CA_NICKNAME
    def install(self, ca_cert_path: Path) -> None: ...
        # cert9.db 缺失 → 先 ["certutil","-d",f"sql:{dir}","-N","--empty"]
        # 再 ["certutil","-d",f"sql:{dir}","-A","-t","C,,","-n",CA_NICKNAME,"-i",str(ca_cert_path)]
    def uninstall(self) -> None: ...          # ["certutil","-d",f"sql:{dir}","-D","-n",CA_NICKNAME]

class LinuxA11ySwitch:
    def __init__(self, runner: CommandRunner | None = None) -> None: ...
    def is_screen_reader_enabled(self) -> bool: ...
    def set_screen_reader_enabled(self, enabled: bool) -> None: ...
    def ensure_enabled(self) -> bool: ...     # True = 本次由 false 置为 true（调用方据此告知用户，spec §5.5）
```

- [ ] **Step 4: 运行验证通过 + 提交**

Run: `uv run pytest tests/ -v` → PASS

```bash
git add src/modules/system/linux_ca_store.py src/modules/system/linux_a11y_switch.py tests/
git commit -m "add linux ca store and a11y switch helpers"
```

---

### Task 6: AT-SPI 桥接基座（atspi_ops 辅助脚本 + X11 查询 + 子进程桥）

**Files:**
- Create: `src/modules/window/atspi_ops.py`（**独立脚本**：仅 stdlib + gi，gi 延迟导入，禁止导入项目模块；用 `/usr/bin/python3` 运行）
- Create: `src/modules/window/linux_atspi_bridge.py`（项目侧子进程封装）
- Create: `src/modules/window/linux_x11.py`（xwininfo/xprop 封装）
- Test: `tests/modules/window/test_atspi_ops_pure.py`、`tests/modules/window/test_linux_atspi_bridge.py`、`tests/modules/window/test_linux_x11.py`

**Interfaces:**
- Consumes: 无（基座）；ops 的 scroll/insert-text 能力对接 Task 3 的 V2 结论与 Task 13 的 V1 结论
- Produces: `atspi_call(op, args=None, timeout=15.0) -> Any`、`AtspiBridgeError`、`resolve_system_python() -> str`；`X11Window(xid,title,pid,width,height)`、`list_windows() -> list[X11Window]`、`window_process_exe(pid) -> str`（Task 7–10、14 全部依赖）

- [ ] **Step 1: 写失败测试（纯逻辑部分）**

`test_atspi_ops_pure.py`：`atspi_ops` 的树遍历/序列化函数接受 duck-typed 节点（role/name/text/rect/actions/children），venv 内无 gi 也能导入（gi 只在 live 适配函数内延迟导入）：

```python
def test_serialize_node_with_fake():
    node = FakeNode(role="push button", name="重新加载", rect=(1,2,3,4), actions=["press"])
    assert serialize_node(node) == {"role": "push button", "name": "重新加载",
        "rect": [1,2,3,4], "actions": ["press"], "text": "", "children": []}

def test_find_first_matches_role_and_name():
    tree = FakeTree([...])  # 含 "搜索"、"重新加载" 按钮
    assert find_first(tree, role="push button", name_contains="重新加载").name == "重新加载"
```

`test_linux_x11.py`：用录制的 xwininfo `-root -tree` 样本文本（含 `724x662+724+180` 几何行）断言解析出 xid/title/geometry。`test_linux_atspi_bridge.py`：假 runner 断言 `atspi_call("press", {...})` 组装命令为 `[system_python, <atspi_ops.py 路径>, "press", "<json>"]` 且解析 stdout JSON；`resolve_system_python` 在 `/usr/bin/python3 -c "import gi"` 失败时回退 `sys.executable`，仍失败 raise 带 `apt install python3-gi gir1.2-atspi-2.0` 指引的 `AtspiBridgeError`。

- [ ] **Step 2: 运行验证失败**

Run: `uv run pytest tests/modules/window/ -v`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现 `atspi_ops.py`（独立脚本）**

CLI 契约（钉死）：`python3 atspi_ops.py <op> '<json-args>'` → stdout 单行 JSON；错误 → stderr + 退出码非 0。op 清单：

| op | args | 返回 |
|---|---|---|
| `app-list` | — | `[{"name": str, "frames": [{"name": str, "document_title": str}]}]` |
| `dump-tree` | `{"frame": str, "max_depth": int=12}` | 嵌套节点 `{"role","name","text","rect":[x,y,w,h],"actions":[str],"children":[...]}` |
| `exists` | `{"frame","role","name_contains"}` | `{"found": bool}` |
| `press` | `{"frame","role","name_contains"}` | `{"pressed": bool, "matched": str\|null}` |
| `insert-text` | `{"frame","role","name_contains","text"}` | `{"ok": bool}`（Atspi Text 接口，V1 结论微调） |
| `document-title` | `{"frame"}` | `{"title": str}` |
| `scroll` | `{"frame","direction":"up"\|"down","steps": int}` | `{"ok": bool, "method": str}`（实现按 V2 结论） |

frame 定位：遍历 WeChatAppEx app（exe 路径含 `RadiumWMPF`）的 child，`get_name()` 匹配。遍历纯函数（`serialize_node/find_first` 等）与 gi live 调用分层，纯函数可被 venv pytest 导入测试。

- [ ] **Step 4: 实现 `linux_atspi_bridge.py` 与 `linux_x11.py`**

```python
# linux_atspi_bridge.py
class AtspiBridgeError(RuntimeError): ...
def resolve_system_python() -> str: ...   # /usr/bin/python3 且 `import gi` 通过；否则 sys.executable；都失败 raise 带 apt 指引
def atspi_call(op: str, args: Mapping[str, Any] | None = None, timeout: float = 15.0) -> Any: ...
    # subprocess.run([python, <atspi_ops.py 路径>, op, json.dumps(args or {})], capture_output=True, text=True, timeout=timeout)
    # 退出码非 0 → AtspiBridgeError(stderr 摘要)；超时 → AtspiBridgeError

# linux_x11.py
@dataclass(frozen=True)
class X11Window: xid: str; title: str; pid: int | None; width: int; height: int
def list_windows() -> list[X11Window]: ...   # xwininfo -root -tree 解析 + xprop -id <xid> _NET_WM_PID
def window_process_exe(pid: int) -> str: ...  # os.readlink(f"/proc/{pid}/exe")，失败返回 ""
```

- [ ] **Step 5: 运行验证通过 + 提交**

Run: `uv run pytest tests/ -v` → PASS

```bash
git add src/modules/window/atspi_ops.py src/modules/window/linux_atspi_bridge.py src/modules/window/linux_x11.py tests/
git commit -m "add atspi bridge and x11 window helpers"
```

---

### Task 7: linux_home_window_finder + linux_home_window_guard

**Files:**
- Create: `src/modules/window/linux_home_window_finder.py`、`src/modules/window/linux_home_window_guard.py`
- Test: `tests/modules/window/test_linux_home_window_finder.py`

**Interfaces:**
- Consumes: `list_windows/window_process_exe/atspi_call`（Task 6）；V10 结论（Task 3，guard 是否 no-op）
- Produces: `find_wechat_home_window(*, timeout_seconds=None) -> LinuxHomeWindow | None`（签名对齐 Windows 版：factory 只传 `timeout_seconds`，见 `window_runtime_factory.py:64-66`）；`rect_to_tuple`；`LinuxHomeWindow(xid,title,pid,rect,frame_name)`；`LinuxHomeWindowGuard(activation_wait_seconds=...)`（Task 12 装配）

- [ ] **Step 1: 写失败测试**

```python
def test_finder_matches_home_title_and_wechat_process(monkeypatch):
    monkeypatch.setattr(finder_mod, "list_windows", lambda: [
        X11Window("0x1", "微信", 111, 984, 650),
        X11Window("0x2", "公众号", 222, 600, 800),
    ])
    monkeypatch.setattr(finder_mod, "window_process_exe",
        lambda pid: "/opt/wechat/RadiumWMPF/runtime/WeChatAppEx" if pid == 222 else "/opt/wechat/wechat")
    monkeypatch.setattr(finder_mod, "atspi_call", lambda op, args=None, timeout=15.0: {"found": True})
    window = find_wechat_home_window(timeout_seconds=1)
    assert window is not None and window.title == "公众号" and window.xid == "0x2"
```

超时行为必须与 Windows `find_wechat_home_window` 一致（返回 None 还是 raise）：实现前先读 `wechat_home_window_finder.py`，测试对齐其语义；若返回 None，失败路径断言 None 且诊断日志含指引文案（Review Focus #1）。guard 测试：`LinuxHomeWindowGuard(activation_wait_seconds=0.0).activate(object())` 不 raise（V10 结论若要求焦点则改为断言 xdotool 调用）。

- [ ] **Step 2: 运行验证失败**

Run: `uv run pytest tests/modules/window/test_linux_home_window_finder.py -v`
Expected: FAIL

- [ ] **Step 3: 实现 finder 与 guard**

`linux_home_window_finder.py`：`HOME_WINDOW_TITLES = {"公众号", "订阅号", "服务号"}`（对齐 Windows `EXPLICIT_HOME_TITLES`，先读该文件核对）；匹配流程：`list_windows()` → 标题命中 → `window_process_exe(pid)` 含 `WeChatAppEx` → `atspi_call("exists", ...)` 确认控件树在 → 返回 `LinuxHomeWindow`；轮询间隔 0.5s 至 `timeout_seconds`（默认值与 Windows 版一致）。`rect_to_tuple` 在本模块重复定义（决策记录 #4）。`linux_home_window_guard.py`：方法面对齐 `home_window_activation.py` 的 `WindowsHomeWindowGuard`（先读该文件确认 `activate/ensure_target_clickable` 等被消费的方法）；默认 no-op，V10 结论要求焦点时 `activate` 内加 `xdotool windowactivate <xid>`。

- [ ] **Step 4: 运行验证通过 + 提交**

```bash
git add src/modules/window/linux_home_window_finder.py src/modules/window/linux_home_window_guard.py tests/
git commit -m "add linux home window finder and guard"
```

---

### Task 8: 读取层（card reader + home reader + document reader）

**Files:**
- Create: `src/modules/window/atspi_article_card_reader.py`、`atspi_home_reader.py`、`atspi_document_reader.py`
- Test: `tests/modules/window/test_atspi_readers.py`

**Interfaces:**
- Consumes: `atspi_call`（Task 6）、Task 2 的 V9 结论（卡片节点结构样例 → 定位常量与日期分支）
- Produces: `AtspiArticleCardReader(bridge=None)`、`AtspiHomeReader(bridge=None)`、`AtspiDocumentReader(bridge=None)`（`bridge` 关键字可选注入，默认 `atspi_call`——factory 零参/仅关键字参构造，见 `window_runtime_factory.py:56,69`）；公共方法面对齐 `UiaArticleCardReader`/`WechatHomeReader`/`wechat_document_reader` 中被 factory 与下游 service 消费的签名（实现前先读这三个 Windows 文件）；卡片模型含标题/阅读数/点赞数/rect（+日期，视 V9 结论）

- [ ] **Step 1: 写失败测试（假 bridge 夹具取自 V9 dump）**

```python
def test_card_reader_extracts_title_and_metrics():
    cards = AtspiArticleCardReader(bridge=fake_bridge_with_v9_tree).read_cards(fake_window)  # 方法名以 Windows 版为准
    assert cards[0].title == "老河口市委统战部召开统战工作座谈会"
    assert cards[0].read_count == 2162

def test_card_reader_empty_tree_raises_reopen_guidance(monkeypatch):  # Review Focus #2
    # frame 存在但无 document web 子节点（老渲染进程，spec C1）
    with pytest.raises(Exception) as ei:
        AtspiArticleCardReader(bridge=fake_bridge_empty).read_cards(fake_window)
    assert "重新打开" in str(ei.value)

def test_home_reader_extracts_account_name(): ...   # 断言 "走进老河口统战"
def test_document_reader_returns_title(): ...       # 断言文章标题
```

（若 V9 结论含日期组：加 `test_card_reader_groups_by_date`；若无日期：按 spec §10 用户届时拍板的降级策略处理，卡片模型无 date 字段。）

- [ ] **Step 2: 运行验证失败**

Run: `uv run pytest tests/modules/window/test_atspi_readers.py -v`
Expected: FAIL

- [ ] **Step 3: 实现三个 reader**

统一经 `bridge("dump-tree"/"document-title", ...)` 取树后在**项目侧纯函数**里解析（解析函数接受 dict 树，可单测；gi 交互全在 bridge 层）。卡片定位模式（role/name 特征）以 V9 dump 样例钉死在模块常量。名称漂移/匹配失败（Review Focus #5）：异常信息附 dump-tree 摘要（截断前 N 节点）并写 `window_diagnostic_trace_store`（先读其接口）。空树（无 document web 子节点）→ 异常文案含"请关闭并重新打开该窗口（无障碍开关可能刚开启，旧页面不会生成控件树）"。

- [ ] **Step 4: 运行验证通过 + 提交**

```bash
git add src/modules/window/atspi_article_card_reader.py src/modules/window/atspi_home_reader.py src/modules/window/atspi_document_reader.py tests/
git commit -m "add atspi window readers for linux"
```

---

### Task 9: 操作层（clicker + scroller）

**Files:**
- Create: `src/modules/window/atspi_article_clicker.py`、`atspi_home_scroller.py`
- Test: `tests/modules/window/test_atspi_actions.py`

**Interfaces:**
- Consumes: `atspi_call`（Task 6）、Task 3 的 V2/V10 结论
- Produces: `AtspiArticleClicker(bridge=None)`（factory `create_clicker()` 零参构造）、`AtspiHomeScroller(*, wheel_steps, activation_wait_seconds, bridge=None)`（factory 调用签名钉死：`self._scroller_factory(wheel_steps=self._window.scroll_wheel_steps, activation_wait_seconds=self._window.activation_wait_seconds)`，见 `window_runtime_factory.py:79-82`）——方法面对齐 `ArticleClicker`/`WechatHomeScroller`（实现前读这两个 Windows 文件确认被 cursor/scan 消费的方法）

- [ ] **Step 1: 写失败测试（假 bridge 记录调用）**

```python
def test_scroller_issues_wheel_steps_scroll_ops():
    scroller = AtspiHomeScroller(wheel_steps=3, activation_wait_seconds=0.0, bridge=fake_bridge)
    scroller.scroll_down(fake_window)   # 方法名以 Windows 版为准
    assert len(fake_bridge.scroll_calls) == expected_steps   # 换算比按 V2 结论钉死

def test_clicker_presses_matched_card():
    # press op 收到正确的 frame/role/name_contains；命中 False → raise 含诊断摘要（Review Focus #5）
```

- [ ] **Step 2: 运行验证失败**

Run: `uv run pytest tests/modules/window/test_atspi_actions.py -v`
Expected: FAIL

- [ ] **Step 3: 实现 clicker 与 scroller**

clicker：`bridge("press", ...)`；未命中 → 异常含树诊断摘要。scroller：按 V2 结论实现（Atspi scroll-to / xdotool click / 键盘），`wheel_steps` 与 V2 记录的"一步"换算；V2/V10 结论若要求窗口激活，激活调用放 scroller 内（`xdotool windowactivate`）。

- [ ] **Step 4: 运行验证通过 + 提交**

```bash
git add src/modules/window/atspi_article_clicker.py src/modules/window/atspi_home_scroller.py tests/
git commit -m "add atspi clicker and scroller for linux"
```

---

### Task 10: 标签层（browser tabs + reload 钩子）+ window test reader

**Files:**
- Create: `src/modules/window/atspi_browser_tabs.py`、`atspi_window_test_reader.py`
- Test: `tests/modules/window/test_atspi_browser_tabs.py`

**Interfaces:**
- Consumes: `atspi_call`（Task 6）、Task 3 的 V7 结论
- Produces: `AtspiWechatBrowserTabAdapter(*, document_return_timeout_seconds, bridge=None)`（factory 调用签名钉死：`adapter_factory(document_return_timeout_seconds=self._window.article_close_confirm_timeout_seconds)`，见 `window_runtime_factory.py:122-126`）、`AtspiWindowTestReader(bridge=None)`——方法面对齐 `UiaWechatBrowserTabAdapter`/`UiaWindowTestReader`（实现前读 `wechat_browser_tabs.py`、`uia_window_test_reader.py`，确认 `WechatBrowserTabService` 消费的适配面）

- [ ] **Step 1: 写失败测试（关闭时序 = Review Focus #3）**

```python
def test_close_triggers_reload_before_closing_tab():
    adapter = AtspiWechatBrowserTabAdapter(document_return_timeout_seconds=2.0, bridge=fake_bridge)
    adapter.close_current_article_tab(fake_window)  # 方法名以 Windows 版为准
    ops = [c describe of calls]
    assert reload_pressed_before_close(ops)   # press「重新加载」先于 press 标签 close；中间有重渲染等待轮询

def test_close_times_out_then_still_closes():
    # 假 bridge 的 document-title 一直不变 → 超时后仍执行关标签（与 Windows close_as_capture_deadline 语义对齐，先读 wechat_browser_tabs.py 确认返回/raise 行为）

def test_close_without_reload_button_degrades_gracefully():  # Review Focus #5
    # 找不到「重新加载」→ 跳过 reload 直接走关闭流程，并写诊断记录
```

- [ ] **Step 2: 运行验证失败**

Run: `uv run pytest tests/modules/window/test_atspi_browser_tabs.py -v`
Expected: FAIL

- [ ] **Step 3: 实现 tab adapter 与 test reader**

Linux 关闭时序（spec §5.3 拍板的协议钩子形态——差异封装在适配器 close 内部，编排层不改）：① `press`「重新加载」按钮（名称漂移防御见 Step 1 第三测试）；② 轮询 `document-title`/树摘要直至稳定变化（重渲染完成；超时 = `document_return_timeout_seconds`）；③ 按 V7 结论定位标签条 close 按钮并 `press`；④ 确认关闭。主文档 HTML 由 MITM 侧异步入 `CaptureBuffer`，适配器**不**触碰捕获层（决策记录 #3）。test reader：dump-tree 摘要快照，供诊断端点用。

- [ ] **Step 4: 运行验证通过 + 提交**

```bash
git add src/modules/window/atspi_browser_tabs.py src/modules/window/atspi_window_test_reader.py tests/
git commit -m "add atspi browser tab adapter with reload hook"
```

---

### Task 11: Linux 重请求兜底通路（G4）

**Files:**
- Modify: `src/modules/request/chrome_headers.py`（新增公开参数 URL 构造函数）
- Modify: `src/modules/request/article_html_requester.py`（Linux 兜底分支；Windows 回放路径逐字节不动）
- Test: `tests/modules/request/test_article_fallback.py`

**Interfaces:**
- Consumes: `build_chrome_document_headers`、`direct_requests_get`（现有 `chrome_headers.py`）；捕获 flow 的 reference URL（现有捕获产物）
- Produces: `build_public_params_article_url(reference_url: str) -> str`、Linux 兜底请求入口（供捕获失败分支调用；集成点由实施者追踪 `article_html_requester` 的调用方确认——预期在 single_article_capture_service / html_parse_save_service 一带）

- [ ] **Step 1: 写失败测试**

```python
def test_public_params_url_strips_session_keys():
    url = ("https://mp.weixin.qq.com/s?__biz=MzAx&mid=1&idx=1&sn=632d&chksm=8129"
           "&scene=126&sessionid=1797&key=daf9&clicktime=1797&enterid=1797")
    assert build_public_params_article_url(url) == (
        "https://mp.weixin.qq.com/s?__biz=MzAx&mid=1&idx=1&sn=632d&chksm=8129")

def test_fallback_headers_use_chrome_ua_not_wechat():   # spec C7
    headers = build_fallback_document_headers()
    assert "MicroMessenger" not in headers["User-Agent"]

def test_windows_replay_path_untouched():
    # 现有 _normalize_replay_headers/build_wechat_document_headers 行为不变（对齐现有测试或补一个基线测试）
```

（公开参数集合钉死：`__biz/mid/idx/sn/chksm`——spike 已验证该组合 + Chrome UA → 200 完整 HTML。）

- [ ] **Step 2: 运行验证失败**

Run: `uv run pytest tests/modules/request/ -v`
Expected: FAIL

- [ ] **Step 3: 实现兜底分支**

`chrome_headers.py` 加 `build_public_params_article_url`（urllib 解析，保留钉死参数集，其余全删）；`article_html_requester.py` 加 Linux 兜底函数：入参 reference URL → `build_public_params_article_url` → `build_chrome_document_headers` → `direct_requests_get` → 解码（复用现有 `_decode_response`）。捕获失败分支的调用接线：追踪现有 `article_html_requester` 调用点，在 Linux 平台分支改调兜底函数（Windows 分支保持现状回放逻辑）；若调用点无平台分支，则兜底函数独立导出、由 Task 19 E2E 通路 C 验证接线正确。

- [ ] **Step 4: 运行验证通过 + 提交**

```bash
uv run pytest tests/ -v   # PASS
git add src/modules/request/ tests/modules/request/
git commit -m "add linux article re-request fallback with chrome ua"
```

---

### Task 12: 平台分发与装配接线

**Files:**
- Create: `src/services/capture/platform_runtime.py`
- Modify: `src/app/main_orchestrator.py:77-88`（`build_application_runtime` 内两处构造）
- Modify: `dev_server.py:3229` 附近（`WindowRuntimeFactory(backend.runtime.config)`）
- Test: `tests/services/test_platform_runtime.py`

**Interfaces:**
- Consumes: Task 4–10 全部 Linux 类；`WindowRuntimeFactory`/`CaptureRuntimeFactory` 构造签名（`window_runtime_factory.py:24-38`、`capture_runtime_factory.py:20-28`）
- Produces: `is_linux() -> bool`、`build_window_runtime_factory(config) -> WindowRuntimeFactory`、`build_capture_runtime_factory(config, window_factory) -> CaptureRuntimeFactory`（Task 16/17 与 E2E 依赖）

- [ ] **Step 1: 写失败测试**

```python
def test_windows_branch_returns_current_defaults(monkeypatch):
    monkeypatch.setattr(platform_runtime, "is_linux", lambda: False)
    factory = build_window_runtime_factory(config_stub)
    assert type(factory) is WindowRuntimeFactory
    capture = build_capture_runtime_factory(config_stub, factory)
    assert capture._system_proxy_factory is WindowsSystemProxy   # G3

def test_linux_branch_wires_linux_classes(monkeypatch):
    monkeypatch.setattr(platform_runtime, "is_linux", lambda: True)
    factory = build_window_runtime_factory(config_stub)
    assert factory._home_finder is find_wechat_home_window   # Linux 版（linux_home_window_finder 导入）
    capture = build_capture_runtime_factory(config_stub, factory)
    assert capture._system_proxy_factory is LinuxSystemProxy
```

（`HomeArticleCursor`/`WechatBrowserTabService` 两平台共用——决策记录 #5；Linux 分支不替换这两个 factory。）

- [ ] **Step 2: 运行验证失败**

Run: `uv run pytest tests/services/test_platform_runtime.py -v`
Expected: FAIL

- [ ] **Step 3: 实现 platform_runtime 并改两处装配点**

Linux 分支工厂集合：`reader_factory=AtspiArticleCardReader, scroller_factory=AtspiHomeScroller, window_test_reader_factory=AtspiWindowTestReader, home_finder=<linux find_wechat_home_window>, home_reader_factory=AtspiHomeReader, guard_factory=LinuxHomeWindowGuard, clicker_factory=AtspiArticleClicker, tab_adapter_factory=AtspiWechatBrowserTabAdapter`；capture 分支额外 `system_proxy_factory=LinuxSystemProxy`。`main_orchestrator.py:77` 与 `dev_server.py:3229` 改为调用 builder；Windows 分支逐字节等价现状。

- [ ] **Step 4: 运行验证通过 + 全量回归**

Run: `uv run pytest tests/ -v` → PASS；`uv run python -c "from src.app.main_orchestrator import build_application_runtime"` 导入冒烟。

- [ ] **Step 5: 提交**

```bash
git add src/services/capture/platform_runtime.py src/app/main_orchestrator.py dev_server.py tests/
git commit -m "add platform dispatch for linux window and capture runtime"
```

---

### Task 13: G2 直播验证 V1/V3/V8【需用户在场】

**Files:**
- Create: `data/tmp/linux-spike/v1_text.py`、`v3_xtest.py`
- Modify: `docs/superpowers/specs/2026-12-20-linux-wechat-support-design.md`（§6 回填）

**Interfaces:**
- Consumes: 无代码依赖
- Produces: V1 结论（Atspi Text 插入中文的可用方法与焦点要求）→ Task 6 `insert-text` op 微调与 Task 14；V3 结论（XTest/xdotool 向 Qt 主窗口发键能否唤起搜一搜、可用快捷键）→ Task 14 全自动/半自动分支；V8 结论（老进程窗口重开的用户引导要点）→ Task 16 文案

- [ ] **Step 1: 环境准备**：开关置 true（提醒 Orca）；用户打开搜一搜页。
- [ ] **Step 2: V1**：`v1_text.py` 对搜一搜 entry 节点试 `Atspi.Text` 的 `set_text/insert_text` 插入 "lhktzb" 再清空；记录可用方法、是否需要先聚焦节点。
- [ ] **Step 3: V3**：`v3_xtest.py` 用 `xdotool search --name 微信`（主窗口）+ `windowactivate` + `key <组合键>` 逐个尝试候选快捷键（Ctrl+F 等，以实际微信 Linux 版为准）；记录能否唤起搜一搜入口；若全部失败，明确记录"V3 不可行 → G2 走半自动（用户手动开搜一搜页）"。
- [ ] **Step 4: V8 结论整理**：结合 C1 写清"开关置位后老窗口不物化"的产品引导文案要点。
- [ ] **Step 5: 还原开关 + 回填提交**：`gsettings ... screen-reader-enabled false`；结论写回 spec §6；`git commit -m "record V1 V3 V8 spike conclusions"`。

---

### Task 14: atspi_search_automator（搜一搜自动化）

**Files:**
- Create: `src/modules/window/atspi_search_automator.py`
- Test: `tests/modules/window/test_atspi_search_automator.py`

**Interfaces:**
- Consumes: `atspi_call`（Task 6）、V1/V3 结论（Task 13）、`find_wechat_home_window`/`LinuxHomeWindow`（Task 7）
- Produces: `AtspiSearchAutomator(*, search_window_timeout_seconds=5.0, bridge=None)`、`open_official_account(account_identifier: str) -> LinuxHomeWindow | None`（Task 16 钩子消费）

- [ ] **Step 1: 写失败测试（假 bridge）**

```python
def test_open_account_sequence():
    automator = AtspiSearchAutomator(bridge=fake_bridge)
    result = automator.open_official_account("lhktzb")
    ops = [c["op"] for c in fake_bridge.calls]
    # 断言顺序：定位搜一搜窗口 → insert-text(lhktzb) → press(搜索) → press(账号结果，名称含目标) → 主页窗口出现

def test_open_account_without_search_window_guidance():
    # V3 可行分支：先尝试唤起搜一搜（xdotool 键序列断言）；不可行分支：返回 None + 指引文案含"手动打开搜一搜"
```

- [ ] **Step 2: 运行验证失败**

Run: `uv run pytest tests/modules/window/test_atspi_search_automator.py -v`
Expected: FAIL

- [ ] **Step 3: 实现**：序列 = 找/唤起搜一搜窗口（X11 标题"微信"+WeChatAppEx；V3 结论决定唤起方式）→ `insert-text` 账号标识（V1 结论的方法）→ `press`「搜索」→ 轮询结果节点 → `press` 账号结果按钮（name_contains 匹配标识或公众号名；多结果取第一个并记诊断）→ 轮询 `find_wechat_home_window` 出现。名称漂移防御同 Task 8 模式（Review Focus #5）。

- [ ] **Step 4: 运行验证通过 + 提交**

```bash
uv run pytest tests/ -v   # PASS
git add src/modules/window/atspi_search_automator.py tests/
git commit -m "add atspi search automator for linux"
```

---

### Task 15: target_account 命令模型 + API + 前端

**Files:**
- Modify: `src/services/main_flow/main_flow_models.py:21-45`（`MainFlowCommand` 加字段）
- Modify: `dev_server.py:594`（`/api/task/start`）及 payload 解析处（~1221-1233 一带，追踪 `MainFlowCommand` 实际构造点）
- Modify: `vue-project/src/App.vue`（任务表单 + payload ~730 行 `recordLimit` 一带）
- Modify: `src/webview/assets/`（Vue 构建产物）
- Test: `tests/services/test_main_flow_command_target_account.py`

**Interfaces:**
- Consumes: 无
- Produces: `MainFlowCommand.target_account: str | None`（Task 16 消费）；wire 字段 `targetAccount`（camelCase，对齐 `recordLimit` 习惯）

- [ ] **Step 1: 写失败测试**

```python
def test_target_account_defaults_none():
    assert MainFlowCommand().target_account is None

def test_target_account_normalized():
    assert MainFlowCommand(target_account="  lhktzb  ").target_account == "lhktzb"
    assert MainFlowCommand(target_account="   ").target_account is None
```

- [ ] **Step 2: 运行验证失败**

Run: `uv run pytest tests/services/test_main_flow_command_target_account.py -v`
Expected: FAIL

- [ ] **Step 3: 实现三层接线**：① `MainFlowCommand` 末尾加 `target_account: str | None = None`；`__post_init__` 用 `_text()` 归一化（空串→None；frozen dataclass 用 `object.__setattr__`，对齐现有校验风格）；② `dev_server.py` payload 解析 `payload.get("targetAccount")` 传入 `MainFlowCommand` 构造点；③ `App.vue` 任务表单加输入框（label「公众号标识（选填，Linux）」，placeholder「微信号或公众号名，如 lhktzb」），提交 payload 加 `targetAccount`。Windows 不在 UI 暴露该字段，传入亦被 Task 16 钩子忽略。

- [ ] **Step 4: 构建前端 + 手动冒烟**

Run: `cd vue-project && npm run build`
Expected: 构建成功，产物更新到 `src/webview/assets/`；启动应用，任务表单出现新输入框。

- [ ] **Step 5: 运行测试 + 提交**

```bash
uv run pytest tests/ -v   # PASS
git add src/services/main_flow/main_flow_models.py dev_server.py vue-project/src/App.vue src/webview/assets/ tests/
git commit -m "add target account field to task command api and form"
```

---

### Task 16: HomeScanService.initialize G2 钩子

**Files:**
- Modify: `src/services/main_flow/home_scan_service.py:86-100`（`initialize` 的 window is None 分支）
- Test: `tests/services/test_home_scan_g2_hook.py`

**Interfaces:**
- Consumes: `MainFlowCommand.target_account`（Task 15）、`AtspiSearchAutomator`（Task 14）、`find_wechat_home_window`（Task 7）、`is_linux`（Task 12）、V8 结论（Task 13，文案要点）
- Produces: Linux + target_account 时的自动打开通路；无 target_account 或 Windows 时行为逐字节不变

- [ ] **Step 1: 写失败测试**

```python
def test_windows_ignores_target_account(monkeypatch):
    monkeypatch.setattr(home_scan_mod, "is_linux", lambda: False)
    # window=None + target_account="lhktzb" → 仍 raise 原文案 "未找到公众号主页窗口，请先打开公众号主页"（G3）

def test_linux_without_target_account_unchanged():
    # raise 文案与现状一致

def test_linux_auto_open_success(monkeypatch):
    # 第一次 find 返回 None；假 automator 记录 open_official_account 被调且参数为 "lhktzb"；第二次 find 返回假窗口 → 正常继续

def test_linux_auto_open_failure_guidance(monkeypatch):  # Review Focus #1
    # automator 返回 None → raise HomeScanError，文案含「登录」「搜一搜」指引，V8 结论要求时含重开窗口提示
```

- [ ] **Step 2: 运行验证失败**

Run: `uv run pytest tests/services/test_home_scan_g2_hook.py -v`
Expected: FAIL

- [ ] **Step 3: 实现钩子**：`initialize` 中 `window is None` 时：`is_linux() and command.target_account` → 构造 `AtspiSearchAutomator` → `open_official_account(command.target_account)` → 成功后重跑一次 `find_home_window` → 仍 None 或 automator 返回 None → raise 带指引的 `HomeScanError`（文案含：微信已登录、手动打开搜一搜页（半自动降级时）、必要时重开窗口）。automator 注入：`HomeScanService` 构造加可选参数 `search_automator_factory`（默认 None → 惰性构造），避免测试起真环境。

- [ ] **Step 4: 运行验证通过 + 全量回归 + 提交**

```bash
uv run pytest tests/ -v   # PASS
git add src/services/main_flow/home_scan_service.py tests/
git commit -m "hook linux auto-open into home scan initialize"
```

---

### Task 17: 自检/诊断 Linux 最小适配集（spec §5.7 + §5.5 接线）

**Files:**
- Modify: `src/services/capture/preflight_service.py:49-51` 一带（CA/依赖检查）
- Modify: `src/modules/system/startup_self_check_service.py`（Linux 分支）
- Modify: `dev_server.py:3065,3127`（CA 安装诊断端点）、`dev_server.py:2120`（代理快照消息）、Playwright 自检文案处
- Modify: 旧子进程捕获相关端点（Linux 返回"本期不支持"）
- Test: `tests/services/test_preflight_linux.py`

**Interfaces:**
- Consumes: `LinuxCaStore`/`LinuxA11ySwitch`（Task 5）、`is_linux`（Task 12）、ProxySnapshot 编码（Task 4）、V4 结论（Task 2，Orca 文案）
- Produces: Linux 下自检不误报、CA 自动安装、a11y 开关代置位+告知、代理消息正确（Review Focus #5 的诊断出口）

- [ ] **Step 1: 写失败测试**

```python
def test_preflight_linux_checks_pem_and_nss_not_cer(tmp_path):
    # Linux 分支：CA 检查走 LinuxCaStore.is_installed（假实现返回 False）→ 报告缺 CA 并触发自动 install；不误报 .cer 缺失

def test_preflight_windows_unchanged():
    # is_linux False → 现状行为逐字节一致

def test_a11y_switch_ensured_at_startup_with_notice(monkeypatch):
    # 假 LinuxA11ySwitch：ensure_enabled 返回 True → 启动自检输出含 Orca 朗读告知（文案按 V4 结论）
```

- [ ] **Step 2: 运行验证失败**

Run: `uv run pytest tests/services/test_preflight_linux.py -v`
Expected: FAIL

- [ ] **Step 3: 实现各分支**：① preflight Linux 分支：CA 检查走 `LinuxCaStore.is_installed()`，缺失 → `install(<pem 路径>)` 自动安装（pem 路径解析：`system.yaml` `ca_cert_path` 的 `.cer`→`.pem` 或配置平台化，实施者择一并记录），Windows 专属项（注册表代理等）替换为 gsettings 检查或标注"仅 Windows"；② `startup_self_check_service` Linux 分支：gi（`/usr/bin/python3 -c "import gi,gi.repository.Atspi"`）/certutil/x11 工具（xwininfo、xdotool）/gsettings 可用性检查，缺失输出 apt 指引（`python3-gi gir1.2-atspi-2.0 x11-utils xdotool libnss3-tools`）；并接 `LinuxA11ySwitch.ensure_enabled()`——置位成功时输出告知（含 V4 结论的 Orca 说明），**不自动恢复**（spec §5.5 拍板）；③ CA 安装端点 Linux 分支：certutil NSS 命令序列 + 指引文案（替换 `certutil -user -addstore Root` 与 Windows CA_INSTALL_GUIDE）；④ 代理消息（dev_server.py:2120）：识别 Linux 快照编码（`http=…;https=…`）输出人类可读串；⑤ Playwright 自检动作文案平台条件化；⑥ 旧子进程捕获端点 Linux 返回"本期不支持（Linux 仅 in-process 捕获）"。

- [ ] **Step 4: 运行验证通过 + 提交**

```bash
uv run pytest tests/ -v   # PASS
git add src/services/capture/preflight_service.py src/modules/system/startup_self_check_service.py dev_server.py tests/  # 路径以实际改动为准，逐个核对
git commit -m "adapt self-check and diagnostics for linux"
```

---

### Task 18: V6 探索——主页列表刷新通路（可选，非门控）【需用户在场】

**Files:**
- Create: `data/tmp/linux-spike/v6_home_refresh.py`
- Modify: `docs/superpowers/specs/2026-12-20-linux-wechat-support-design.md`（§6 回填）

**Interfaces:**
- Consumes: spike 环境（开关 + 手动起 mitmproxy）
- Produces: V6 结论（下拉刷新模拟/分页/重开窗口能否让主页列表数据走网络）→ 只影响后续去重精度优化（spec R6 两级策略已兜底），**不门控任何已排任务**

- [ ] **Step 1:** 起 mitmproxy（复用 spike 命令：`.venv/bin/mitmdump --listen-port 18000 --set confdir=.mitmproxy --set ssl_insecure=true`）+ 开关置 true + 系统代理手动指向 18000（测完还原 7897）。
- [ ] **Step 2:** `v6_home_refresh.py`：对主页窗口尝试 ① xdotool 下拉拖拽模拟刷新；② 滚动到底观察分页请求；③ 关闭重开主页窗口观察 profile_ext/列表 API 是否走代理。记录命中情况。
- [ ] **Step 3:** 还原环境（代理 7897、开关 false、停 mitmdump）；结论回填 spec §6；`git commit -m "record V6 spike conclusions"`。

---

### Task 19: E2E 直播验证 + Linux 使用文档

**Files:**
- Create: `doc/quick_start_linux.md`（对齐 `doc/quick_start.md` 风格）
- Create: `data/tmp/linux-spike/e2e_checklist.md`（运行记录）
- Modify: `docs/superpowers/specs/2026-12-20-linux-wechat-support-design.md`（状态行补"实施完成"）

**Interfaces:**
- Consumes: Task 1–18 全部产物
- Produces: 端到端可用结论；用户文档

- [ ] **Step 1: 写 Linux 快速上手文档**：前置条件（官方微信 4.1.1.4+、GNOME/XWayland、**已登录**（C12）、apt 依赖：python3-gi gir1.2-atspi-2.0 x11-utils xdotool libnss3-tools）、a11y 开关与 Orca 朗读告知、系统代理窗口期说明、运行方式（`uv run python main.py`）、任务表单「公众号标识」用法（自动打开 lhktzb 示例）、常见失败对照（未登录/老进程不物化/按钮漂移诊断）。
- [ ] **Step 2: E2E 通路 A（自动打开）**：开关置 true → 启动应用 → 任务表单填 `targetAccount=lhktzb` → 启动任务 → 预期：搜一搜自动化打开「走进老河口统战」主页 → 扫描卡片 → 逐篇点击 → reload 捕获主文档 → 解析归档成功（对照 SQLite 与 storages/ 产物）。
- [ ] **Step 3: E2E 通路 B（手动窗口，现状 UX 对齐）**：清空 targetAccount，用户手动打开主页 → 任务照常跑通。
- [ ] **Step 4: E2E 通路 C（兜底）**：人为制造 reload 捕获失败（如临时改按钮名匹配常量）→ 预期走 Task 11 的重请求兜底（Chrome UA + 公开参数）拿到 HTML（spec C7 组合已预验证）。
- [ ] **Step 5: Windows 回归确认**：`uv run pytest tests/ -v` 全绿；`git diff 412b4a6..HEAD --stat` 审查共享文件改动仅限向后兼容分支（proxy_state/home_scan_service/main_orchestrator/dev_server/article_html_requester）；本机无 Windows——最终人工回归由用户在 Windows 侧执行，在交付说明中明示。
- [ ] **Step 6: 全环境还原确认**：代理 7897、开关 false、Orca 退出、无遗留 mitmdump/xdotool 进程。
- [ ] **Step 7: 提交**

```bash
git add doc/quick_start_linux.md docs/
git commit -m "add linux quick start guide"
```

---

## 计划级决策记录（实施者不再重开）

1. **AT-SPI 接入形态**：系统 python3 辅助脚本子进程（`atspi_ops.py` 独立、gi 延迟导入），项目 venv 不装 PyGObject——依据：仓库 pyproject 注释记录镜像源无 PyGObject wheel；spike 已证系统 python3 带 gi+Atspi；与项目既有子进程模式（mitm_capture_process）一致。
2. **ProxySnapshot 扩展形态**：基类加 `raw: Mapping | None = None` 可选字段（而非子类）——frozen slots 子类化有坑、改动最小、Windows 默认 None 零影响；Linux 只走 in-process，raw 不经 wire 也保真。
3. **reload 等待信号**：只用窗口层重渲染完成（document-title/树稳定），tab 适配器不触碰 CaptureBuffer——避免窗口层与捕获层耦合；主文档异步入 buffer 由现有 STOP_CAPTURE/RESULT 机制收取。
4. **`rect_to_tuple` 在 Linux finder 模块重复定义**：避免 Linux 模块导入 Windows 模块（uiautomation 依赖风险）；微小纯函数，重复成本低于耦合成本。
5. **`HomeArticleCursor`/`WechatBrowserTabService` 两平台共用**：评审确认 cursor 无 UIA 依赖；tab service 是适配器模式，共用服务类 + 平台适配器。
6. **V6 非门控**：spec R6 已定两级去重兜底（标题去重为主、URL 去重按需），V6 结论只作精度优化。
7. **构造函数注入约定**：所有 Linux 模块构造函数零参可构造（factory 兼容），可测性靠关键字可选注入（`bridge=`/`runner=`）——Task 8/9/10/14 的测试签名以此为准。
8. **重请求兜底参数集**：公开参数钉死 `__biz/mid/idx/sn/chksm`（spike 实证组合），其余会话参数（key/sessionid/clicktime 等）一律剥离。