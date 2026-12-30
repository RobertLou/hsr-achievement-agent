# HSR Agent

面向 AI 助手的《崩坏：星穹铁道》全功能自动化与攻略工具箱，覆盖成就查漏补缺、大世界寻箱、书籍图鉴收集、模拟宇宙、货币战争、活动小游戏与日常托管。

本项目把个人进度、公开攻略、游戏操控和 AI 调度分成四块独立管理，互不干扰。实机跑图时优先用轻量文字状态替代频繁看高清截图，既省流量又大幅提速，单步响应可达毫秒级。

> **一句话上手** · 完整步骤见 [SETUP.md](SETUP.md)
>
> 以**管理员权限**打开 Antigravity、Claude Code、Cursor 或 Codex，直接发送：
> ```text
> 帮我克隆 github.com/RobertLou/hsr-agent，按 SETUP.md 自动配好环境，带我清星铁成就、找宝箱或收集书籍。
> ```
> [AGENTS.md](AGENTS.md) 与 [CLAUDE.md](CLAUDE.md) 已内置首次启动检查。第一次使用会自动帮你装好依赖、找到游戏路径并完成视角校准；如果只想寻箱、找书、刷模拟宇宙或做日常，不用导入成就列表也能直接开跑。

---

## 核心功能

### 1. 全系列成就查漏补缺
- **三视频快速核对**：用 `scripts/bili-guide.mjs` 在 2–5 秒内同时拉取 3 位 UP 主的视频关键帧拼图和前 15 条热评，不用人工刷视频，也不需要安装 `ffmpeg` 或 `yt-dlp`。遇到难看清的瞬间操作，还可以用 `scripts/tools/bili_clip_frames.py` 截取更密集的画面。
- **单成就攻略卡片库**：`guides/achievement/` 按游戏内官方分类整理，现已收录 **141 张**单成就卡片，写明 `L1–L4` 难度、是否已实机验证通关以及对应的自动脚本，由 `scripts/validate_guides.py --rebuild-index` 自动检查并更新目录。
- **免 Cookie 导入成就**：`scripts/sync_achievements.mjs` 除了支持米游社 Cookie 同步，还支持直接导入椰羊、UIAF、星穹工坊和 StarRailTracker 导出的 JSON 文件，自动找出未完成条目并匹配现成攻略。

### 2. 大世界宝箱与战利品全收集
- **不靠离线地图的自动寻箱**：通过 `scripts/tools/minimap_planner.py` 与 `scripts/tools/chest_hunter.py`，直接从游戏左上角小地图识别墙壁和可走路线，支持大地图扫描、大黑塔同层宝箱追踪与自动绕障寻路；遇到跨楼层、门锁或机关时会自动截图交回 AI 判断。
- **分星球宝箱路线库**：`guides/chests/` 按六大星球建立目录与索引，结合 `profile.local.json` 按你的角色盒自动选用合适的寻箱方式，目前已收录 **10 张**复杂立体地图的实测查漏路线（含星球通用机制 `_overview.md`）。

### 3. 书籍与图鉴查漏收集
- **跨地图定位与批量补书**：详见单文件 Skill [guides/books.md](guides/books.md)，结合书架图鉴比对、B 站三视频定位与热评纠偏、全图通用传送器 `scripts/tools/teleport.py`，支持按星球聚类找齐散落阅读物，自动处理子地图与楼层切换。

### 4. 模拟宇宙、货币战争与高难小游戏
- **模拟宇宙半自动推图**：`scripts/tools/su_room_runner.py` 与 `scripts/tools/su_ud_overwrite.py` 覆盖黄金与机械、不可知域与寰宇蝗灾，内置靠近交互点急停、自动选权杖和组件，并严格跳过消耗体力的沉浸奖励。
- **货币战争 A0 刷首领与自动控场**：`scripts/tasks/cw_reroll_hunt.py` 支持按位面分别筛选多个目标首领阵营并自动跳过结算页，搭配 `scripts/tasks/cw_boss_guard.py` 在关键阶段瞬间关闭自动战斗，方便拿下各类机制成就。
- **2D 跳跳乐与专项脚本**：`scripts/tools/jump2d_step.py` 利用 `Esc` 暂停把实时 2D 跳跳乐变成“看一步走一步”，避免 AI 思考慢半拍掉坑；同时内置 3D 机巧鸟、联动塔防、哈努战线等 **22 个**单成就和小游戏专项脚本。

