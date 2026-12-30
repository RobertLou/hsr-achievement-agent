# 公共攻略知识库（`guides/`）

本目录是面向 AI Agent 的《崩坏：星穹铁道》**无状态公共攻略知识库**（不含个人账号完成勾选、UID 或会话日期），按游戏核心功能域分模块组织，便于按需扩展至全功能覆盖。

## 模块总览

| 模块目录 | 覆盖功能域 | 组织方式 | 入口与索引 |
| --- | --- | --- | --- |
| **`achievement/`** | 全系列成就查漏补缺 | `<官方系列ID>-<官方系列名>/<7位成就ID>.md` + `L1–L4` 难度分级 | [achievement/README.md](achievement/README.md) · [achievement/index.json](achievement/index.json) |
| **`chests/`** | 各星球与地图战利品 / 宝箱全收集 | `<星球目录>/<地图名>.md` + 星球 `_overview.md`（按锚点与分段路线组织） | [chests/README.md](chests/README.md) · [chests/index.json](chests/index.json) |
| **`books.md`** | 书架阅读物 / 书籍图鉴查漏（单文件 Skill） | 通用 4 步书架查缺 SOP + 避坑清单 + 精选实测 BV 索引 | [books.md](books.md) |

> 后续扩展其他游戏功能（如常驻玩法、高难副本、活动小游戏、日常养成等）时，可直接在 `guides/` 下平级新增对应功能目录并在此表登记。

## 通用规范

1. **3 视频交叉验证**：新增任何成就卡片或地图宝箱路线前，优先使用 `node scripts/bili-guide.mjs "<关键词>"` 拉取 3 位独立 UP 主的关键帧拼图与热评交叉核对，再落盘写入。
2. **无状态与零隐私污染**：所有文件禁止出现个人 UID、昵称、本机路径、日期流水账或个人完成态勾选标记；个人进度统一记录在本地忽略的 `progress/`。
3. **自动校验与索引同步**：修改 `guides/achievement/` 或 `guides/chests/` 后，运行 `python scripts/validate_guides.py --rebuild-index` 自动校验格式并同步索引。
