# 外部开源生态工具集成指南（`integrations/`）

本目录收录**可与本仓库互补协作的社区开源工具说明卡（`*.md`）**，让 AI 助手能够按标准化流程完成「本地探测 → 官方安装引导 → 安全红线核对 → CLI 调度 → 跑后交棒验收」，无需在本仓库内重复造轮子或拷贝任何第三方源码。

---

## 一、定位分工：什么时候交给外部工具，什么时候由本仓库执行？

| 任务类型 | 推荐执行方 | 原因 |
| --- | --- | --- |
| **每日实训 / 清体力 / 委托 / 差分与模拟宇宙周常 / 混沌·虚构·末日 / 锄大地 / 兑换码** | **外部规则型开源工具**（如三月七小助手） | 流程固定、高频重复，规则引擎零 Token 消耗、极高稳定性 |
| **货币战争高难冲分 / 灵活临场转阵 / 半路接手对局** | **外部 LLM 专项 MCP 工具**（如 `cwagent`） | 针对棋盘局势实时决策，支持跨机远程下棋与自动续行 |
| **寰宇蝗灾极难长周期凹图成就（如「铁血战士」40 战）** | **外部专项挂机工具**（如模拟权杖 `Simulated_Scepter`） | 专精智能择路、精准索敌与提前轮回重开，零 Token 长时间挂机 |
| **隐藏成就查漏 / 新版本地图寻箱 / 2D JUMP 机关 / 一次性解谜与活动小游戏 / 任务总编排** | **本仓库 AI Agent**（`guides/` + `nav_ctrl.py` + `chest_hunter.py` 等） | 高度非标、需 3 视频交叉核对与视觉推理，AI 优势区间 |
| **成就进度导入 / 角色面板同步** | **第三方标准数据导出 + 本仓库 `sync_achievements.mjs`** | 免手录、零 Cookie 门槛 |
| **战前行动值排轴 / 配速与伤害试算（高难 0T / 复杂战斗成就）** | **外部排轴推演工具**（如绯绯狐工具箱 `feifeifox.com`） | 战前精确推演出手顺序与斩杀线，再交由本仓库落地实机操作 |

---

## 二、协议隔离与安全铁律（所有外部工具必须遵守）

1. **进程级松耦合，严禁拷入第三方源码**：本仓库为 **MIT** 协议，许多星铁社区工具为 **GPL-3.0**。本仓库只保留原生编写的接入说明文档与 CLI 调度方式，绝不包含或二次分发第三方代码与二进制文件。
2. **仅限官方源 + 安装前征得用户确认**：若本机尚未安装某工具，AI 只能提供卡片中登记的**官方 GitHub / 官网发布页**并说明用途，**严禁静默下载不明来源可执行文件或自动关闭安全软件**。
3. **前台窗口互斥锁**：外部桌面自动化工具与本仓库 `scripts/nav_ctrl.py` 都会占用 `StarRail.exe` 窗口与键鼠。**同一时刻绝不可并发运行**；调度外部工具前须确保无实机执行子 Agent 在线，外部工具退出后再用 `python scripts/observe.py --json` 核验游戏已干净回到大世界。
4. **账号资产与体力红线分级授权**：
   - 本仓库默认执行 **0 消耗体力、0 动用燃料/后备开拓力、0 领取成就星琼、0 改动装备** 红线。
   - 若外部工具任务涉及消耗每日自然恢复开拓力或领取日常实训奖励（如 `daily`、`power`、`routine`），**必须由用户当次明确指令授权**，且启动前须核对外部工具配置未开启「使用燃料/星琼换体力」「自动分解遗器」等高危开关。

---

## 三、已收录外部工具清单

| 工具名称 | 开源仓库 | 协议 | 核心互补能力 | 是否消耗体力 | 工具卡片 |
| --- | --- | :---: | --- | :---: | --- |
| **三月七小助手（March7thAssistant / M7A）** | [moesnow/March7thAssistant](https://github.com/moesnow/March7thAssistant) | GPL-3.0 | 每日实训、清体力、日常委托、差分/模拟宇宙、货币战争（规则机挂机）、混沌/虚构/末日、锄大地、兑换码、角色面板导出 | 按任务而定（需显式授权） | [march7th-assistant.md](march7th-assistant.md) |
| **货币战争 Agent（cwagent）** | [64673a/hsr-currency-wars-agent](https://github.com/64673a/hsr-currency-wars-agent) | GPL-3.0 | 基于 MCP 的 LLM 货币战争自主游玩、高难冲分（如 A8-1）、临场转阵与跨机远程接手 | 否（0 体力免费玩法） | [cwagent.md](cwagent.md) |
| **模拟权杖（Simulated_Scepter）** | [syfoud/Simulated_Scepter](https://github.com/syfoud/Simulated_Scepter) | AGPL-3.0 | 专攻寰宇蝗灾极难成就「铁血战士」（40 战自动择路与提前轮回）、弹指一挥、货币战争图鉴自动收集 | 否（0 体力免费玩法） | [simulated-scepter.md](simulated-scepter.md) |
| **绯绯狐工具箱（FeifeiFox Toolbox）** | [Ca5tor1ce-vesna/feifeifox-toolbox](https://github.com/Ca5tor1ce-vesna/feifeifox-toolbox) | 免费闭源（Release 仓） | 战前手动/自动排轴、行动值配速推演、角色配装伤害试算与一图流分享（无 CLI，不控游戏窗口） | 否（离线/网页推演） | [feifeifox-toolbox.md](feifeifox-toolbox.md) |

---

## 四、社区共建新工具卡片

欢迎为其他星铁社区开源工具（如 StarRailCopilot、StarRail-OneDragon、UIAF 导出器等）补充工具卡：
1. 复制 [_template.md](_template.md) 并在本目录新建 `<tool-slug>.md`；
2. 仅引用官方开源仓库与发布页，**严禁包含任何本机绝对路径、UID、账号或镜像私链**；
3. 更新本页「已收录外部工具清单」表格后运行 `python scripts/validate_guides.py` 校验通过再提 PR。
