# SRE 工程运行准则（HSR Achievement Agent）

本文件将 **Site Reliability Engineering（SRE）** 核心方法论落地到本项目的日常自动化跑图、工具开发与故障处置中。

## 1. 消除重复性劳作（Eliminating Toil）
- **Toil 识别信号**：任何人工/子 Agent 重复性的机械操作（手动开地图点锚点、反复切楼层、重复翻背包/翻子图、长回合手动按大招、重复 2D 跳跳乐），只要在实机任务中**重复出现 ≥ 2 次或单次失败烧掉 ≥ 1 棒预算**，必须定性为 Toil 并立项工具化消除。
- **工程优先**：宁可花 2 分钟把 `teleport.py` / `jump2d_step.py` / `loop_runner.py` 改稳，也不允许用 3–5 棒子 Agent 硬扛重复试错。

## 2. 误差预算与 2-Strike 硬熔断（Error Budget & Circuit Breaker）
- **单棒预算**：单个 `flash` 子 Agent 严守 `docs/subagent-executor-spec.md` 的分级步数上限。
- **跨棒 2-Strike 硬熔断**：同一个子环节（例如「找某锚点」「过某 2D 障碍」「触发某 NPC」）连续 **2 棒**未能推进，**强制触发熔断**：
  1. 严禁立刻派第 3 棒做同质化盲试；
  2. 立即切入 **RCA（根因分析）模式**：查原攻略视频帧 / 查本地诊断快照 / 用脚本离线复现；
  3. 明确根因并落盘修复（纠偏攻略参数、升级工具、或精准标定坐标）后，才允许解除熔断派发下一棒。

## 3. 可观测性先行（Observability First & Low MTTR）
- **结构化指标**：所有核心工具输出统一 JSON（含 `ok`、`error`、精确坐标、匹配分、耗时 `elapsed_s`），禁止靠模糊自然语言猜原因。
- **失败必留现场诊断快照（Debug Artifact）**：视觉/控制脚本失败时自动落盘轻量诊断图（如 `teleport.py` 自动保存 `cache/observe/teleport_debug.jpg`，标出检测 ROI、候选点绿/蓝圈与评分），将定位排障的 **MTTR** 从数十分钟压到秒级。
- **单一事实源（Single Source of Truth）**：严禁凭二手记忆或未经证实的 UI 数字（如把掌机顶部紫色三角误当尘灵计数）做决策；一切进度以官方原面板/NPC 明确提示/外部账本为准。

## 4. 金丝雀验证与离线回归（Canary & Pre-Flight Verification）
- **先冒烟，再上线**：任何核心脚本（`nav_ctrl.py`、`observe.py`、`teleport.py`、`jump2d_step.py`）修改后，必须先通过 `py_compile` + 离线单元测试 / `--offline-image` 真实截图金丝雀验证（确认检测框、OCR 与状态机无低级属性/阈值 Bug），才允许下发给实机子 Agent 使用。
- **安全护栏不可绕过**：管理员权限校验、精确前台窗口锁（`ERR:NOT_FOREGROUND`）、0 领取成就星琼、0 消耗后备开拓力/燃料、0 改动装备作为不可协商的 **SLO 安全红线**。

## 5. 无指责事后复盘（Blameless Postmortem → Action Items）
- 每次触发熔断或暴露系统性瓶颈后，必须产出可落地的 **Action Item**（修代码、加回归用例、纠偏并转正 `guides/achievement/<系列目录>/<成就ID>.md` 后运行 `python scripts/validate_guides.py --rebuild-index`、沉淀 `docs/lessons-learned.md`），确保同一类故障在全项目生命周期内只发生一次。
