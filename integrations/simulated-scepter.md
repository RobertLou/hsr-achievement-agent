---
name: "模拟权杖（Simulated_Scepter）"
slug: "simulated-scepter"
repo: "https://github.com/syfoud/Simulated_Scepter"
homepage: "https://github.com/syfoud/Simulated_Scepter"
license: "AGPL-3.0"
platforms: ["windows"]
cli_entry: "uv run new_gui.py --start-task --engine:ironblood --file:insect.json"
requires_foreground: true
consumes_stamina: false
---

# 模拟权杖（Simulated_Scepter）集成说明卡

**模拟权杖（`syfoud/Simulated_Scepter`）** 是社区专门针对《崩坏：星穹铁道》**「模拟宇宙：寰宇蝗灾」极难耗时成就「铁血战士」（成就 ID `4092604`：使用「毁灭」命途通关并累计获得 40 场战斗胜利）** 打造的全自动图像识别挂机助手（由 `Auto_Simulated_Universe` 重构演化，纯 CV + ONNX/DirectML OCR，零 LLM Token 消耗）。

- **官方仓库**：<https://github.com/syfoud/Simulated_Scepter>
- **开源协议**：`AGPL-3.0`（通过独立进程启动本机已安装程序，本仓库不拷贝或二次分发其源码）
- **核心优势**：针对「铁血战士」极低概率 40 战场景提供智能择路、精准索敌与「提前轮回」（判断本局无法达成 40 战时自动重开），大幅降低人工长时间凹图的重复劳作。

---

## 1. 核心功能与本项目分工边界

| 能力领域 | 推荐执行方 | 说明 |
| --- | :---: | --- |
| **寰宇蝗灾「铁血战士」（`4092604`）长时间挂机凹 40 战** | **优先模拟权杖** | 专精智能择路、自动索敌与「提前轮回」重开，零 Token 成本 |
| **「弹指一挥」等长周期蝗灾节点图分析（测试中）** | **可配合模拟权杖** | 支持 Rust 采样加速节点图分析 |
| **货币战争图鉴自动收集（投资策略/环境/开局词缀）** | **模拟权杖或三月七小助手** | 独立货币战争图鉴模块；周常刷分也可交由 [march7th-assistant.md](march7th-assistant.md) |
| **常规大世界成就 / 地图寻箱 / 2D JUMP / 剧情与一次性解谜** | **本仓库 AI Agent** | 需 3 视频交叉验证与通用视觉推理，由 `guides/` + `nav_ctrl.py` 执行 |

---

## 2. 本机探测与安装引导

### 查找本机安装位置
1. 读取本仓库 `config.local.json` 中的 `integrations.simulated_scepter_dir`；
2. 若未填写，询问用户本地解压或克隆目录（**不要全盘扫描磁盘**）。

### 尚未安装时的官方指引
- **方式一（推荐打包版）**：前往 [GitHub Releases](https://github.com/syfoud/Simulated_Scepter/releases) 下载 `SimSce-v*.zip` 并解压。
- **方式二（源码部署）**：
  ```powershell
  git clone https://github.com/syfoud/Simulated_Scepter
  cd Simulated_Scepter
  uv sync
  uv run new_gui.py
  ```
- **硬性环境限制（踩坑预警）**：
  - **解压/存放目录路径严禁包含任何中文字符**；
  - 仅支持 **1920×1080** 游戏客户区（窗口化或全屏均可，渲染精度 ≥ `1.0`，游戏文本语言为简体中文）；
  - 建议 Windows 10 `2004+` / Windows 11，且具备 2GB 以上显存以运行 ONNX Runtime。

---

## 3. 启动前安全红线与游戏内准备

1. **前台窗口互斥**：启动期间严禁同时运行本仓库实机子 Agent（`nav_ctrl.py`）、三月七小助手或 `cwagent`。
2. **游戏内前置配置**：
   - 游戏设置中开启「**自动沿用战斗设置**」；
   - 提前将游戏分辨率切为 **1920×1080**（16:9，跑完后本仓库 `ui_coords.py` 也原生兼容 1080p，无需切回）；
   - 在「寰宇蝗灾 → 毁灭命途」中提前配好队伍：
     - **1 号位**：推荐能秒杀小怪或远程普攻的角色（如白厄、黄泉、银狼 LV.999 等）；
     - **2 号位**：推荐抓扑满/清怪效率高的角色（如托帕、银狼 LV.999 等）；
     - **其余位置**：推荐补秘技点或开局回血生存位（如丹恒·腾荒等）。
3. **禁止改动遗器与光锥**：配队仅限编队调整，严守 0 动装备红线；寰宇蝗灾为 **0 体力免费玩法**。
4. **首次校准**：若发现视角转角偏大/偏小导致迷路，先传送至「空间站·黑塔的办公室」，在 GUI 中点击「校准角度」完成校准；运行或校准期间**切勿拖动游戏窗口**。

---

## 4. 启动命令、急停与日志分析

### GUI 启动
打开程序后，在主界面直接点击 **「擢升铁血战士」** 运行；运行货币战争图鉴收集时先在「货币战争设置」勾选退出位面并保存，再点击「货币战争自动收集」。

### CLI 自动启动任务（适合 AI Agent 调度）
```powershell
# 启动 GUI 并在延迟 10 秒后自动运行 IronBlood 内核 + insect.json 脚本
uv run new_gui.py --start-task --engine:ironblood --file:insect.json --start-delay:10
```
> `--engine:`、`--file:`、`--start-delay:` 均为可选项（选项名需小写，默认内核 `IronBlood`、默认脚本 `core/any_fate/actions/insect.json`、默认延迟 5 秒）。

### 紧急停止与运行日志
- **紧急停止热键**：按下 **`End`** 键立即停止自动化（移动窗口前也必须先按 `End` 停止）。
- **本地 SQLite 日志**：运行记录保存在程序目录的 `user/backup/map_visits.db`、`node_log.db`、`emergency.db`，可用于排查卡点或统计访问频率。

---

## 5. 跑后交棒验收

1. 触发「铁血战士」解锁弹窗或用户按 `End` 停止程序后，确认进程已完全退出；
2. 如需同步成就进度，执行 `node scripts/sync_achievements.mjs` 刷新未完成清单；
3. 如需继续执行本仓库其他任务，先运行 `python scripts/observe.py --json` 确认游戏已回到干净大世界。
