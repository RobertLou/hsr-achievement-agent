# 系统架构与跑图演进设计

本工具箱按**四层解耦架构**组织，把「知道缺什么」「知道怎么做」「怎么操作游戏」「记录做到哪」彻底拆开，根治长会话上下文膨胀、反复踩坑与个人数据耦合进公共库三大痛点。

```mermaid
flowchart TD
    L1["1. 数据与账本层 Data & Tracker (本地私有)\nsync_achievements.mjs / config.local.json -> external_tracker_dir\n全量成就对账 (show_hide=true&need_all=true) / 难度分级匹配"]
    L2["2. 公共攻略知识层 Guide Verification\nguides/achievement/<系列目录>/<成就ID>.md + index.json + guides/chests/\n无状态结构化卡片 (成就YAML难度/验证态/脚本 + 各图宝箱路线)"]
    L3["3. 低延迟感知与执行控制层 Control & Perception\nnav_ctrl.py + observe.py + loop_runner.py + tools/* + tasks/*\n纯JSON感知 / 光流防卡墙 / OCR点击与刹车 / 2D冻结单步 / 前台窗口锁"]
    L4["4. 个人进度与交接层 Progress & Handover (gitignored)\nprogress/status.md + daily-plan.md + sessions/*.md + retrospectives.md\n记录个人进度 / 停点 / 验收证据 / 复盘"]

    L1 -->|"生成难度排序待清清单"| L2
    L2 -->|"无状态已验证单成就卡片"| L3
    L3 -->|"极简文字战报与验收结果"| L4
    L4 -->|"周期性回写同步与自进化"| L1
```

---

## 一、四层职责划分

### 1. 数据与账本层（本地私有）
- **职责**：作为个人成就的单一真相源（Single Source of Truth），维护全量成就（含隐藏成就）及未完成列表。
- **解耦方式**：通过 `scripts/sync_achievements.mjs` 同步或导入至本地 `.gitignore` 的 `progress/`，也可通过 `config.local.json` 的 `external_tracker_dir` 关联外部追踪器，仓库本身不绑定任何特定网盘或本机路径。

### 2. 公共攻略知识层（`guides/`）
- **职责**：将互联网碎片攻略沉淀为「Agent 可直接照跑」的无状态结构化卡片。
- **核心约束**：
  - **成就库（`guides/achievement/`）**：按星铁官方成就大类分文件夹 + 一成就一 Markdown 卡片（`guides/achievement/<系列ID>-<官方系列名>/<成就ID>.md`），YAML 统一标注 `difficulty`（`L1-简单`~`L4-特殊受限`）、`verified`（实机验证状态）与 `scripts`（关联自动化脚本）。
  - **宝箱库（`guides/chests/`）**：按星球与子地图组织战利品/宝箱全收集路线（`guides/chests/<星球目录>/<地图名>.md` + 星球 `_overview.md` + 自动生成的 `guides/chests/index.json`），便于平滑扩展至星铁全功能覆盖。
  - 通过 `node scripts/bili-guide.mjs "<关键词>"` 在 2–5 秒内拉取 **3 位不同 UP 主**的雪碧图关键帧与热评完成交叉验证；新增或修改卡片后运行 `python scripts/validate_guides.py --rebuild-index` 自动校验格式、断链与隐私并同步 `achievement/` 与 `chests/` 的索引和 README。

### 3. 低延迟感知与执行控制层（`scripts/`）
- **核心引擎**：`nav_ctrl.py` + `observe.py`（Win32 硬件扫描码键鼠、`SetProcessDPIAware()`、精确前台窗口锁、纯 JSON 感知与 `~45–55 KB` 紧凑拼图）；`hsr_ctrl.ps1` 仅作兜底。
- **工具下沉**：将跨星/跨层传送（`tools/teleport.py`）、3D 机巧鸟（`tools/bird_pilot.py`）、2D 冻结单步（`tools/jump2d_step.py`）、支援猎手（`tools/support_hunter.py`）、模拟宇宙跑房（`tools/su_room_runner.py`）与专项小游戏/战斗循环（`tasks/*`）全部下沉为本地高速脚本，详见 [scripts/README.md](../scripts/README.md)。
- **主控 / 子 Agent 分层**：主 Agent 只做排期、文档与验收；短生命周期轻量执行子 Agent（`Model: "flash"`，遵循 [subagent-executor-spec.md](subagent-executor-spec.md)）负责单成就实机执行，结束后仅回传简洁文字战报并释放截图上下文。

### 4. 个人进度与交接层（`progress/` + `docs/lessons-learned.md`）
- `progress/` 全部 `.gitignore`，本地记录每次会话战果、停点、每日打卡与复盘；
- 通用工程踩坑沉淀至公开的 [lessons-learned.md](lessons-learned.md)，攻略纠偏与实机转正回写至 `guides/`。

---

## 二、跑图性能瓶颈与三阶段演进

传统「单主对话 + 高清截图 + 外部脚本」模式下，跑图慢的根因 **95%+ 不在游戏移速**，而在：① 主对话堆积上百张高清截图导致请求体膨胀至 34+ MB、推理变慢且易断连；② PowerShell ~1.5 秒冷启动且无防卡墙与 `F` 提示过滤；③ 缺少地图级路径规划。

```mermaid
flowchart LR
    S1["阶段 1 (已落地)\n主控/flash子Agent分层 + /compact"]
    S2["阶段 2 (已落地)\nnav_ctrl.py + observe.py\n零冷启动 / 疾跑防卡墙 / OCR刹车"]
    S3["阶段 3 (规划中)\n大地图通行掩码 + 小地图定位 + A*寻路"]

    S1 --> S2 --> S3
```

| 阶段 / 建设项 | 状态 | 解决的核心痛点 |
| --- | :---: | --- |
| `bili-guide.mjs` + `crop-storyboard.py` | ✅ 已落地 | 3 视频交叉核对从近 2 小时压缩到 **2–5 秒**，零浏览器开销 |
| 阶段 1：主控 / `flash` 子 Agent 分层 + 弹性收尾缓冲 | ✅ 已落地 | 隔离实时跑图截图上下文，防止主对话膨胀与差 1 步冷启动交棒税 |
| 阶段 2：`nav_ctrl.py` + `observe.py` + `tools/*` + `tasks/*` | ✅ 已落地 | `<20ms` 零冷启动控键、光流防卡墙、OCR 过滤与点击、战斗 HUD 零延迟感知、2D 冻结单步、全图自动传送 |
| `validate_guides.py` + `sync_achievements.mjs` + GitHub CI | ✅ 已落地 | 140 张成就卡片 + 宝箱攻略自动校验、零隐私扫描、断链检查与索引同步 |
| 阶段 3（初版）：小地图局部 A\* 寻路 + 闭环寻箱（`minimap_planner.py` + `chest_hunter.py`） | 🧪 实验性 | 零离线地图资产，~37ms 提取当前平层可通行区域并绕墙直奔同层大黑塔宝箱，减少 LLM 走格子开销 |
| 阶段 3（进阶）：全图大地图锚点拓扑 + 多分辨率归一化坐标 & 云·星穹铁道后端 | 📋 规划中 | 解除 `2560×1440` 分辨率绑定与本地全屏前台独占限制 |
