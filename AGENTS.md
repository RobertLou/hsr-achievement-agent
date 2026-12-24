# Agent 工作总约定（HSR Achievement Agent）

本文件定义任何 AI 助手接手本工作区时必须遵守的硬性规范。

## 1. 开工前必读

0. **新用户冷启动门禁（Gate 0 · 首次使用必走）**：开工前先检查 `config.local.json`、`scripts/calibration.json` 与 `progress/status.md`。只要任意一项缺失，或 `progress/status.md` 仍包含 `<你的UID>` / `<已完成>` 占位符、尚未读取该用户的个人成就列表，**严禁直接进游戏跑图**！必须先严格按 [SETUP.md](SETUP.md) 引导完成环境配置、**读取用户的真实未完成成就列表**（支持米游社同步 / 第三方 JSON 导入 / 现场指定）并落盘至 `progress/status.md` 后再正式开工。
1. 读取 [progress/status.md](progress/status.md) 了解当前成就总数、停点、**当前单点主目标与优先级排序**，严格按看板既定优先级推进（如优先非模拟宇宙或指定单点目标）。
2. **每日计划按状态开关执行**：读取 [progress/daily-plan.md](progress/daily-plan.md)。当其顶部状态为**「启用」**时，每天首次开工优先逐项执行当日（按本地日历日）尚未打卡的 Daily 项目并回写「最后执行日期」；若顶部状态为**「暂缓」**，直接跳过并转入主目标队列，直至用户明确通知恢复。
3. 读取 [docs/control-manual.md](docs/control-manual.md)、[docs/lessons-learned.md](docs/lessons-learned.md)、[docs/sre-principles.md](docs/sre-principles.md) 与 [scripts/README.md](scripts/README.md)，避免重复踩已知的输入/DPI/视野坑，遵守 2-Strike 硬熔断与可观测性准则，并优先复用现成的通用助手（如 `scripts/tools/` 下的 `teleport.py`、`jump2d_step.py`、`support_hunter.py`、`pick_cells.py`、`su_room_runner.py`），绝不重复造轮子。
4. 核对目标成就在 `guides/<系列目录>/<成就ID>.md`（或机器可读索引 [guides/index.json](guides/index.json)）中是否已有**已验证攻略卡片**；若已有，直接按卡片与标注的难度分级（`L1-简单` → `L4-特殊受限`）执行，不重复查攻略。

## 2. 攻略核对铁律（3 视频交叉验证）

- **先核对、再跑图**：执行任何未建卡的成就前，必须对照 **3 个不同的 B 站攻略视频**，交叉确认以下 4 项完全无矛盾后，先按 [templates/guide-card.md](templates/guide-card.md) 写入单成就卡片 `guides/<系列ID>-<官方系列名>/<成就ID>.md`（必填 YAML frontmatter 含难度分级 `L1-简单`~`L4-特殊受限`），并运行 `python scripts/validate_guides.py --rebuild-index` 校验与同步索引后再进游戏：
  1. 精确大地图 + 楼层（如 `禁闭舱段 2层`）；
  2. 精确传送锚点名称（如 `药物制备间`）；
  3. 从锚点出发的小地图方向 + 显眼地标路线；
  4. 交互对象、准确对话选项及特殊前提（如体型、切歌、刷新机制）。
- **强制使用轻量采集脚本**：严禁让浏览器子代理手动开网页拖进度条刷多个 B 站视频（实测耗时近 2 小时）。统一先运行：
  ```powershell
  node scripts/bili-guide.mjs "<成就名>"
  ```
  在 2–5 秒内自动拉取 3 位不同 UP 主的简介、热评与带时间戳的 `480×270` 关键帧拼图（输出到 `cache/bili/<成就名>/`），再用 `read_file` 并行看 3 张拼图完成交叉核对。

## 3. 架构分工与低截图铁律（防上下文膨胀与断连）

> 历史教训：主对话直接堆叠 100+ 张高清截图会让单次 API 请求体膨胀至 **34+ MB**，既拖慢推理至 2–3 分钟/轮，又极易在代理上传中途触发 TCP Reset 断连。详见 [docs/navigation-speedup-plan.md](docs/navigation-speedup-plan.md)。

