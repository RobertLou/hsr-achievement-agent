# HSR Achievement Agent（星穹铁道全功能 AI Agent 与攻略工具箱）

面向 AI Agent 的《崩坏：星穹铁道》**全功能自动化与结构化攻略框架**（从全系列成就查漏补缺起步，持续扩展至大世界寻箱、模拟宇宙、活动小游戏与日常托管）。

- **四层解耦架构**：将「个人成就账本（本地忽略）」「公共单成就攻略卡片库」「低延迟视觉感知与 Win32 控键引擎」「主控 / 短生命周期子 Agent 执行协议」彻底分层。
- **低上下文 / 低延迟操控**：以纯 JSON 状态观测（小地图朝向、光流位移、RapidOCR `F` 提示、战斗 HUD 满能量判定、成就弹窗自动抓拍）取代高频高清截图，将单步响应压缩至毫秒级。
- **参考与致谢**：借鉴 [star-rail-collect-kit](https://github.com/adlsdztony/star-rail-collect-kit) 的文档约定与账本分离思想，以及 [hsr-currency-wars-agent](https://github.com/64673a/hsr-currency-wars-agent) 的 AI 视觉游玩星铁工具化思路。

> **🚀 新用户一句话上手（完整步骤见 [SETUP.md](SETUP.md)）**
>
> 以**管理员权限**打开任意 AI 编程工具（Antigravity / Claude Code / Cursor / Codex），直接发送：
> ```text
> 帮我克隆 github.com/RobertLou/hsr-achievement-agent，按 SETUP.md 自动配好环境并读取我的成就列表，带我清星铁成就。
> ```
> [AGENTS.md](AGENTS.md) 与 [CLAUDE.md](CLAUDE.md) 已内置冷启动门禁：首次运行会自动引导完成依赖安装、游戏路径探测、**个人未完成成就列表同步/导入**与视角标定，不会在未知进度时盲跑。

> **⚠️ 环境前提与免责声明**
> - **分辨率与窗口模式**：核心引擎已通过 `scripts/ui_coords.py` + `config/ui_layout.json` 自动适配 **任意 16:9 分辨率（1080p / 1440p / 4K）的全屏与窗口化模式**。
> - **系统权限与物理急停**：Windows 客户端（`StarRail.exe`）默认以管理员权限运行，操控脚本需在**管理员权限终端**下执行；内置精确前台窗口锁、16 项危险按钮硬拦截以及 **全局物理急停（按 `F12` 或鼠标甩至左上角 `(0,0)` 立即终止并释放所有按键）**。
> - **免责声明**：本项目坚持纯视觉识别 + 标准模拟输入（不读/不改游戏内存、不注入 DLL、不篡改协议），仅供 AI Agent 自动化工程、计算机视觉感知与个人学习研究参考；请遵守游戏用户协议，自行评估与承担本地键鼠模拟带来的相关风险。

---

## 核心特性

1. **2–5 秒 B 站 3 视频交叉攻略采集（`scripts/bili-guide.mjs`）**
   - 无需浏览器子代理、无需 `ffmpeg` / `yt-dlp`；通过 WBI 搜索 + 官方 `480×270` 雪碧图 + 前 15 条热评（含嵌套回复），2–5 秒生成 3 位独立 UP 主带时间戳的关键帧拼图。
2. **零冷启动 Python 实机控制与感知引擎（`scripts/nav_ctrl.py` + `scripts/observe.py`）**
   - Win32 硬件扫描码键鼠 + `SetProcessDPIAware()` + 精确前台窗口锁；支持 `turn_to:` 闭环转向、疾跑光流防卡墙、`walk_until_text:` / `click_text:` 本地 RapidOCR 刹车与点击、战斗 HUD 满大招判定及成就弹窗自动抓拍。
3. **通用助手 + 2D 冻结单步 + 本地闭环寻箱 + 专项状态机（`scripts/loop_runner.py` + `tools/` + `tasks/`）**
   - `tools/jump2d_step.py`：**实时 2D 跳跳乐转回合制**（`Esc` 解冻 → 毫秒按键 → 无遮挡抓帧叠网格 → 15ms 后重冻结），消除大模型思考延迟。
   - `tools/minimap_planner.py` + `tools/chest_hunter.py`：**（实验性）零离线地图资产的小地图局部 A\* 寻路与闭环 3D 寻箱器**（`M` 地图三视角全扫 + 大黑塔同层宝箱追踪 + 遇异层/门锁自动留图交回 LLM）。
   - **13 个**跨任务通用助手（全图传送 `teleport.py`、3D 机巧鸟 `bird_pilot.py`、支援猎手 `support_hunter.py`、选人扫描 `pick_cells.py`、模拟宇宙跑房 `su_room_runner.py`、局部视频高密抽帧 `bili_clip_frames.py` 等）+ **22 个**单成就/小游戏专项脚本。
4. **多模块攻略知识库 + 难度分级与实机验证 + SRE 自进化闭环**
   - `guides/` 按功能域模块化组织：`guides/achievement/` 采用 **「官方大类目录 + 一成就一 Markdown 卡片 + `L1–L4` 难度分级 + `verified` 实机验证态 + 关联脚本直链」** 结构；`guides/chests/` 按星球组织战利品与宝箱全收集路线（附 `index.json` 与 `scripts/validate_guides.py --rebuild-index` 自动校验和清单重建）。
   - `progress/` 默认 `.gitignore` 隔离个人账号数据；`AGENTS.md` 与 `docs/sre-principles.md` 内置「2-Strike 硬熔断、可观测性诊断与自我反思闭环」；GitHub Actions 自动守门校验所有社区 PR。

---

## 功能覆盖路线图（向星铁全功能演进）

| 游戏功能模块 | 当前状态 | 对应攻略库 / 核心脚本 |
| --- | :---: | --- |
| **全系列成就查漏补缺** | ✅ 主力成熟 | `guides/achievement/`（140 张卡片）· `sync_achievements.mjs` · `bili-guide.mjs` |
| **大世界宝箱 / 战利品全收集** | 🚧 持续共建中 | `guides/chests/`（六大星球目录 + `_overview.md`）· `chest_hunter.py` · `minimap_planner.py` |
| **模拟宇宙（黄金与机械 / 不可知域 / 蝗灾）** | ✅ 半自动可用 | `tools/su_room_runner.py` · `tools/su_ud_overwrite.py` |
| **高难小游戏 / 联动塔防 / 2D 跳跳乐** | ✅ 专项覆盖 | `tools/jump2d_step.py` · `tools/bird_pilot.py` · `tasks/bangboo_td.py` · `tasks/hanu_wars_auto.py` 等 |
| **日常委托 / 实训 / 授权自然体力托管** | ✅ 规则落地 | `progress/daily-plan.md`（模板见 `templates/daily-plan.md`，严守 0 动后备体力红线） |
| **多分辨率自适应 & 云·星穹铁道后端** | 📋 规划中 | 归一化坐标迁移 + 无头浏览器后端 |

---

## 目录结构

```text
hsr-achievement-agent/
├── README.md                    # 项目总览与快速入口
├── SETUP.md                     # 新用户首次初始化 SOP（依赖/配置/成就同步/视角标定）
├── AGENTS.md                    # AI Agent 工作总约定（冷启动门禁、安全红线、自进化闭环）
├── CLAUDE.md                    # Claude Code 等工具入口指针
├── requirements.txt             # Python 依赖（numpy / opencv-python / Pillow / rapidocr-onnxruntime）
├── config.example.json          # 本机路径配置示例（本地复制为 config.local.json，已 gitignore）
├── assets/templates/            # 脚本依赖的静态视觉模板（4 个）
├── docs/                        # 长期工程规范与经验沉淀（6 份）
│   ├── architecture.md          # 四层架构与三阶段跑图提速演进
│   ├── workflow.md              # 选批 → 3 视频核对 → 实机执行 → 验收同步 SOP
│   ├── control-manual.md        # Windows 操控手册与 2560×1440 坐标速查表
│   ├── subagent-executor-spec.md# 轻量执行子 Agent 分级预算与弹性收尾协议
│   ├── sre-principles.md        # SRE 运行准则（消除重复劳作 / 2-Strike 熔断 / 可观测性）
│   └── lessons-learned.md       # 按主题分组的实机踩坑与经验库
├── guides/                      # 多模块公共攻略知识库（无状态，持续向星铁全功能扩展）
│   ├── README.md                # 攻略库总入口（成就 / 宝箱等模块导航）
│   ├── achievement/             # 成就单卡片库（按官方大类分目录，140 条卡片）
│   │   ├── README.md            # 官方大类总览、难度分布、验证状态与脚本直链（自动生成）
│   │   ├── index.json           # 机器可读全量索引（自动生成）
│   │   ├── 404-众秘探奇/         # <成就ID>.md 单卡片 + _overview.md 通用规划
│   │   ├── 405-与你同行的回忆/
│   │   ├── 407-战意奔涌/
│   │   ├── 408-瞬息欢愉/
│   │   └── 409-果壳中的宇宙/
│   └── chests/                  # 各星球/地图宝箱与战利品全收集攻略库
│       ├── README.md            # 跨星球 4 步高速寻箱 SOP 与自动生成的全图清单
│       ├── index.json           # 机器可读宝箱地图索引（自动生成）
│       └── 01-空间站黑塔 ~ 06-二相乐园/  # 星球 _overview.md + <子地图名>.md
├── scripts/                     # 感知、控键、采集、同步与专项自动化（45 个脚本）
│   ├── README.md                # 全量脚本清单与用法详解
│   ├── nav_ctrl.py / observe.py / loop_runner.py / hsr_ctrl.ps1 / calibrate.ps1
│   ├── config_loader.py / bili-guide.mjs / crop-storyboard.py / sync_achievements.mjs / validate_guides.py
│   ├── tools/                   # 13 个底层与跨任务通用助手（含 chest_hunter / minimap_planner / teleport 等）
│   └── tasks/                   # 22 个单成就/小游戏专项自动化脚本
├── templates/                   # 空白复用模板（guide-card / chest-map-guide / status / daily-plan / session-log / retrospectives）
├── integrations/                # 外部社区开源工具集成说明卡（如三月七小助手日常/清体力 CLI 协同，MIT/GPL 进程级隔离）
├── progress/                    # 个人进度与会话日志（默认 gitignore，仅提交 README.md）
└── cache/                       # 运行期截图与 B 站缓存（默认 gitignore）
```

---

## 快速上手（3 步）

> 完整交互式步骤、米游社网页导出方式与故障排查请直接阅读 **[SETUP.md](SETUP.md)**。

1. **一键初始化与环境体检**（Windows 管理员终端，Python 3.10+ & Node.js 20+）：
   ```powershell
   .\setup.ps1
   # 随时单独复查环境或导出脱敏排障报告：
   python scripts/doctor.py --report
   ```
2. **（仅清成就需要，寻箱/模拟宇宙/日常可跳过直跑）导入个人成就并匹配 `guides/achievement/` 卡片**：
   ```powershell
   # 推荐免 Cookie：导入椰羊 / UIAF / 星穹工坊 / StarRailTracker 导出的 JSON
   node scripts/sync_achievements.mjs --from-json path\to\exported.json --init-status
   # 或使用米游社 Cookie 全量同步：
   node scripts/sync_achievements.mjs --cookie path\to\mys-cookie.txt --init-status
   ```
3. **标定视角后交给 AI 启动**（按 `profile.local.json` 自动适配角色盒）：
   ```powershell
   python scripts/nav_ctrl.py preflight
   .\scripts\calibrate.ps1
   ```
   日常接续直接发送：`请按 AGENTS.md 与 progress/status.md 接续今天的星铁成就清理工作。`

---

## 文档导航（按角色速查）

| 你是谁 / 想做什么 | 推荐直达文档 |
| --- | --- |
| 首次安装、同步个人成就并标定视角 | [SETUP.md](SETUP.md) |
| 查阅成就卡片库与地图宝箱全收集攻略 | [guides/README.md](guides/README.md) · [guides/achievement/README.md](guides/achievement/README.md) · [guides/chests/README.md](guides/chests/README.md) |
| 参与社区共建（提交成就 / 宝箱攻略或工具 PR） | [CONTRIBUTING.md](CONTRIBUTING.md) · [templates/chest-map-guide.md](templates/chest-map-guide.md) |
| 查阅全部自动化脚本与 CLI 参数 | [scripts/README.md](scripts/README.md) |
| 给 AI Agent 设定运行规范、红线与自进化闭环 | [AGENTS.md](AGENTS.md) · [docs/sre-principles.md](docs/sre-principles.md) |
| 了解系统分层、SOP、子 Agent 协议、坐标与踩坑 | [docs/architecture.md](docs/architecture.md) · [docs/workflow.md](docs/workflow.md) · [docs/control-manual.md](docs/control-manual.md) · [docs/lessons-learned.md](docs/lessons-learned.md) |
