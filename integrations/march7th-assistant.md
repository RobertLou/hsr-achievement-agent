---
name: "三月七小助手（March7thAssistant / M7A）"
slug: "march7th-assistant"
repo: "https://github.com/moesnow/March7thAssistant"
homepage: "https://m7a.top"
license: "GPL-3.0"
platforms: ["windows", "macos", "linux"]
cli_entry: "m7a.exe"
requires_foreground: true
consumes_stamina: true
---

# 三月七小助手（March7thAssistant / M7A）集成说明卡

**三月七小助手（M7A）** 是社区成熟度极高的《崩坏：星穹铁道》全自动开源工具，内置面向脚本与 AI Agent 的专用命令行入口 `m7a.exe` 及官方技能说明。将其接入本仓库后，可把**高频日常、清体力与周常循环**交给 M7A 高速稳定执行，而把**长尾隐藏成就、新图寻箱、2D JUMP 与一次性解谜**留给本仓库 AI Agent 处理。

- **官方仓库**：<https://github.com/moesnow/March7thAssistant>
- **官方文档 / 官网**：<https://m7a.top>
- **开源协议**：`GPL-3.0`（通过独立进程调用本机已安装程序，本仓库不拷贝或分发其源码）

---

## 1. 核心功能与本项目分工边界

| 能力领域 | M7A 任务 ID | 推荐执行方 | 说明 |
| --- | --- | :---: | --- |
| **每日一条龙 / 日常 / 每日实训** | `main` / `routine` / `daily` | **优先 M7A** | 自动委托、活跃度、清体力、领实训/邮件/无名勋礼等 |
| **清体力（花萼/遗器/周本等）** | `power` | **优先 M7A** | 按 M7A 内配置刷本消耗自然开拓力 |
| **差分宇宙 / 模拟宇宙 / 不可知域** | `divergent` / `universe` / `unknowable`（含 `loop` / `temp`） | **优先 M7A**（周常刷分） / **本仓库**（特定成就） | 刷周常积分交给 M7A；需要做指定奇物/事件/隐藏成就交给本仓库 |
| **货币战争** | `currencywars` / `currencywarsloop` / `currencywarstemp` | **M7A（挂机刷分）** / **[cwagent](cwagent.md)（高难冲分）** | 周常积分与图鉴循环用 M7A（零 Token）；高难段位与临场转阵用 `cwagent` |
| **高难周常（混沌/虚构/末日）** | `forgottenhall` / `purefiction` / `apocalyptic` | **优先 M7A** | 常规打满星可用 M7A；做特定机制成就交给本仓库 |
| **大世界锄大地** | `fight` | **优先 M7A** | 固定路线刷怪经验/材料 |
| **兑换码 / 角色面板导出 / 同步预设编队** | `redemption` / `character_export` / `preset_sync` | **优先 M7A** | `character_export` 可辅助维护本仓库 `profile.local.json` |
| **隐藏成就 / 新版本地图寻箱 / 2D JUMP / 解谜** | — | **本仓库 AI Agent** | 依赖 3 视频交叉验证与视觉推理，由 `guides/` + `nav_ctrl.py` 执行 |
| **云·星穹铁道 / 桌面分身 / 触屏后端** | 通过 M7A 内部设置开启（`cloud_game_enable` 等） | **M7A 原生支持** | 若用户在 M7A 中启用了云游戏或桌面分身，可按其原生后端运行 |

---

## 2. 本机自动探测与安装引导

### 第一步：探测本机安装位置（按顺序，严禁全盘扫盘）
1. **优先读取 M7A 官方安装登记表**（M7A 每次启动会自动写入最近使用的路径与版本）：
   - Windows：`%LOCALAPPDATA%\March7thAssistant\installs.json`（读取 `installs[0].path`）
   - macOS / Linux：`${XDG_DATA_HOME:-~/.local/share}/March7thAssistant/installs.json`
2. **其次读取本仓库 `config.local.json`** 中的 `integrations.march7th_dir`（若用户手动指定）。
3. 若均未找到，直接询问用户安装路径，或引导安装。

> [!TIP]
> 新版 M7A 安装目录内自带官方 Agent 技能说明书 `assets/agent/skills/march7th-assistant/SKILL.md`（包含多账号、流程编排、排障等进阶细节）。探测到安装目录后，AI 如遇进阶需求（如切换多账号或运行自定义流程），可直接 `read_file` 查阅该文件。

