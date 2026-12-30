# 社区共建与贡献指南（CONTRIBUTING）

欢迎大家一起完善《崩坏：星穹铁道》AI Agent 的**全功能攻略知识库与自动化工具箱**！无论是补一张地图的宝箱攻略、转正一张成就卡片、总结某个星球的探索机制，还是改进跑图脚本，都非常欢迎提 PR。

---

## 一、你可以贡献什么？放在哪里？

| 贡献内容 | 目标路径 | 模板 / 规范 |
| --- | --- | --- |
| **单条成就攻略卡片** | `guides/achievement/<系列ID>-<官方系列名>/<7位成就ID>.md` | [templates/guide-card.md](templates/guide-card.md) |
| **单张地图宝箱攻略** | `guides/chests/<两位编号>-<星球名>/<子地图名>.md` | [templates/chest-map-guide.md](templates/chest-map-guide.md) |
| **星球专属寻箱/探索机制** | `guides/chests/<两位编号>-<星球名>/_overview.md` | 参考 [06-二相乐园/_overview.md](guides/chests/06-二相乐园/_overview.md) |
| **跨星球通用踩坑与避坑** | `docs/lessons-learned.md` | 按对应主题表格追加，保持简洁去重 |
| **通用工具 / 专项脚本** | `scripts/tools/`（跨任务）或 `scripts/tasks/`（单玩法） | 同步登记至 [scripts/README.md](scripts/README.md) |

> **分层原则**：某个星球独有的探索机制（如二相乐园的 2D「二次元 JUMP！」像素宝箱、匹诺康尼的梦境立体墙/哈努变身、翁法罗斯的时空切换/贼灵/若虫、仙舟的机巧鸟）请写入对应星球目录下的 `_overview.md`，避免在每张子地图里重复粘贴；跨所有星球都适用的经验才写入 `guides/chests/README.md` 或 `docs/lessons-learned.md`。

---

## 二、质量与安全底线（CI 自动守门）

1. **证据门槛 & 单一事实来源（杜绝拍脑袋与新旧冲突）**：
   - 仅经**实机跑通验证**的内容才可将 YAML 中的 `verified` 设为 `true`；
   - 仅做攻略整理尚未实机跑过的条目，请将 `verified` 设为 `false`，并尽量附 **2–3 个独立 B 站攻略视频 BV 号**交叉核对（推荐用 `node scripts/bili-guide.mjs "<关键词>"` 2–5 秒快速拉取）；
   - **纠偏与修订直接覆写原段落**：若实机发现旧锚点名、路线或操作有误，请**直接替换为最新正确写法并删去过时/错误描述及重复的 `🟡 已核对` / `补充核对` 段落**，不要把旧错说法留在原文里避免误导 AI。
2. **完全无状态 & 零隐私污染**：
   - 公共库严禁出现个人 UID、游戏昵称、Cookie、本机绝对路径、会话日期流水账或个人完成勾选；
   - 个人进度统一留在本地 `.gitignore` 的 `progress/` 目录。
3. **脚本安全红线（如涉及代码 PR）**：
   - 必须保留管理员权限与精确前台窗口锁（`ERR:NOT_FOREGROUND`）；
   - 严禁自动领取成就星琼、严禁动用后备开拓力/燃料、严禁改动角色遗器或光锥。

---

## 三、提 PR 标准流程（3 步）

1. **编写或更新内容**：
   - 按上表复制对应模板填写内容（新增宝箱地图**无需手工编辑** `guides/chests/README.md` 清单表，下面第 2 步会自动同步，彻底避免多人 PR 合并冲突）。
2. **运行本地自动校验（零第三方依赖）**：
   ```powershell
   # 校验成就卡片、宝箱攻略、零隐私污染与全仓相对链接，并自动重建 achievement/ 与 chests/ 索引及清单表
   python scripts/validate_guides.py --rebuild-index

   # 确认成就同步脚本扫描正常（Node.js 20+）
   node scripts/sync_achievements.mjs --scan-guides-only
   ```
   确认输出 `"ok": true`、`"errors": []`。
3. **提交 PR**：
   - 按 GitHub 自动弹出的 PR 模板勾选贡献类型、验证状态与自检项；
   - GitHub Actions（`Validate Guides`）会自动在几秒内跑完校验，绿勾通过即可等待合并。

---

## 四、给 AI 用户的快捷共建提示词

如果你正在使用 Antigravity / Claude Code / Cursor / Codex 运行本项目，实机跑完一张地图或一条成就后，可以直接把下面这句话发给你的 AI 助手，让它按规范自动生成 PR 改动：

```text
请参照 CONTRIBUTING.md 与 templates/chest-map-guide.md（或 templates/guide-card.md），
把我刚才实机验证过的攻略整理到 guides/ 对应目录（本星球通用机制归入 _overview.md，不含任何个人 UID/日期/本机路径），
然后运行 python scripts/validate_guides.py --rebuild-index 确认全部通过，准备提 PR。
```
