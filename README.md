# HSR Achievement Agent（星穹铁道成就自动查漏与执行工具箱）

面向 AI Agent 的《崩坏：星穹铁道》成就查漏补缺、攻略交叉核对与 Windows 实机自动执行框架。

设计理念融合：
- **四层解耦架构**：将「账号追踪（本地忽略）」「B 站 3 视频交叉验证攻略库（公共共享）」「低延迟视觉感知与 Win32 控制引擎」「主控 / 短生命周期子 Agent 执行协议」彻底分层。
- **低上下文 / 低延迟实机操控**：以纯 JSON 状态观测（小地图朝向、光流位移、RapidOCR `F` 提示、战斗 HUD 满能量判定、成就弹窗两段检测）取代高频高清截图，将单步开销压缩至毫秒级，并将长任务拆给轻量执行子 Agent。
- **参考与致谢**：借鉴 [star-rail-collect-kit](https://github.com/adlsdztony/star-rail-collect-kit) 的文档约定、模板与个人账本分离思想，以及 [hsr-currency-wars-agent](https://github.com/64673a/hsr-currency-wars-agent) 的 AI 视觉游玩星铁工具化思路。

> **🚀 新用户一句话上手（完整流程见 [SETUP.md](SETUP.md)）**
>
> 以**管理员权限**打开任意 AI 编程工具（Antigravity / Claude Code / Cursor / Codex），直接发送：
> ```text
> 帮我克隆 github.com/RobertLou/hsr-achievement-agent，按 SETUP.md 自动配好环境并读取我的成就列表，带我清星铁成就。
> ```
> `AGENTS.md` 与 `CLAUDE.md` 已内置冷启动门禁：首次运行会自动引导完成依赖安装、游戏路径探测、**个人未完成成就列表同步/导入**与视角标定，不会在未知进度时盲跑。

> **⚠️ 环境前提与免责声明**
> - **默认分辨率**：视觉模板与固定 UI 坐标主要基于 **`2560 × 1440` (16:9)** 标定（`observe.py` 已内置部分按比例缩放，但 `scripts/f_template.json`、`nav_ctrl.py` 及部分 `scripts/tools/`、`scripts/tasks/` 依赖 1440p 坐标，其他分辨率需自行调整或重新标定）。
> - **系统权限**：Windows 本地客户端（`StarRail.exe`）默认以管理员权限运行，操控脚本需在**管理员权限终端**下执行，且内置前台窗口锁（非游戏前台立即中止，绝不误操作桌面）。
> - **免责声明**：本项目仅供 AI Agent 自动化工程、计算机视觉感知与个人学习研究参考；请遵守游戏用户协议，自行评估与承担本地键鼠模拟带来的相关风险。

---

## 核心特性

1. **2–5 秒 B 站 3 视频交叉攻略采集（`scripts/bili-guide.mjs`）**
   - 无需浏览器子代理、无需 `ffmpeg` / `yt-dlp`；通过 WBI 搜索 + `/x/player/videoshot` 官方 `480×270` 雪碧图 + 置顶/热评，2–5 秒生成 3 位独立 UP 主带时间戳的关键帧拼图，快速核对楼层、锚点、路线与对话分支。
2. **零冷启动 Python 实机控制引擎（`scripts/nav_ctrl.py` + `scripts/observe.py`）**
   - Win32 硬件扫描码键鼠 + `SetProcessDPIAware()` + 前台窗口保护锁。
   - 支持 `turn_to:<角度>` 闭环转向、默认疾跑 + 小地图光流卡墙自救、`walk_until_text:<目标>|exclude:旁听` OCR 刹车、战斗 HUD 零延迟感知（含 100% 大招外环判定）与成就弹窗自动抓拍。
3. **OCR 微状态机与 2D 冻结单步器（`scripts/loop_runner.py` + `scripts/tools/` + `scripts/tasks/`）**
   - `loop_runner.py` / `scripts/tools/template_fsm.py`：本地高速跑完长回合战斗、长对话与重复刷取循环。
   - `scripts/tools/jump2d_step.py`：**实时 2D 平台跳跃转回合制**——`Esc` 解冻 → 毫秒按键 → 无遮挡抓帧叠加坐标网格 → 15ms 后立刻 `Esc` 冻结重力与怪物，消除大模型思考延迟。
   - 通用助手与专项任务：跨星/跨层一键传送引擎（`scripts/tools/teleport.py`）、3D 机巧鸟飞控（`scripts/tools/bird_pilot.py`）、支援列表高速猎手（`scripts/tools/support_hunter.py`）、编队逐格 OCR 扫描（`scripts/tools/pick_cells.py`）、模拟宇宙自动跑房（`scripts/tools/su_room_runner.py`）以及 `scripts/tasks/` 下的 21 个专项成就脚本。
4. **公共攻略库与个人账本分离 + 难度分级与实机验证 + SRE 工程准则与自我反思进化闭环**
   - `guides/` 采用 **「星铁官方大类分文件夹 + 一成就一 Markdown 卡片 + 4 级难度标注（`L1-简单`~`L4-特殊受限`）+ 实机验证状态（`verified`）+ 自动化脚本直链」** 结构，完全无状态，附 `guides/index.json` 与 `scripts/validate_guides.py --rebuild-index` 自动校验与索引重建，方便 AI 按 ID 精准检索与社区零冲突共建。
   - `progress/` 存放个人账号进度、每日打卡、会话日志与复盘，默认 `.gitignore`，方便边清成就边随时同步代码。
   - `AGENTS.md` 与 `docs/sre-principles.md` 内置「2-Strike 硬熔断、可观测性诊断、自我反思与持续进化闭环」，自动沉淀新坑到 `docs/lessons-learned.md`、纠偏 `guides/`、登记新脚本到 `scripts/README.md`。

---

## 目录结构

```text
hsr-achievement-agent/
├── README.md                    # 项目总览与快速上手
├── SETUP.md                     # 新用户首次初始化 SOP（含个人成就列表读取与攻略匹配）
├── AGENTS.md                    # AI Agent 工作总约定（冷启动门禁、安全护栏、核对与自进化）
├── CLAUDE.md                    # Claude Code 等工具入口指针（指向 AGENTS.md 与 SETUP.md）
├── requirements.txt             # Python 依赖（numpy / opencv-python / Pillow / rapidocr-onnxruntime）
├── config.example.json          # 本机路径配置示例（复制为 config.local.json，已 gitignore）
├── assets/
│   └── templates/               # 脚本依赖的静态视觉模板
├── docs/                        # 长期规范与经验沉淀
│   ├── architecture.md          # 四层系统架构与演进说明
│   ├── workflow.md              # 选批 → B站3视频核对 → 实机执行 → 验收同步 SOP
│   ├── control-manual.md        # Windows 本地客户端操控手册与坐标标定
│   ├── navigation-speedup-plan.md # 跑图提速与低上下文优化方案
│   ├── subagent-executor-spec.md  # 轻量执行子 Agent 分级预算与弹性收尾协议
│   ├── sre-principles.md        # SRE 运行准则（消除重复劳作 / 2-Strike 熔断 / 可观测性 / 金丝雀回归）
│   └── lessons-learned.md       # 实测踩坑与经验库
├── guides/                      # 按官方成就大类分目录的无状态单成就卡片库（132 条卡片，含 L1–L4 难度分级）
│   ├── README.md                # 官方大类总览与难度分布索引（自动生成）
│   ├── index.json               # 机器可读全量成就卡片索引（自动生成）
│   ├── 404-众秘探奇/             # <成就ID>.md 单卡片 + _overview.md 通用规划
│   ├── 405-与你同行的回忆/
│   ├── 407-战意奔涌/
│   ├── 408-瞬息欢愉/
│   └── 409-果壳中的宇宙/
├── scripts/                     # 感知、控键、B 站采集与专项自动化脚本
│   ├── README.md                # 脚本清单与用法详解（100% 全量收录）
│   ├── config_loader.py         # 本地配置读取器（优先环境变量 / config.local.json）
│   ├── calibration.example.json # 视角转向标定示例（本地生成 scripts/calibration.json）
│   ├── nav_ctrl.py              # 首选：Python 零冷启动控键 + launch 拉起游戏 + 防卡墙 + OCR 刹车
│   ├── observe.py               # 轻量视觉感知（朝向 / 位移 / F 提示 OCR / 战斗 HUD / 成就弹窗）
│   ├── loop_runner.py           # 战斗/对话/OCR 微状态机通用循环框架
│   ├── hsr_ctrl.ps1             # 兜底：PowerShell Win32 键鼠控制
│   ├── calibrate.ps1            # 实机视角灵敏度一键标定
│   ├── bili-guide.mjs           # B 站 3 视频关键帧拼图与热评轻量采集（自动读取本地 Cookie 配置）
│   ├── sync_achievements.mjs    # 米游社全量成就拉取 / 第三方 JSON 导入 + guides/ 难度分级匹配
│   ├── validate_guides.py       # 攻略卡片 YAML/目录/隐私规范校验与 index.json/README.md 自动重建
│   ├── crop-storyboard.py       # 雪碧图去黑边采样拼图工具
│   ├── tools/                   # 9 个底层与跨任务通用助手（传送/截屏/FSM模板/2D冻结/机巧鸟/支援猎手/选人/跑房）
│   └── tasks/                   # 21 个单成就/小游戏专项自动化脚本
├── templates/                   # 空白复用模板（guide-card / session-log / status / daily-plan / retrospectives）
├── progress/                    # 个人进度与会话日志（默认 gitignore，仅提交 README.md）
└── cache/                       # 运行期截图与 B 站缓存（默认 gitignore）
```

---

## 快速上手

### 1. 安装依赖
- **Python 3.10+**（Windows）：
  ```powershell
  pip install -r requirements.txt
  ```
- **Node.js 20+**（用于 `scripts/bili-guide.mjs`，零 npm 依赖，使用原生 `fetch`）。

### 2. 初始化本机配置与个人进度目录
```powershell
Copy-Item config.example.json config.local.json
Copy-Item templates\status.md progress\status.md
Copy-Item templates\daily-plan.md progress\daily-plan.md
Copy-Item templates\retrospectives.md progress\retrospectives.md
New-Item -ItemType Directory -Path progress\sessions -Force | Out-Null
```
编辑 `config.local.json`，填入你本机的 `StarRail.exe` 路径与（可选）外部成就追踪器目录。

### 3. 读取你的个人成就列表（关键步骤，详见 [SETUP.md](SETUP.md)）
将个人尚未完成的成就导入本地 `progress/`（已 `.gitignore`），并自动匹配仓库 `guides/` 已有攻略：
```powershell
# 方式 A：通过米游社网页 Cookie 拉取全量成就（含隐藏成就 show_hide=true&need_all=true）
node scripts/sync_achievements.mjs --cookie path\to\mys-cookie.txt --init-status

# 方式 B：导入米游社页内导出或第三方工具导出的成就 JSON
node scripts/sync_achievements.mjs --from-json path\to\exported.json --init-status
```
产物写入本地 `progress/achievements.json` 与 `progress/unfinished-matched.md`（若不想导入，也可直接告知 AI 想清的地图或成就名试跑）。

### 4. 实机视角标定与环境预检
在**管理员权限 PowerShell** 中，切回《崩坏：星穹铁道》探索画面后运行：
```powershell
# 校验本地配置与游戏客户端路径
python scripts/config_loader.py

# 预检管理员权限与前台窗口锁（如未启动游戏可先运行 python scripts/nav_ctrl.py launch）
python scripts/nav_ctrl.py preflight

# 一键标定视角旋转像素比（生成本地 scripts/calibration.json）
.\scripts\calibrate.ps1

# 零图片纯 JSON 状态观测测试
python scripts/observe.py --json
```

### 5. 快速采集一条新成就的 B 站 3 视频攻略
```powershell
node scripts/bili-guide.mjs "好大的气球"
```
输出位于 `cache/bili/<成就名>/summary.md` 与 `1_<bvid>.jpg` ~ `3_<bvid>.jpg`。

### 6. 交给 AI Agent 启动（日常接续提示词）
> 请按 `AGENTS.md` 与 `progress/status.md` 接续今天的星铁成就清理工作，按队列优先从 `guides/` 中挑选同地图成就分批执行。
