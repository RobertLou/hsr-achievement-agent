# 标准作业流程（SOP）

每次启动一轮成就查漏补缺，按以下 5 步推进（规范与安全红线详见 [AGENTS.md](../AGENTS.md)）：

## Step 1：按难度与地图选批（Batch Selection）
1. 读取 [progress/status.md](../progress/status.md) 与 [progress/daily-plan.md](../progress/daily-plan.md)（仅启用时打卡），优先从 `progress/unfinished-matched.md` 中按 `L1-简单 → L4-特殊受限` 及同地图/同玩法就近成批（每次 3–5 条），减少跨星球传送耗时。
2. 查 [scripts/README.md](../scripts/README.md) 与目标卡片的 `scripts:` 字段，确认可直接复用的通用助手或专项脚本。

## Step 2：B 站 3 视频交叉核对（Guide Verification）
1. 检查 `guides/achievement/<系列目录>/<成就ID>.md`（或 [guides/achievement/index.json](../guides/achievement/index.json)）是否已有卡片；地图宝箱任务则查 [guides/chests/README.md](../guides/chests/README.md)；已有则直接复用。
2. 对未建卡条目运行轻量采集脚本（2–5 秒，严禁浏览器子代理手刷）：
   ```powershell
   node scripts/bili-guide.mjs "<成就名>"
   ```
3. 并行查看 `cache/bili/<成就名>/` 下 3 张拼图与前 15 条热评，交叉确认大地图、楼层、精确锚点名、地标方向与对话分支/前置旗标。
4. 按 [templates/guide-card.md](../templates/guide-card.md) 写入单成就卡片 `guides/achievement/<系列ID>-<官方系列名>/<成就ID>.md`（地图宝箱则按 [templates/chest-map-guide.md](../templates/chest-map-guide.md) 写入 `guides/chests/`），并运行 `python scripts/validate_guides.py --rebuild-index` 校验与同步索引。

## Step 3：执行前环境自检（Pre-flight Check）
1. 游戏未运行时，用 `python scripts/nav_ctrl.py launch` 直接拉起客户端进大世界。
2. 运行 `python scripts/nav_ctrl.py preflight` 校验管理员权限与前台窗口锁，并用 `python scripts/observe.py --json` 确认处于安全探索界面。
3. 需借支援角色时用 `scripts/tools/support_hunter.py`，编队防认错头像时用 `scripts/tools/pick_cells.py`。

## Step 4：分层实机执行与止损（Execution）
1. **单线派发轻量执行子 Agent + 10 分钟巡检**：同一时刻仅保留 1 个 `flash` 子 Agent（严格按 [subagent-executor-spec.md](subagent-executor-spec.md) 的分级步数预算 + `+4` 步弹性收尾协议执行）；派发后主 Agent 同步挂 **10 分钟巡检看门狗**（提前结束自动取消，到点仍在跑则巡检简报、卡死/超预算则强制催停交棒），结束后仅回传简洁文字战报。
2. **工具下沉**：跨图传送用 `tools/teleport.py`、2D 跳跃用 `tools/jump2d_step.py`、3D 机巧鸟用 `tools/bird_pilot.py`、模拟宇宙跑房用 `tools/su_room_runner.py`、长回合战斗/对话用 `loop_runner.py` 或专项 `tasks/*` 脚本。
3. **2-Strike 硬熔断**：同一卡点连续 2 棒无进展立刻停棒进入 RCA（补查视频帧 / 诊断图 / 离线复现），修完根因再原地接力打穿。

## Step 5：验收、记账与自进化闭环（Verification & Self-Evolution）
1. 以成就弹窗（`cache/observe/achievements/` 自动抓拍）、`open_achievements` 总数上升或米游社增量同步验收。
2. 更新本地 `progress/sessions/YYYY-MM-DD.md` 与 `progress/status.md`（按需同步外部追踪器）。
3. 执行 [AGENTS.md §6](../AGENTS.md) 反思闭环：
   - 通用技术/机制坑 → 按主题追加至 [lessons-learned.md](lessons-learned.md)；
   - 实机通关成就 → 卡片转正 `verified: true`、回写避坑与关联脚本（`### 关联自动化脚本与用法`），再跑 `python scripts/validate_guides.py --rebuild-index`；
   - 新增/升级脚本 → 同步登记到 [scripts/README.md](../scripts/README.md)；
   - 深度节奏复盘 → 追加至本地 `progress/retrospectives.md`。