- **主控与跑图执行严格分层**：
  - **主 Agent（高配模型）**：只负责读/写 `guides/`、`progress/`、排定同地图成就队列、派发任务与验收落盘；**禁止在主对话中反复 `read_file` 读取实时跑图截图（`cache/observe/latest.jpg`）**。
  - **跑图执行子 Agent（`Model: "flash"`，短生命周期）**：每个成就（或同一张小地图上紧邻的 2–3 个成就）单独启动一个 `flash` 子 Agent 执行实机跑图与交互，严格遵循 [docs/subagent-executor-spec.md](docs/subagent-executor-spec.md) 的「分级步数预算 + 临门一脚 `+4` 步弹性收尾缓冲」协议；完成后**仅向主 Agent 回报简洁文字结果**（成就完成状态、遇到的问题、当前停点），子 Agent 结束时其看过的截图随之释放，保证主对话长期保持轻量。
- **JSON 优先，非必要不看图**：
  - 实机移动与交互优先使用零冷启动的 Python 控制器 [scripts/nav_ctrl.py](scripts/nav_ctrl.py)（支持 `turn_to:<角度>` 闭环转向、`sprint:<ms>` 默认疾跑 + 自动防卡墙绕障、`walk_until_text:<目标>|exclude:旁听` 过滤无关交互，并在末尾加 `--observe` 一步返回朝向/位移/`F` 文本 JSON，彻底取代高频调用 `hsr_ctrl.ps1` + 单独调 `observe.py`）。
  - 单独观测时先运行 `python scripts/observe.py --json`（零图片落盘、零上下文开销），直接从返回的 JSON 读取 `heading_deg`、`moved_px` / `possibly_stuck`、`has_f_prompt` / `f_text`。
  - 仅在到达岔路口、需要确认大地图/对话选项或验收成就弹窗时，才用 `python scripts/observe.py --save --json`（或 `nav_ctrl.py ... --save-observe`）生成默认紧凑图（`1046×450`, `JPEG q=60`, **~45–55 KB**）并 `read_file`；确需辨认极小文字时再传 `--hq`。
- **长会话定期 `/compact`**：若主对话或长任务子 Agent 不可避免地累积了超过 **20–30 张图片**（例如集中核对多组 B 站攻略拼图后），应及时执行 `/compact` 释放旧图上下文。

## 4. 实机操控安全护栏

- **开机启动与前台窗口锁分阶段策略**：
  - **开工启动阶段**：当用户明确发出「开工/启动」指令而游戏尚未运行或停在「米哈游启动器」时，优先运行 `python scripts/nav_ctrl.py launch`（自动读取 `config.local.json` 的 `game_exe_path` 直接拉起 `StarRail.exe`，避免在启动器中误点其他游戏），并自动点进大世界，无需反问用户手动启动。
  - **实机执行阶段（前台窗口锁）**：游戏进入实机执行后，所有发往本地客户端的键鼠操作，必须通过 [scripts/nav_ctrl.py](scripts/nav_ctrl.py)（首选）或 [scripts/hsr_ctrl.ps1](scripts/hsr_ctrl.ps1)（兜底）执行，发送前自动校验 `GetForegroundWindow()` 为 `崩坏：星穹铁道`；一旦执行过程中用户切走窗口/退出接手桌面，**立即中止并向用户汇报**，严禁抢桌面或盲发键鼠。
- **不与用户抢桌面的原则**：若用户切回 Chrome 或其他程序，立刻停止输入并保存当前停点。
- **账号资产与 0 体力安全红线（严禁触碰）**：
  1. **0 领取成就星琼**：解锁成就后**严禁点击成就奖励或「一键领取」**，全部保留由用户自行领取；
  2. **0 动用后备开拓力与燃料**：严禁消耗后备开拓力、燃料或星琼换体力；
  3. **0 改动装备配置**：严禁拆卸、强化、分解或更换角色的遗器与光锥；
  4. **严苛 0 体力刷成就**：刷战斗成就仅允许使用免费入口（每周 `0/3` 后的历战余响、忘却之庭、模拟/差分宇宙、货币战争、试用关等）；未经用户明确批准，严禁刷消耗体力的凝滞虚影或中途撤退会按已完成波次扣自然开拓力的多波次花萼。
