# 标准作业流程（SOP）

每次启动一轮成就查漏补缺，按以下 5 步推进，并遵守 [AGENTS.md](../AGENTS.md) 中的安全护栏与自我反思进化闭环：

## Step 1：按地图选批（Batch Selection）
1. 读取 [progress/status.md](../progress/status.md) 确认当前主目标与优先级排序，并检查 [progress/daily-plan.md](../progress/daily-plan.md) 的启用/暂缓开关（启用时当日首次开工优先打卡，暂缓时直接跳过）；按需对照外部成就追踪器（`config.local.json` 的 `external_tracker_dir`）的未完成清单。
2. 优先挑选**同一张小地图或相邻区域内有 2 条以上未完成**的成就组成一个批次（每次 3–5 条），减少跨星球传送耗时。
3. 浏览 [scripts/README.md](../scripts/README.md)，确认该批次是否已有现成的通用助手（如 `scripts/tools/jump2d_step.py`、`support_hunter.py`、`pick_cells.py`、`su_room_runner.py`）或专项脚本（`scripts/tasks/`）。

## Step 2：B 站 3 视频交叉核对（Guide Verification）
1. 检查 `guides/<系列目录>/<成就ID>.md`（或 [guides/index.json](../guides/index.json)）是否已有已验证攻略卡片；已有则直接复用，不重复查攻略。
2. 对未建卡条目运行轻量采集脚本（2–5 秒完成，严禁派浏览器子代理手动刷视频）：
   ```powershell
   node scripts/bili-guide.mjs "<成就名>"
   ```
   如需解锁官方 AI 总结与字幕，在 `config.local.json` 中配置 `bili_cookie_file`（或传 `--cookie`）。
3. 并行查看 `cache/bili/<成就名>/` 下的 3 张雪碧图关键帧拼图与热评，交叉确认：
   - 精确大地图与楼层；
   - 精确传送锚点名称；
   - 锚点落地后的小地图罗盘方向与显眼地标；
   - 交互对象、必须选/不能选的对话分支与特殊前置条件。
4. 按 [templates/guide-card.md](../templates/guide-card.md) 将无状态单成就攻略卡片写入 `guides/<系列ID>-<官方系列名>/<成就ID>.md`（标注 `L1-简单`~`L4-特殊受限` 难度分级与 3 个 BV 来源，不写个人完成勾选），并运行 `python scripts/validate_guides.py --rebuild-index` 校验格式与同步索引。

## Step 3：执行前环境自检（Pre-flight Check）
1. 若游戏未运行，先用 `python scripts/nav_ctrl.py launch` 拉起客户端并进入大世界。
2. 运行 `python scripts/nav_ctrl.py preflight` 核验管理员权限与前台窗口锁，并用 `python scripts/observe.py --json` 确认当前处于安全探索界面。
3. 核对当前队伍角色与机制前提（如需要支援角色时使用 `scripts/tools/support_hunter.py`，编队防认错头像时使用 `scripts/tools/pick_cells.py`）。

## Step 4：分层实机执行与止损（Execution）
1. **主控与子 Agent 分层**：主 Agent 派发轻量执行子 Agent（`Model: "flash"`，遵循 [subagent-executor-spec.md](subagent-executor-spec.md) 的分级预算 + `+4` 步弹性收尾缓冲）执行单成就或紧邻 2–3 条成就，结束后只向主 Agent 回传简洁文字结果。
2. **纯 JSON 优先，非必要不看图**：优先使用 `nav_ctrl.py turn_to:<角度> "walk_until_text:<目标>|exclude:旁听,6000" --observe` 合并操控与状态读取；仅在岔路口、大地图或选项确认时用 `--save-observe` 看 `~45–55 KB` 紧凑图。
3. **长循环与小游戏下沉本地脚本**：长回合战斗/对话优先用 `scripts/loop_runner.py`，2D 平台跳跃用 `scripts/tools/jump2d_step.py`，重复刷取用 `scripts/tools/template_fsm.py` 编写轻量状态机。
4. **短棒接力与单点打穿**：子 Agent 连续 6 步无进展即安全停棒回报，由主 Agent 复盘根因或补查攻略帧后原地派新棒继续打穿同一目标直至验收，全程严守 [AGENTS.md §4](../AGENTS.md) 账号资产与 0 体力红线。

## Step 5：验收、记账与自我反思进化（Verification & Self-Evolution）
1. 以游戏内成就弹窗（`cache/observe/achievements/` 自动抓拍）、`open_achievements` 页面总数上升或外部追踪器增量同步作为验收证据。
2. 更新本地 `progress/sessions/YYYY-MM-DD.md`、`progress/status.md`（及按需同步外部追踪器）。
3. **触发自我反思闭环（详见 [AGENTS.md §6](../AGENTS.md)）**：
   - 新踩通用坑点 → 追加到 [docs/lessons-learned.md](lessons-learned.md)；
   - 攻略实机转正与脚本回贴 → 成就实机通关验收后，将对应 `guides/<系列目录>/<成就ID>.md` 改为 `verified: true`、回写实机纠偏点并附上关联脚本路径与启动命令（`### 关联自动化脚本与用法`），随后运行 `python scripts/validate_guides.py --rebuild-index`；
   - 新增或升级脚本 → 同步登记到 [scripts/README.md](../scripts/README.md)；
   - 深度节奏与策略复盘 → 追加到本地 `progress/retrospectives.md`。