### 5. 社区开源工具协同
- `integrations/` 目录收录可搭配使用的星铁社区工具接入卡；本仓库只通过命令行/MCP 独立进程调用外部工具，不搬运第三方源码，避免开源协议冲突。
- 现已收录 **三月七小助手**、**货币战争 Agent `cwagent`**、**模拟权杖 `Simulated_Scepter`** 与 **绯绯狐工具箱 `FeifeiFox Toolbox`**，让规则挂机、战前排轴和 AI 视觉跑图各干各擅长的事，详见 [integrations/README.md](integrations/README.md)。

### 6. 全 16:9 分辨率适配、一键体检与安全保护
- **全屏与窗口化自适应**：通过 `scripts/ui_coords.py` 与 `config/ui_layout.json`，自动适配 720p、1080p、1440p、4K 等任意 16:9 分辨率的全屏和窗口模式。
- **一键安装与环境体检**：提供 `setup.ps1` 与 `scripts/doctor.py`，自动检查管理员权限、依赖包、游戏路径和窗口状态，生成本机配置与角色盒文件，还可导出不含个人隐私的排查报告。
- **多重安全红线**：`scripts/nav_ctrl.py` 与 `scripts/observe.py` 只在游戏位于前台时发送按键，内置 16 项高风险按钮拦截，绝不私自领成就星琼、不动后备体力、不改遗器光锥；任何时候按 `F12` 或把鼠标甩到屏幕左上角 `(0, 0)` 都会立刻停手松键。此外还配套了 10 分钟定时巡检与连卡两次自动停手排查机制，防止长时间空转。

---

## 功能覆盖一览

| 功能模块 | 当前状态 | 对应攻略与核心脚本 |
| --- | :---: | --- |
| **全系列成就查漏补缺** | ✅ 主力成熟 | `guides/achievement/` 共 141 张卡片 · `sync_achievements.mjs` · `bili-guide.mjs` |
| **大世界宝箱与战利品全收集** | 🚧 持续共建 | `guides/chests/` 10 张实测地图 · `chest_hunter.py` · `minimap_planner.py` |
| **书籍与阅读物图鉴收集** | ✅ 实机可用 | [guides/books.md](guides/books.md) · `tools/teleport.py` · `bili-guide.mjs` |
| **模拟宇宙** · 黄金与机械 / 不可知域 / 蝗灾 | ✅ 半自动可用 | `tools/su_room_runner.py` · `tools/su_ud_overwrite.py` |
| **货币战争与高难机制战** | ✅ 专项覆盖 | `tasks/cw_reroll_hunt.py` · `tasks/cw_boss_guard.py` · `integrations/cwagent.md` |
| **高难小游戏、塔防与 2D 跳跳乐** | ✅ 专项覆盖 | `tools/jump2d_step.py` · `tools/bird_pilot.py` · `tasks/bangboo_td.py` 等 |
| **日常委托、实训与社区工具协同** | ✅ 规则落地 | `progress/daily-plan.md` · `integrations/march7th-assistant.md` |
| **云·星穹铁道独立运行** | 📋 规划中 | 后台浏览器运行，不占用本机屏幕和键鼠 |

---

## 目录结构