- **全量攻克与合理暂缓范围**：不因操作门槛高而直接放弃（2D 平台跳跃优先使用 `scripts/tools/jump2d_step.py` 冻结单步、长循环优先写本地 OCR 状态机）；仅客观受限于**跨日刷新、极低概率模拟宇宙 RNG、或需好友实时互动**的条目可按规暂缓。

## 5. 止损与验收

- **短棒接力 + 单点打穿（防死磕也防半途而废）**：
  - 单个子 Agent 严守分级步数预算（连续 6 步寻路无进展即立刻停下回报，长回合战斗设 30 分钟单棒上限），防止单会话上下文膨胀或原地盲撞；
  - 停棒后主 Agent 须**立即复盘失败根因 / 补查原攻略视频关键帧 / 调整脚本参数**，随后派新子 Agent **原地接力继续攻克同一个目标成就**，直至弹窗验收拿下再切下一条（不因 1–2 棒未过就草率换题丢进度）。
  - 若子 Agent 抵达基础步数上限 `#N/N` 时已处于最终对话、最后一幕/最后 1 发大招或仅缺 `open_achievements` 验收，允许按 [docs/subagent-executor-spec.md](docs/subagent-executor-spec.md) 启用最多 **`+4` 步弹性收尾缓冲**一次闭环，消除“差 1 步交棒重起”的冷启动浪费。
- **验收证据**：每条成就以游戏内解锁弹窗、成就页面总数上升、或米游社接口增量同步为准。
- **收尾落盘**：每次会话结束（或中途暂停）时，必须更新：
  1. `progress/sessions/YYYY-MM-DD.md`（本次完成列表、遇到的问题、停点）；
  2. `progress/status.md`（更新总计数与待做队列）；
  3. 如有配置外部成就追踪器（`config.local.json` 的 `external_tracker_dir`），按需同步数据并重建索引；
  4. 按下方 **第 6 节「自我反思与持续进化闭环」** 完成本轮复盘与知识/工具沉淀。

## 6. 自我反思与持续进化闭环（Self-Evolution Loop）

AI 助手不只是机械执行者，必须在运行中主动沉淀经验、升级工具链，让系统越跑越快、越跑越稳：

- **强制触发时机**（满足任一条即触发简短反思与回写）：
  1. **止损/异常后**：单条成就触发止损、子 Agent 连续 2 次无进展，或脚本出现坐标偏移/误判/卡死；
  2. **批次节点**：每完成 1 个地图批次（约 3–5 条成就）或每次会话收尾前；
  3. **重复低效信号**：同类手工操作重复超过 3 轮、或某类小游戏/战斗显著消耗模型思考延迟时。
- **固定反思 4 问与分级落盘去向**：
  1. **踩到了什么通用技术/机制坑？** → 立即提炼“现象 / 根因 / 解法”追加至公开的 [docs/lessons-learned.md](docs/lessons-learned.md)（不含个人 UID/昵称/绝对路径）。
  2. **攻略卡片的验证状态、路线或脚本是否需要更新？** → 凡成就经实机弹窗验收通关后，强制回写对应 `guides/<系列目录>/<成就ID>.md`：将 YAML `verified` 更新为 `true`、顶部改为 `✅ 实机验证通关`，补充实机避坑点，并将用到的脚本路径与启动命令写入 YAML `scripts` 及文末 `### 关联自动化脚本与用法` 小节（严格保持无状态公共攻略，不写个人 UID/日期日志），随后运行 `python scripts/validate_guides.py --rebuild-index`。
  3. **能否沉淀或升级自动化工具？** → 通用跨任务能力放入 `scripts/tools/`，单成就专项脚本放入 `scripts/tasks/`，并在改动后**强制同步登记到 [scripts/README.md](scripts/README.md)**。
  4. **本轮节奏、步数预算或策略还能怎么优化？** → 将详细过程复盘与下轮改进项追加至本地忽略的 `progress/retrospectives.md`（首次使用可从 [templates/retrospectives.md](templates/retrospectives.md) 复制）。
