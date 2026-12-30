# 地图宝箱 / 战利品全收集攻略库（`guides/chests/`）

本目录沉淀《崩坏：星穹铁道》各星球与子地图的**战利品（宝箱）、扑满、解密箱、特殊收集物（如战狸品/2D 关卡内宝箱）**查找路线与避坑经验，采用无状态结构化 Markdown，供 AI Agent 与玩家按地图精准查漏补缺。

---

## 目录组织规范

按 **星球/大区域 → 星球通用机制（`_overview.md`）+ 单张子地图文档（`<子地图名>.md`）** 组织（单图模板见 [templates/chest-map-guide.md](../../templates/chest-map-guide.md)）：

```text
guides/chests/
├── README.md                    # 本说明（跨星球通用寻箱方法论 + 全图索引）
├── 01-空间站黑塔/
│   ├── _overview.md             # （按需）本星球专属探索/解谜宝箱机制
│   └── <子地图名>.md
├── 02-雅利洛-VI/
│   └── <子地图名>.md
├── 03-仙舟罗浮/
│   └── <子地图名>.md
├── 04-匹诺康尼/
│   └── <子地图名>.md
├── 05-翁法罗斯/
│   └── <子地图名>.md
└── 06-二相乐园/
    ├── _overview.md             # 二相乐园专属：二次元 JUMP 2D 宝箱、战狸品等通用知识
    └── <子地图名>.md
```

> 已预置六大星球目录（空目录通过 `.gitkeep` 保留在 Git 仓库中）；各星球独有的寻箱机制沉淀在对应星球目录下的 `_overview.md`，本文件仅保留全星球通用原则。

---

## 跨星球高速寻箱标准 SOP（已落地工具链）

> **核心提速原则**：把明面 3D 宝箱从「每走 2 秒截图问大模型」降维成 **本地高频闭环（`~40ms/帧`）**，大模型只负责全局排期、处理红锁门/开关机关、立体跨层与 2D/小游戏难点。

1. **Step 1 · 进图 0 秒按角色盒选定寻箱模式并全图上下扫盘（杜绝盲找 & 漏半张图）**：
   - 可在本地 `profile.local.json`（模板 [profile.example.json](../../profile.example.json)）配置已持有的寻箱角色，自动选择最优方案：
     - **持有「大黑塔」（`herta_radar`）**：临时换至编队 1 号位（**严守 `0 改动遗器与光锥`，收官立即复原**），跑 `chest_hunter.py scan-map --use-radar --views 3` 按 `E` 雷达 + 上/下扫全图；
     - **无大黑塔、持有「托帕&账账」（`topaz_numby`）**：换托帕进队，利用账账自动导向附近宝箱，同时用 `scan-map --views 1` 读左上角 `x/y` 计数；
     - **无寻箱限定角色（`gadget_or_guide`）**：使用各星球对应的**「寻宝小道具」**标记附近宝箱，或直接按对应单图攻略 `<子地图名>.md` 分段清图。
   - 运行大地图全扫工具（大黑塔模式自动按 `E` + 打开 `M` 扫描 **中/北/南 3 视角**）：
     ```powershell
     python scripts/tools/chest_hunter.py scan-map --use-radar --views 3
     ```
   - 扫新图前同时交叉核对「实机地图面板 + 成就库 + 3 份全收集视频目录」确认收集物类型，避免空跑。
2. **Step 2 · 逐锚点本地闭环横扫同层明面 3D 宝箱（零 LLM 走格子）**：
   - 用 `python scripts/tools/teleport.py` 切到有亮箱的最近锚点（立体地图按楼层直传，能传就不爬）；
   - 直接启动本地闭环寻箱器：自动按 `E` 刷雷达 → 识别同层宝箱（自动跳过带 `▲`/`▼` 的楼上/楼下箱）→ 用 `minimap_planner.py` 算走廊中轴 A\* 避障路径 → `100ms` `[F]` 急刹 + RapidOCR 仅对 `战利品` 开箱：
     ```powershell
     python scripts/tools/chest_hunter.py chase --use-radar --multi --max-steps 20
     ```
   - 若小地图内首次未命中模板，可站定可见宝箱图标时用 `capture-icon --xy x,y` 存一份 18×18 模板到 `assets/templates/minimap_chest.png` 进一步提准。
