# 系统组织架构设计

本工具箱按**四层解耦架构**组织，把「知道缺什么」「知道怎么做」「怎么操作游戏」「记录做到哪」彻底拆开，避免长会话上下文膨胀、反复踩坑或个人数据耦合进公共攻略库。

```mermaid
flowchart TD
    L1["1. 数据与账本层 Data & Tracker (可选外部数据源)\nconfig.local.json -> external_tracker_dir\n全量成就对账 / 系列与版本归属 / 隐藏成就识别"]
    L2["2. 公共攻略知识层 Guide Verification\nguides/<系列目录>/<成就ID>.md + index.json + bili-guide.mjs + validate_guides.py\n输出: 无状态单成就卡片 (YAML难度分级/楼层/锚点/路线/选项/BV来源)"]
    L3["3. 低延迟感知与执行控制层 Control & Perception\nnav_ctrl.py + observe.py + loop_runner.py + tools/* + tasks/*\n纯JSON感知 / 光流防卡墙 / OCR刹车 / 2D冻结单步 / 前台窗口锁"]
    L4["4. 个人进度与交接层 Progress & Handover (gitignored)\nprogress/status.md + daily-plan.md + sessions/*.md\n记录个人进度 / 停点 / 证据 / 止损项"]

    L1 -->|"导出未完成清单"| L2
    L2 -->|"无状态已验证攻略卡片"| L3
    L3 -->|"极简文字汇报与验收结果"| L4
    L4 -->|"周期性回写同步"| L1
```

## 四层职责划分

### 1. 数据与账本层（可选外部数据源）
- **职责**：作为个人成就的单一真相源（Single Source of Truth），负责维护全量成就（含隐藏成就 `show_hide=true&need_all=true`）、系列/版本归属与历史快照 diff。
- **解耦方式**：通过本地忽略的 `config.local.json`（`external_tracker_dir`）关联，仓库本身不绑定任何特定网盘或本机目录。

### 2. 公共攻略知识层（`guides/`）
- **职责**：将互联网碎片攻略沉淀为「Agent 可直接照跑」的无状态结构化卡片。
- **核心约束**：
  - 按**星铁官方成就大类分文件夹 + 一成就一 Markdown 卡片（`guides/<系列ID>-<官方系列名>/<成就ID>.md`）**组织，并在 YAML frontmatter 中统一标注 4 级难度（`L1-简单`~`L4-特殊受限`）与自动化方式，便于按 ID 精准检索与社区多人零冲突共建。
  - 每条卡片通过 `node scripts/bili-guide.mjs "<成就名>"` 在 2–5 秒内拉取 **3 位不同 UP 主**的雪碧图关键帧与热评完成交叉验证，并通过 `python scripts/validate_guides.py --rebuild-index` 自动校验规范与同步 `guides/index.json` / `guides/README.md`。
  - **纯公共、无状态**：不夹杂个人完成勾选项、日期日志或账号隐私，个人完成态统一落在 `progress/`。

### 3. 低延迟感知与执行控制层（`scripts/` + `docs/control-manual.md`）
- **核心引擎**：
  - **`nav_ctrl.py` + `observe.py`**：Win32 硬件扫描码键鼠 + `SetProcessDPIAware()` + 精确前台窗口锁；以纯 JSON（朝向、光流位移、`F` 提示 OCR、战斗 HUD 满能量判定）替代频繁看图，仅在岔路口/菜单确认时输出 `~45–55 KB` 紧凑拼图。
  - **`loop_runner.py` + `scripts/tools/` & `scripts/tasks/`**：将跨星/跨层传送（`scripts/tools/teleport.py`）、高重复度战斗、对话、支援刷取、模拟宇宙跑房下沉为本地高速 OCR 状态机；通过 `scripts/tools/jump2d_step.py` 实现「Esc 冻结单步」攻克实时 2D 跳跳乐；通过 `scripts/config_loader.py` 统一加载本机路径与 Cookie 配置。
  - **`hsr_ctrl.ps1`**：纯 PowerShell 兜底后端。
- **主控 / 执行子 Agent 分层（[subagent-executor-spec.md](subagent-executor-spec.md)）**：
  - 主 Agent 只做排期、文档与验收，不堆积实时跑图截图；
  - 短生命周期轻量执行子 Agent 负责单个成就的实机跑图与交互（分级步数预算 + 临门一脚 `+4` 步弹性收尾缓冲），结束后仅回传简洁文字战报，释放图片上下文。

### 4. 个人进度与交接层（`progress/` + `docs/lessons-learned.md`）
- `progress/` 全部 `.gitignore`，本地记录每次会话的战果、停点、每日打卡与 ROI 排期；
- 通用工程踩坑统一沉淀到公开的 [lessons-learned.md](lessons-learned.md)。

## 演进路线

| 状态 | 建设项 | 解决的核心痛点 |
| --- | --- | --- |
| ✅ 已落地 | `bili-guide.mjs` + `crop-storyboard.py` | 3 视频交叉核对从近 2 小时压缩到 **2–5 秒**，零浏览器开销 |
| ✅ 已落地 | `nav_ctrl.py` + `observe.py` + `calibrate.ps1` | 零冷启动控键、双向视角标定、光流防卡墙、OCR `F` 提示过滤、战斗 HUD 零延迟感知与紧凑拼图 |
| ✅ 已落地 | `loop_runner.py` + `scripts/tools/*` + `scripts/tasks/*` + `config_loader.py` | 跨星/跨层自动传送（`teleport.py`）、本地 OCR 微状态机、高速支援搜寻、模拟宇宙半自动跑房、2D 实时跳跳乐转回合制单步、本机配置解耦 |
| ✅ 已落地 | `subagent-executor-spec.md` + `sre-principles.md` | 短生命周期轻量执行子 Agent + 弹性收尾缓冲 + 2-Strike 硬熔断与失败诊断快照，根治上下文膨胀与重复盲试 |
| 📋 规划中 | 多分辨率归一化坐标 & 云·星穹铁道无头浏览器后端 | 解除 `2560×1440` 分辨率绑定与本地全屏前台独占限制 |