```text
hsr-agent/
├── README.md                     # 项目总览与功能说明
├── SETUP.md                      # 新用户首次初始化指南
├── AGENTS.md                     # AI 工作规则、安全红线与复盘流程
├── CLAUDE.md                     # Claude Code 等工具入口说明
├── setup.ps1                     # Windows 一键初始化脚本
├── requirements.txt              # Python 依赖清单
├── config.example.json           # 本机路径配置示例，本地复制为 config.local.json
├── config/ui_layout.json         # 统一的 16:9 屏幕坐标、识别区域与 16 项危险词拦截表
├── assets/templates/             # 脚本用到的界面比对模板图片
├── docs/                         # 架构说明、作业流程、操控手册、防卡死规范与踩坑记录
├── guides/                       # 公开攻略库
│   ├── README.md                 # 攻略库总入口
│   ├── achievement/              # 成就单卡片库，按官方分类存放，共 141 张卡片
│   ├── chests/                   # 各星球和子地图宝箱路线库
│   └── books.md                  # 书架阅读物 / 书籍查漏单文件 Skill
├── integrations/                 # 社区开源工具接入说明卡
├── scripts/                      # 识图、按键、抓攻略、同步进度与专项自动脚本
│   ├── README.md                 # 全量脚本清单与命令用法
│   ├── tools/                    # 13 个跨任务通用工具
│   └── tasks/                    # 22 个单成就和小游戏专项脚本
├── templates/                    # 攻略卡片、寻箱路线、进度看板与复盘空白模板
├── progress/                     # 个人进度与日志，默认不上传 Git，仅保留 README.md
└── cache/                        # 运行期截图与 B 站缓存，默认不上传 Git
```

---

## 快速上手

完整交互步骤、导出方式与常见问题请查看 [SETUP.md](SETUP.md)。

1. **一键初始化与体检** — 在 Windows 管理员终端运行，需安装 Python 3.10+ 和 Node.js 20+：
   ```powershell
   .\setup.ps1
   # 随时复查环境或导出不含隐私的排查报告
   python scripts/doctor.py --report
   ```
2. **导入个人成就清单** — 仅清成就时需要，寻箱、找书、刷模拟宇宙或做日常可直接跳过：
   ```powershell
   # 推荐免 Cookie，导入椰羊 / UIAF / 星穹工坊 / StarRailTracker 导出的 JSON
   node scripts/sync_achievements.mjs --from-json path\to\exported.json --init-status
   # 或使用米游社 Cookie 全量同步
   node scripts/sync_achievements.mjs --cookie path\to\mys-cookie.txt --init-status
   ```
3. **校准视角并启动 AI** — 根据 `profile.local.json` 自动适配你的角色盒：
   ```powershell
   python scripts/nav_ctrl.py preflight
   .\scripts\calibrate.ps1
   ```
   日常接续直接发送：`请按 AGENTS.md 与 progress/status.md 接续今天的星铁任务。`

---

## 文档导航

| 使用场景 | 直达文档 |
| --- | --- |
| 首次安装、导入成就并校准视角 | [SETUP.md](SETUP.md) |
| 查阅成就卡片库与地图宝箱全收集攻略 | [guides/README.md](guides/README.md) · [guides/achievement/README.md](guides/achievement/README.md) · [guides/chests/README.md](guides/chests/README.md) |
| 搭配三月七小助手、`cwagent` 等外部社区工具 | [integrations/README.md](integrations/README.md) |
| 查阅全部自动化脚本与命令用法 | [scripts/README.md](scripts/README.md) |
| 参与社区共建，补充攻略或脚本 | [CONTRIBUTING.md](CONTRIBUTING.md) · [templates/chest-map-guide.md](templates/chest-map-guide.md) |
| 了解 AI 运行规范、操控手册与实测避坑 | [AGENTS.md](AGENTS.md) · [docs/sre-principles.md](docs/sre-principles.md) · [docs/architecture.md](docs/architecture.md) · [docs/lessons-learned.md](docs/lessons-learned.md) |

---

## 使用前提、免责声明与致谢

- **运行前提**：Windows 游戏客户端默认以管理员权限运行，所有操控脚本都需要在管理员权限终端里执行，游戏画面需设为任意 16:9 比例的全屏或窗口模式。
- **免责声明**：本项目只做画面识别和常规键鼠模拟，不读取也不修改游戏内存、不注入 DLL、不篡改网络协议，仅供 AI 自动化与个人学习研究参考；请遵守游戏用户协议，自行评估并承担本地模拟操作的相关风险。
- **参考与致谢**：借鉴了 [star-rail-collect-kit](https://github.com/adlsdztony/star-rail-collect-kit) 的文档约定与账本隔离思路，以及 [hsr-currency-wars-agent](https://github.com/64673a/hsr-currency-wars-agent) 的 AI 视觉游玩星铁工具化思路。