3. **Step 3 · 仅遇异常 / 隐藏 / 立体 / 2D 难点交回 LLM + 攻略**：
   - `chase` 遇到 **异层宝箱（`CHEST_OTHER_FLOOR`）**、**连续 2 步门锁/护栏阻挡（`BLOCKED_BY_OBSTACLE_OR_GATE`）** 或 **本区无明箱（`NO_SAME_FLOOR_CHEST`）** 时会自动停步并留存 `cache/observe/chest_stop.jpg`；
   - 此时查阅对应星球 `_overview.md`（如 [06-二相乐园/_overview.md](06-二相乐园/_overview.md)）与单图攻略 `<子地图名>.md`，或用 `node scripts/bili-guide.mjs "<地图名> 宝箱全收集"` + `scripts/tools/bili_clip_frames.py` 抽帧定位隐藏机关与解谜路线。
4. **Step 4 · 核验满额并复原编队**：
   - 再跑一次 `chest_hunter.py scan-map --views 1` 确认面板 `战利品 x/x` 满额，**立即把临时 1 号位「大黑塔」复原为原编队角色**。

---

## 星球通用机制与已收录地图清单

> 新增地图文件请基于 [templates/chest-map-guide.md](../../templates/chest-map-guide.md) 编写，随后运行 `python scripts/validate_guides.py --rebuild-index` 即可自动同步 [index.json](index.json) 与下方清单表（无需手工改表，减少多人 PR 合并冲突）。

<!-- CHESTS-TABLE-START -->
| 星球 / 区域 | 星球通用知识 | 子地图 | 战利品总数 | 特殊收集物 | 验证状态 | 攻略文档 |
| --- | --- | --- | :---: | --- | :---: | --- |
| `04-匹诺康尼` | — | 橡木鸣蛀之梦 | `12` | 王下一桶 x2 | ✅ 实机验证通关 | [橡木鸣蛀之梦.md](04-匹诺康尼/橡木鸣蛀之梦.md) |
| `05-翁法罗斯` | [_overview.md](05-翁法罗斯/_overview.md) | 「云端遗堡」晨昏之眼 | `34` | 贼灵 x2 | ✅ 实机验证通关 | [「云端遗堡」晨昏之眼.md](05-翁法罗斯/「云端遗堡」晨昏之眼.md) |
| `05-翁法罗斯` | [_overview.md](05-翁法罗斯/_overview.md) | 「全世矩阵」无名泰坦大墓 | `16` | 贼灵 x2 | ✅ 实机验证通关 | [「全世矩阵」无名泰坦大墓.md](05-翁法罗斯/「全世矩阵」无名泰坦大墓.md) |
| `05-翁法罗斯` | [_overview.md](05-翁法罗斯/_overview.md) | 「半神议院」黎明云崖 | `14` | 贼灵 x2 | ✅ 实机验证通关 | [「半神议院」黎明云崖.md](05-翁法罗斯/「半神议院」黎明云崖.md) |
| `05-翁法罗斯` | [_overview.md](05-翁法罗斯/_overview.md) | 「无晖祈堂」黎明云崖 | `14` | 贼灵 x3 | ✅ 实机验证通关 | [「无晖祈堂」黎明云崖.md](05-翁法罗斯/「无晖祈堂」黎明云崖.md) |
| `05-翁法罗斯` | [_overview.md](05-翁法罗斯/_overview.md) | 「沉沦暮城」奥赫玛 | `36` | 贼灵 x2 | ✅ 实机验证通关 | [「沉沦暮城」奥赫玛.md](05-翁法罗斯/「沉沦暮城」奥赫玛.md) |
| `05-翁法罗斯` | [_overview.md](05-翁法罗斯/_overview.md) | 「穹顶关塞」晨昏之眼 | `24` | 贼灵 x2 | ✅ 实机验证通关 | [「穹顶关塞」晨昏之眼.md](05-翁法罗斯/「穹顶关塞」晨昏之眼.md) |
| `05-翁法罗斯` | [_overview.md](05-翁法罗斯/_overview.md) | 「酣歌海垠」斯缇科西亚 | `28` | 贼灵 x3 | ✅ 实机验证通关 | [「酣歌海垠」斯缇科西亚.md](05-翁法罗斯/「酣歌海垠」斯缇科西亚.md) |
| `05-翁法罗斯` | [_overview.md](05-翁法罗斯/_overview.md) | 哀丽秘榭 | `15` | 贼灵 x2 | ✅ 实机验证通关 | [哀丽秘榭.md](05-翁法罗斯/哀丽秘榭.md) |
| `06-二相乐园` | [_overview.md](06-二相乐园/_overview.md) | 千星城 · 异容所 | `23` | 「战狸品」 x3 | ✅ 实机验证通关 | [异容所.md](06-二相乐园/异容所.md) |
<!-- CHESTS-TABLE-END -->
