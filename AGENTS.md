# Agent 工作总约定（HSR Agent）

本文件定义任何 AI 助手接手本工作区时必须遵守的硬性规范与文档加载策略。

---

## 1. 开工前加载策略（两级加载，给上下文减负）

### 每次开工必读（轻量）
0. **新用户冷启动门禁（Gate 0 · 首次使用必走）**：先运行 `python scripts/doctor.py` 检查 `config.local.json` 与 `scripts/calibration.json`。任一缺失时按 [SETUP.md](SETUP.md)（可一键 `.\setup.ps1`）初始化；**仅清成就查漏补缺时**要求 `progress/status.md` 已读入真实未完成清单（若用户仅做寻箱/模拟宇宙/日常，支持零导入直跑）。
1. **[progress/status.md](progress/status.md)**：读取当前成就总数、停点与既定优先级队列（严格按看板优先级推进）。
2. **[progress/daily-plan.md](progress/daily-plan.md)**：仅当顶部状态为**「启用」**时，当日首次开工优先打卡并回写日期；状态为**「暂缓」**则直接跳过。
3. **[docs/sre-principles.md](docs/sre-principles.md)**：严守消除重复劳作、跨棒 2-Strike 硬熔断与可观测性先行准则。
4. **查阅目标攻略卡片**：成就优先检查 `guides/achievement/<官方系列目录>/<成就ID>.md`（索引 [guides/achievement/index.json](guides/achievement/index.json)），地图寻箱检查 [guides/chests/README.md](guides/chests/README.md)，书籍查漏按需加载 [guides/books.md](guides/books.md)；已有 `verified: true` 卡片直接执行，不重复查攻略。

### 按需查阅（用时再读，避免冷启动无谓消耗上下文）
| 场景 | 查阅文档 |
| --- | --- |
| 派发跑图执行子 Agent（`Model: "flash"`） | [docs/subagent-executor-spec.md](docs/subagent-executor-spec.md)（分级步数预算 + `+4` 步弹性收尾） |
| 选用或编写跨任务工具 / 专项脚本 | [scripts/README.md](scripts/README.md)（优先复用 `tools/` 与 `tasks/`，不重复造轮子） |
| 查标准 5 步作业流程 / 固定坐标 / 标定细节 | [docs/workflow.md](docs/workflow.md) · [docs/control-manual.md](docs/control-manual.md) |
| 遇 UI 点击失效、传送异常、特定玩法/战斗卡点 | [docs/lessons-learned.md](docs/lessons-learned.md)（按对应主题分组查阅） |
| 调用社区外部开源工具（如三月七小助手做日常/清体力） | [integrations/README.md](integrations/README.md)（按对应 `integrations/*.md` 卡片调度） |

---

## 2. 攻略核对铁律（3 视频交叉验证）

- **先核对、再跑图**：执行任何未建卡的成就前，必须先运行轻量采集脚本（2–5 秒拉取 3 位独立 UP 主的雪碧图关键帧与前 15 条热评，**严禁派浏览器子代理手动刷视频**）：
  ```powershell
  node scripts/bili-guide.mjs "<成就名>"
  ```
- 并行 `read_file` 看完 `cache/bili/<成就名>/` 下 3 张拼图与热评，交叉确认**精确大地图与楼层、精确传送锚点、锚点后罗盘方向与地标、交互对象与分支/前置条件**无矛盾后，按 [templates/guide-card.md](templates/guide-card.md) 写入单成就卡片 `guides/achievement/<系列ID>-<官方系列名>/<成就ID>.md`（寻箱地图路线按 [templates/chest-map-guide.md](templates/chest-map-guide.md) 写入 `guides/chests/<星球目录>/<地图名>.md`），并运行 `python scripts/validate_guides.py --rebuild-index` 校验后再进游戏。

---

## 3. 架构分工与低截图铁律（防上下文膨胀与断连）

- **主控与跑图执行严格分层**（详见 [docs/architecture.md](docs/architecture.md) 与 [docs/subagent-executor-spec.md](docs/subagent-executor-spec.md)）：
  - **主 Agent**：只负责读/写 `guides/`、`progress/`、排期、派发任务、根因复盘与验收落盘；**禁止在主对话中反复 `read_file` 读取实时跑图截图（`cache/observe/latest.jpg`）**。
  - **执行子 Agent（`Model: "flash"`，短生命周期）**：同一时刻最多仅有 **1** 个实机执行子 Agent 在线（防抢窗口）；结束后仅向主 Agent 回报简洁文字结果并释放截图上下文。
  - **10 分钟看门狗巡检**：派发实机子 Agent 时，主 Agent 须同步挂一个 **10 分钟（600s）巡检定时器**（绑定子 Agent ID 提前结束即自动取消）；到点仍在跑则巡检状态并向用户简报，若已卡死或超预算则强制催停交棒（详见 [docs/subagent-executor-spec.md](docs/subagent-executor-spec.md)）。