### 第二步：尚未安装时的官方指引
- **普通用户（推荐）**：前往 [GitHub Releases](https://github.com/moesnow/March7thAssistant/releases) 或 [官网 m7a.top](https://m7a.top) 下载发行版压缩包，解压后先双击 `March7th Launcher.exe` 完成首次使用确认与游戏路径配置。
- **源码运行**：需 Python 3.12–3.14，克隆 `https://github.com/moesnow/March7thAssistant` 后执行 `pip install -r requirements.txt` 与 `python -m tools.i18n compile`，CLI 入口改用 `python main.py`（参数与 `m7a.exe` 一致）。

---

## 3. 启动前安全红线核对（必检）

每次由本仓库 AI 助手调度 M7A 前，必须满足以下 4 条护栏：

1. **窗口互斥**：确认本仓库当前没有任何实机执行子 Agent 在运行（M7A 与 `nav_ctrl.py` 不可同时控窗）。
2. **显式授权**：
   - 只读查询（`--status`、`--list --json`）可直接执行；
   - 涉及日常、清体力或领奖的任务（`main`、`routine`、`daily`、`power` 等）**必须由用户明确要求运行**，不可在清成就流程中擅自触发。
3. **高危资产项复核**：首次调度前提醒或核对 M7A 的 `config.yaml`，确保未误开启**消耗星琼/燃料换体力、遗器自动分解、未授权使用付费云游戏时长**等高危设置。
4. **运行后不关机/不锁屏**：统一附加 `--after-finish None`，避免 M7A 跑完后自动关机或关掉游戏打断后续本仓库任务（除非用户明确要求关机）。

---

## 4. 标准 CLI 调用速查（Windows 推荐 `m7a.exe`）

Windows 新版安装目录提供 3 个入口：`March7th Launcher.exe`（图形界面）、`March7th Assistant.exe`（需管理员权限 CLI）、**`m7a.exe`（专为脚本与 AI Agent 设计，查询无需管理员权限，执行任务时自动转发并回传实时日志与退出码）**。

> PowerShell 读取中文 JSON/日志前建议先设置 `[Console]::OutputEncoding = [Text.Encoding]::UTF8`。

```powershell
# 1. 查看状态（版本、是否完成首次确认、游戏路径、正在运行的任务、最近 5 次记录）
.\m7a.exe --status

# 2. 列出当前版本与后端支持的全部任务 ID（JSON）
.\m7a.exe --list --json

# 3. 执行每日实训 / 完整日常 / 清体力（统一附带 --after-finish None --json）
.\m7a.exe daily --after-finish None --json
.\m7a.exe routine --after-finish None --json
.\m7a.exe power --after-finish None --json
.\m7a.exe main --after-finish None --json

# 4. 周常与专项任务示例
.\m7a.exe divergent --after-finish None --json
.\m7a.exe currencywars --after-finish None --json
.\m7a.exe forgottenhall --after-finish None --json
.\m7a.exe purefiction --after-finish None --json
.\m7a.exe apocalyptic --after-finish None --json
.\m7a.exe redemption --after-finish None --json
.\m7a.exe character_export --after-finish None --json

# 5. 运行用户在 GUI 中编排的自定义流程
.\m7a.exe --list-workflows
.\m7a.exe --workflow-name "<流程名称>" --after-finish None --json

# 6. 长任务异步启动与跟踪 / 紧急暂停或停止
.\m7a.exe daily --after-finish None --detach
.\m7a.exe --follow latest
.\m7a.exe --control current pause    # 暂停
.\m7a.exe --control current resume   # 继续
.\m7a.exe --control current stop     # 优雅停止当前任务（含 GUI 启动的任务）
```

### 退出码判定表

| 退出码 | 含义 | AI 处置动作 |
| :---: | --- | --- |
| `0` | 成功 | 解析末行 JSON 摘要，进入跑后交棒验收 |
| `1` | 任务失败 | 读取运行记录中的 `error` 与 `logs_dir` 日志并向用户汇报 |
| `2` | 参数错误 / 账号参数不适用 | 核对 `--list --json` 与多账号配置 |
| `3` | 未完成首次使用确认 | 提示用户打开 `March7th Launcher.exe` 完成首次确认 |
| `4` | 已有任务在运行 | 切勿重复启动；可选择 `--follow latest` 或等待完成 |
| `5` | 未获得管理员权限 | 提示用户批准 UAC 或在 M7A 设置中开启「免 UAC 运行」 |
| `6` | 任务被手动停止 | 确认窗口状态后向用户汇报已中止 |

---

## 5. 跑后交棒验收

M7A 退出（返回 `0`）且后续仍需运行本仓库成就/寻箱任务时：
1. 若用户游戏分辨率被 M7A 调整为 `1920×1080`（16:9），本仓库 `ui_coords.py` 已原生自适应缩放，无需改回 `2560×1440`；若发现非 16:9，提示用户调回标准 16:9。
2. 运行 `python scripts/observe.py --json` 确认游戏回到干净大世界（无残留弹窗或结算页），再继续派发本仓库任务。
