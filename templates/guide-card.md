---
id: "<7位成就ID，如 4053035>"
title: "<官方成就名>"
series: "<官方系列名，如 与你同行的回忆>"
series_id: "<3位系列前缀，如 405>"
difficulty: "L1-简单" # 可选: L1-简单 | L2-中等 | L3-困难 | L4-特殊受限
verified: false # true 表示已实机验证通关，false 表示仅视频核对/待实机验证
hidden: false # true 表示隐藏成就，false 表示公开成就
automation: "nav" # 可选: nav | combat | script | hybrid | manual
scripts: [] # 可选：关联脚本相对路径，如 ["scripts/tools/support_hunter.py"]
bvids: [] # 建议至少 3 个交叉核对的 B 站 BV 号，如 ["BV1...", "BV1...", "BV1..."]
---

# <官方成就名>（`<7位成就ID>`）

- **系列**：<官方系列名> · 公开 / 🔒 隐藏
- **难度分级**：`L1-简单`
- **验证状态**：🟡 视频核对 · 待实机验证
- **自动化方式**：`nav`
- **官方描述**：<游戏内成就描述原文>

---

- **核对状态**：🟡 已核对（3 视频交叉验证）
- **交叉核对的 B 站视频（3 个）**：
  1. <标题>（UP: <作者>）— https://www.bilibili.com/video/<BV1>/
  2. <标题>（UP: <作者>）— https://www.bilibili.com/video/<BV2>/
  3. <标题>（UP: <作者>）— https://www.bilibili.com/video/<BV3>/

### 精确位置与路线
- **地图与楼层**：<星球> · <小地图> <楼层>
- **传送锚点**：<精确锚点名>
- **路线与地标**：
  1. <从锚点出发的小地图方向 + 显眼视觉地标>
  2. <最终站位参照物>

### 精确交互与解锁条件
1. <交互对象与按键>
2. <关键对话分支 / 前置条件 / 配队或角色要求>
3. <解锁判定时机与常见避坑点>

<!-- 若本成就使用了 scripts/tools/ 或 scripts/tasks/ 脚本，请同时在 YAML scripts 中登记，并在文末追加：
### 关联自动化脚本与用法

> 以下脚本已参与本成就实机验证通关，可直接复用（Windows 管理员终端 + 游戏前台 `2560×1440`）。

- **[scripts/tasks/<脚本名>.py](../../../scripts/tasks/<脚本名>.py)**：<一句话功能说明>
  ```powershell
  python scripts/tasks/<脚本名>.py --参数 ...
  ```
-->

<!--
保存位置：guides/achievement/<series_id>-<官方系列名>/<成就ID>.md
保存后请运行：python scripts/validate_guides.py --rebuild-index
严禁写入个人 UID、昵称、本机路径、日期日志或个人完成勾选（✅ 已完成）。
-->