- **JSON 优先，非必要不看图**：实机移动首选 `python scripts/nav_ctrl.py ... --observe`，单独观测用 `python scripts/observe.py --json`；仅在岔路口、大地图或选项确认时用 `--save-observe` 读取 `~45–55 KB` 紧凑图。
- **长会话定期 `/compact`**：若主对话不可避免累积了超过 **20–30 张图片**（如集中核对多组 B 站拼图后），应及时 `/compact` 释放旧图上下文。

---

## 4. 实机操控安全护栏

- **分阶段启动与前台窗口锁**：
  - **开工启动阶段**：用户明确指令开工而游戏未运行或停在启动器时，优先运行 `python scripts/nav_ctrl.py launch` 直接拉起 `StarRail.exe` 并进大世界。
  - **实机执行阶段**：所有键鼠必须通过 [scripts/nav_ctrl.py](scripts/nav_ctrl.py)（首选）或 [scripts/hsr_ctrl.ps1](scripts/hsr_ctrl.ps1)（兜底）发送；内置精确前台窗口锁、全 16:9 分辨率/窗口化自适应、危险词硬拦截与全局急停热键（**`F12`** 或鼠标甩至左上角 `(0,0)` 立即中止并释放按键），严禁抢桌面。
- **账号资产与 0 体力安全红线（绝对禁止触碰）**：
  1. **0 领取成就星琼**：严禁点击成就奖励或「一键领取」，全部留由用户自行领取；
  2. **0 动用后备开拓力与燃料**：严禁消耗后备开拓力、燃料或星琼换体力；
  3. **0 改动装备配置**：严禁拆卸、强化、分解或更换角色的遗器与光锥；
  4. **严苛 0 体力刷成就**：仅允许使用免费入口（每周 `0/3` 后的历战余响、忘却之庭、模拟/差分宇宙、货币战争、试用关等）；未经用户批准严禁刷消耗体力的凝滞虚影、饰品提取或多波次花萼。
- **全量攻克与合理暂缓范围**：不因操作门槛高而轻言放弃（2D 跳跃优先 `tools/jump2d_step.py`，长循环下沉 `loop_runner.py` / 本地状态机）；仅客观受限于**跨日刷新、极低概率 RNG、强 60fps 纯反应极限或需好友实时互动**的条目可按规暂缓。

---

## 5. 止损、验收与收尾落盘

- **短棒接力 + 单点打穿**：子 Agent 严守 [docs/subagent-executor-spec.md](docs/subagent-executor-spec.md) 的分级步数预算与 `+4` 步弹性收尾缓冲；连续 2 棒无进展强制触发 2-Strike 熔断做 RCA，修复根因后原地接力打穿同一目标，不草率换题丢进度。
- **验收证据**：以游戏内解锁弹窗（`cache/observe/achievements/` 自动抓拍）、成就页面总数上升或米游社增量同步为准。
- **收尾落盘**：每次会话结束或暂停前，必须更新 `progress/sessions/YYYY-MM-DD.md`、`progress/status.md`（及按需同步外部追踪器），并执行下方 **§6 自我反思闭环**。

---

## 6. 自我反思与持续进化闭环（Self-Evolution Loop）

- **强制触发时机**：① 触发止损/熔断或脚本出现误判/卡死后；② 每完成 1 个批次（3–5 条成就）或会话收尾前；③ 同类手工操作重复 ≥ 3 轮或高耗时低效时。
- **固定反思 4 问与落盘去向**：
  1. **踩到了什么通用技术/机制坑？** → 按主题追加至公开的 [docs/lessons-learned.md](docs/lessons-learned.md)（不含个人 UID/昵称/绝对路径/日期）。
  2. **攻略卡片的验证状态、路线或脚本是否需要更新？** → 凡成就经实机弹窗验收通关后，强制回写对应 `guides/achievement/<系列目录>/<成就ID>.md`：将 YAML `verified` 更新为 `true`、顶部改为 `✅ 实机验证通关`，补充实机避坑点，并将用到的脚本路径与启动命令写入 YAML `scripts` 及文末 `### 关联自动化脚本与用法` 小节，随后运行 `python scripts/validate_guides.py --rebuild-index`；地图宝箱实机核验后同步回写 `guides/chests/`。
  3. **能否沉淀或升级自动化工具？** → 跨任务能力放入 `scripts/tools/`，单成就专项脚本放入 `scripts/tasks/`，并在改动后**强制同步登记到 [scripts/README.md](scripts/README.md)**。
  4. **本轮节奏、步数预算或策略还能怎么优化？** → 将过程复盘追加至本地忽略的 `progress/retrospectives.md`（模板见 [templates/retrospectives.md](templates/retrospectives.md)）。
- **记忆质量双护栏**：
  - **证据晋升门槛**：未证实的在线猜测仅记在 `progress/sessions/`，**仅经实机跑通或截图/日志证实的规律**才晋升写入 `guides/` 与 `docs/lessons-learned.md`，杜绝错误笔记毒害后续会话。
  - **容量预算与滚动归档**：保持顶层预加载轻量化（`AGENTS.md` 严控在 85 行内），收尾时对 `docs/lessons-learned.md` 合并去重并淘汰已过期版本条目，`progress/retrospectives.md` 常驻仅保留最近 **5 轮**（更早轮次滚动归档至 `progress/archive/`）。
