# 脚本工具目录（`scripts/`）

> **通用运行前提**：所有实机操控脚本均需在 **Windows 管理员权限终端**下运行，且《崩坏：星穹铁道》位于前台窗口（否则触发前台锁立即安全退出）；视觉坐标通过 `ui_coords.py` 与 `config/ui_layout.json` **自动适配任意 16:9 分辨率（1080p / 1440p / 4K）及窗口化客户端**；任意时刻按 **`F12`** 或将鼠标甩至屏幕左上角 `(0, 0)` 即刻触发全局急停并释放所有按键。

---

## 一、核心引擎脚本（`scripts/`，12 个）

### 1. `nav_ctrl.py`（首选：Python 零冷启动控键 + 启动器 + 防卡墙 + `F` 提示过滤）
- **定位**：取代高频调用 `hsr_ctrl.ps1`（消除 ~1.5 秒 PowerShell C# 编译冷启动），复用 `tools/win_capture.py` 的 GDI 高速抓屏与 `ctypes` Win32 硬件扫描码键鼠，内置前台窗口锁与管理员权限校验。
- **核心能力**：
  - **一键拉起客户端（`launch`）**：通过 `config_loader.py` 读取 `config.local.json` 的 `game_exe_path`（或 `HSR_GAME_EXE`）直接拉起 `StarRail.exe`。
  - **默认疾跑（`w+shift`）**：`sprint:<ms>`、`walk_until`、`walk_until_text` 默认疾跑（可加 `--no-sprint` 切回步行）。
  - **小地图光流卡墙自救**：移动中每 250 ms 检测小地图位移，卡墙自动「短退 → 交替侧移 → 恢复前进」（`--no-stuck-rescue` 可关闭）。
  - **`walk_until_text:<目标>[|exclude:<排除词>][,maxMs][,key]`**：命中 `F` 提示后短暂刹车并用 RapidOCR 识别文字；命中目标即停，命中排除词（如 `旁听`）自动继续。
  - **`turn_to:<角度>[,tol]`**：结合 `observe.py` 与本地 `calibration.json` 闭环转向目标罗盘角度（0=北, 90=东, 180=南, 270=西）。
  - **`click_text:<关键词>[|region:x1,y1,x2,y2][|exclude:排除词][|pick:best|bottom|top|left|right|first|last][|optional]`**：用本机 RapidOCR 直接定位按钮文字中心并点击（支持 `/` 多候选回退与硬红线防护，杜绝看压缩图猜坐标点偏重试）。
  - **高频复合动作**：支持 `click_at:` / `click_img:` / `click_text:` / `drag:` / `hold_pulse:<长按键>,<脉冲键>[,次数][,间隔ms][,脉宽ms][,前导ms]` / `scroll:<delta>,x,y` / `skill` / `skip` / `teleport_btn` / `open_achievements` 等。
  - **`--observe` / `--save-observe`**：命令序列执行完一步附带 `observe.py` 同款 JSON（及可选 45–55 KB 紧凑拼图）。
- **用法示例**：
  ```powershell
  # 预检管理员权限、本地路径配置与游戏前台状态
  python scripts/nav_ctrl.py preflight

  # 按 config.local.json 直接启动游戏客户端
  python scripts/nav_ctrl.py launch

  # 闭环转向正东 → 疾跑寻找含「调查」的 F 提示 → 末尾返回纯 JSON 观测
  python scripts/nav_ctrl.py turn_to:90 "walk_until_text:调查,6000" --observe

  # 疾跑遇到任意 F 提示即停，但自动忽略路边「旁听」
  python scripts/nav_ctrl.py "walk_until_text:*|exclude:旁听,6000" --observe

  # 组合动作 + 保存 45-55 KB 紧凑拼图供视觉确认
  python scripts/nav_ctrl.py turn_deg:45 sprint:2000 --save-observe

  # 2D 竖井持续按住 D 贴墙 + 每 480ms 脉冲空格 10 次（不断流无限蹬墙跳）
  python scripts/nav_ctrl.py hold_pulse:d,space,10,480,100
  ```

### 2. `observe.py` + `f_template.json`（轻量视觉感知与紧凑双视图拼图）
- **功能**：
  - 旋转箭头模板匹配读取小地图玩家朝向（`heading_deg` + 方位 + `IoU`）；
  - 78 点特征像素精确检测 `F` 交互提示，并用 `rapidocr_onnxruntime` 自动识别交互条右侧文字（`f_text`）；
  - 小地图相位相关位移与卡墙检测（`moved_px` / `possibly_stuck`，传送后可传 `--reset-motion` 清空参考帧）；
  - **零延迟战斗 HUD 感知（`combat` JSON）**：检测我方回合、当前行动槽位、大招 100% 白色外环满亮判定（`ult_ready`）、战技点；
  - **成就弹窗两段检测**：检测到金色成就横幅后自动抓拍存档至 `cache/observe/achievements/`；
  - **紧凑双视图观察图** `cache/observe/latest.jpg`：默认输出 **`1046×450`, `JPEG q=60`（~45–55 KB）**，UI 模式下自动叠印 `2560×1440` 真实坐标网格；需要辨认极小文字时加 `--hq`。
- **用法**：
  ```powershell
  python scripts/observe.py --json
  python scripts/observe.py --save --json
  python scripts/observe.py --json --reset-motion
  python scripts/observe.py --hq
  ```

### 3. `loop_runner.py`（OCR 状态机与长循环通用运行器）
- **定位**：提供 `HSRLoopContext`、`find_text`、`OCRRule`、`run_ocr_fsm` 等高层抽象，支持本地零大模型介入跑完长回合战斗（`combat`）、自动推对话（`dialogue`）或基于 `scripts/tools/template_fsm.py` 编写 45 行级微状态机。

### 4. `config_loader.py`（本机配置与角色盒统一加载器）
- **定位**：按 `环境变量 (HSR_GAME_EXE / HSR_TRACKER_DIR / BILI_COOKIE_FILE)` → `config.local.json` → `config.example.json` → 默认值顺序解析本机配置，并读取 `profile.local.json`（角色盒配置与寻箱降级模式 `herta_radar / topaz_numby / gadget_or_guide`）。
- **用法**：`python scripts/config_loader.py`

### 5. `ui_coords.py`（16:9 归一化坐标、窗口客户区映射与硬安全护栏）
- **定位**：读取 [config/ui_layout.json](../config/ui_layout.json)，将 `2560×1440` 参考坐标自动缩放映射至任意 16:9 全屏/窗口化客户端；集中管理 16 项危险按钮硬拦截词表与全局物理急停检测（`F12` / 左上角 `(0,0)`）。

### 6. `doctor.py`（环境体检、自动探测游戏路径与脱敏排障报告）
- **定位**：配套根目录 [setup.ps1](../setup.ps1)，一键检查管理员权限、Python/Node 依赖、游戏 16:9 分辨率与窗口状态，自动探测 `StarRail.exe` 初始化 `config.local.json` / `profile.local.json`，并支持 `--report` 输出脱敏排障信息。
- **用法**：
  ```powershell
  python scripts/doctor.py
  python scripts/doctor.py --auto-config
  python scripts/doctor.py --report
  ```

### 5. `bili-guide.mjs` + `crop-storyboard.py`（B 站 3 视频快速攻略采集）
- **依赖**：Node.js 20+（零 npm 包，原生 `fetch`）+ Python 3 + `Pillow`（无需 `ffmpeg` / `yt-dlp` / 浏览器）。
- **功能**：WBI 双轮搜索并按 UP 主去重，四路并行拉取视频信息、置顶/高赞热评、官方 `480×270` 雪碧图（拼成带 `#序号 MM:SS` 时间戳的紧凑总图）。自动读取 `BILI_COOKIE_FILE` 或 `config.local.json` 中的 `bili_cookie_file`（也可用 `--cookie` 覆盖）额外解锁官方 AI 总结与字幕。产物写入 `cache/bili/<成就名>/`。
- **用法**：
  ```powershell
  node scripts/bili-guide.mjs "好大的气球"
  node scripts/bili-guide.mjs "沐浴之王" --count 3 --max-frames 15
  node scripts/bili-guide.mjs --bvid BV15DyRYYECL,BV1hJyoYaE3U,BV1KvSqYEE1w
  node scripts/bili-guide.mjs "沐浴之王" --cookie path\to\bili-cookie.txt
  ```

### 6. `calibrate.ps1` + `calibration.example.json`（视角灵敏度一键标定）
- 切回游戏探索画面后运行 `.\scripts\calibrate.ps1`，自动双向旋转并结合 `observe.py` 计算精确 `px_per_deg`，生成本地 `scripts/calibration.json`（已 gitignore）。

### 7. `hsr_ctrl.ps1`（兜底：PowerShell Win32 键鼠控制）
- 内置 `SetProcessDPIAware()` 与前台窗口保护锁，作为纯 PowerShell 兜底方案保留。

### 8. `sync_achievements.mjs` + `mys_login.mjs`（米游社 App 扫码自动续期 + 个人成就同步与分级匹配）
- **依赖**：Node.js 20+（零 npm 包，原生 `fetch` + 100% 本地离线 QR 生成）。
- **功能**：
  - `mys_login.mjs`：通过米游社 App 扫码获取长效 `stoken`（保存至 gitignored 的 `mys-stoken.json`），并支持 `--refresh` 静默换取新鲜 `cookie_token` + `ltoken`（同步写入 `mys-cookie.txt` 及 `config.local.json` 中 `external_tracker_dir/data/cookie.txt`）；
  - `sync_achievements.mjs`：通过米游社 Cookie 拉取全量成就（强制 `show_hide=true&need_all=true`）或导入第三方 JSON；若 Cookie 过期且本地存在 `mys-stoken.json`，**自动无感续期后重试**。自动扫描 `guides/achievement/<官方系列目录>/<成就ID>.md`，输出按难度分级（`L1-简单 → L4-特殊受限`）排序的 `progress/unfinished-matched.md`，并可在首次冷启动时用 `--init-status` 初始化空白 `progress/status.md`。
- **用法**：
  ```powershell
  # 首次（或数月后 stoken 过期时）：弹出本地高清二维码，用米游社 App 扫一次即可
  node scripts/mys_login.mjs

  # 后续日常同步：无需再传 --cookie，Cookie 过期时自动用 stoken 无感续期
  node scripts/sync_achievements.mjs
  node scripts/sync_achievements.mjs --cookie path\to\mys-cookie.txt --init-status
  node scripts/sync_achievements.mjs --from-json path\to\exported.json --init-status
  node scripts/sync_achievements.mjs --scan-guides-only
  ```

### 9. `validate_guides.py`（攻略卡片规范校验与索引自动重建）
- **定位**：零第三方依赖（仅用 Python 标准库），校验 `guides/achievement/<官方系列目录>/<成就ID>.md` 的 YAML frontmatter 必填字段、难度分级与自动化枚举、系列目录一致性、脚本路径存在性，以及 `guides/`（含 `guides/chests/`）的零隐私/日期/完成态污染。
- **用法**：
  ```powershell
  # 仅校验所有卡片及 index.json 一致性
  python scripts/validate_guides.py

  # 新增/修改卡片后一键校验并重建 guides/achievement/index.json 与 guides/achievement/README.md
  python scripts/validate_guides.py --rebuild-index
  ```

---

## 二、通用基础与跨任务助手（`scripts/tools/`，13 个）

| 脚本 | 用途 |
| --- | --- |
| `bili_clip_frames.py` | **B 站局部高帧率（1–3fps）抽帧拼图器**：对 `bili-guide.mjs`（5s/帧雪碧图）看不清的毫秒级卡点区间下载并缓存 360p 流（支持断点续传），按指定 `--start`/`--end`/`--step`/`--count` 输出带时间戳的高密拼图，用于速破 2D 蹬墙/机关/开箱判定 |
| `teleport.py` | **全图通用 OCR + 视觉校验地图传送器**：支持 `--planet`/`--map`/`--floor`/`--anchor`/`--list-anchors`/`--dry-run`；自动进 `M`/切星轨航图/滚动 OCR 选子地图/切楼层，检测实心亮白界域锚点、处理重叠图标弹窗，强制右侧面板 OCR 核验锚点名称一致后再点「传送」，并沉淀本地轻量提示缓存 `cache/teleport_cache.json` |
| `win_capture.py` | 高速 Win32 GDI `BitBlt` DPI 感知截屏与前台窗口/管理员检测基础模块 |
| `template_fsm.py` | 45 行级 OCR 微状态机开发参考模板（复制到 `scripts/tasks/` 即可快速定制） |
| `jump2d_step.py` | **2D 平台跳跃「Esc 冻结单步控制器」**：解冻→毫秒按键（支持 `down:d`/`up:d` 持续按住方向键同时连点 `space` 全速斜游 + `finally` 自动释放防卡键）→无遮挡抓帧叠网格→15ms 后重冻结，消除大模型思考延迟 |
| `support_hunter.py` | 高速本地 RapidOCR 支援角色列表搜寻器（支持属性/命途筛选、刷新与拖拽陌生人区） |
| `pick_cells.py` | 编队/角色选择界面逐格 OCR 角色名扫描器（遍历左侧 4×3 头像格并识别右下角角色名，防 VLM 认错头像） |
| `su_room_runner.py` | **半自动模拟宇宙 3D 房间跑图器 v2**（黄金与机械 / 寰宇蝗灾 / 不可知域）：16Hz `[F]` 急刹防冲过 `觐见装置`、不可知域全屏 OCR 自动拾取 `选择权杖`/`选择组件`/`选择奇物`、10s 大招动画宽限防战斗误停、防蓝光传送门战斗假阳性、「小地图+3D 帧差」双校验（支持 `--no-stuck-rescue` / `--no-steer`）、硬编码 0 体力跳过 `沉浸奖励`；遇 2D 策略界面暂停并输出 `su_stop.jpg` + `ui_summary` |
| `su_ud_overwrite.py` | **不可知域 `造物调试台` 组件覆写自动循环器**：安全前台锁 + 自动处理连带触发的 `组件合成`/`选择组件`/`获得组件`/嵌合确认弹窗，专克 `4093610 学习成为「我」`（30+ 覆写） |
| `slowmo_recorder.py` | 高帧率 ROI 录制与慢动作逐帧回放器，用于分析高速反应类小游戏 |
| `bird_pilot.py` | **3D 机巧鸟「50ms `F` 提示急刹」精密飞控**：封装水平/升降飞行（`climb`/`descend`/`fly_until_f`）+ 20Hz `F` 提示检测与可选 OCR 过滤，出现 `[F]` 50ms 内松键锁死悬停，专克 `4053417` / `4043402` / `4053517` 三连机巧鸟成就 |
| `minimap_planner.py` | **（实验性）小地图实时局部 A\* 寻路与宝箱检测器**：零离线地图资产，直接从左上角小地图提取白墙轮廓与当前平层深灰可通行区域，支持实测标定的大黑塔宝箱图标检测 + `▲`/`▼` 同层/异层判定、大地图全图宝箱检测 `detect_map_chests()`、中轴优先 A\* 避障规划与 4 联可视化诊断图 |
| `chest_hunter.py` | 常规计数未识别时，复核「导航」「规则说明」「返回」并读取室内立体地图左上角的战利品分数。可用 `scan-map --offline-image <截图路径>` 离线验证。 **（实验性）本地零 LLM 闭环 3D 寻箱执行器**：集成 `scan-map`（`M` 大地图中/北/南三视角全扫 + OCR `x/y` 计数 + 亮箱坐标标注）、`radar`（`E` 秘技刷新 + 同层/异层诊断）、`chase`（基于 `minimap_planner` 局部 A\* + `nav_ctrl` `100ms` `[F]` 急刹自动连开同层 3D 宝箱，遇异层/门锁/2-Strike 自动留图交回 LLM）与 `capture-icon`（一键截取小地图宝箱模板） |

---

## 三、单成就与小游戏专项脚本（`scripts/tasks/`，24 个）

| 脚本 | 目标玩法 / 成就 |
| --- | --- |
| `roaring_coffin_run.py` | 咆哮灵柩（`4073405 科学怪狗`）低延迟手操控场脚本（含卡槽 Y 抬升行动位检测 + `辅助` OCR 识别非攻击战技） |
| `bangboo_td.py` | V4.8「『嗯呢』乐园交响！」无尽模式本地高速拖拽控制器（严格卡牌冷却亮度判定 + 5×9 透视网格校准，支持 `power999` / `tactical20` / `army12` / `ops`，用于 `4055803 邦布电力公司`、`4055802 真邦布无双`、`4055804 十二邦布军`） |
| `hanu_wars_auto.py` | 40–60Hz 透视灭点 1D 闭环自动射击 + 折纸小鸟双模禁射盾 + OCR 结算自动重拍/推关脚本（纯视觉 `A`/`D`+左键+右键钟表时间，专克 `4043216 第几滴血？` 哈努战线 1–15 关完美通关） |
| `aha_3clones_refresh.py` | 零 Token 原地 `F1` 锋芒崭露试用关循环刷图监测器（自动检测 `[F] 旁听` 触发即停，用于 `4055701 我与你与我周旋久` 等概率刷出彩蛋） |
| `circus_cards.py` | 点星船魔术室 2D 猜牌台超困难模式自动左扫拉杆脚本（含 2D `[F]` 高度检测与弹窗判定，用于 `4045719 别眨眼，会错过奇迹`） |
| `cw_reroll_hunt.py` | 货币战争 · 超频博弈 A0 本地 RapidOCR 状态机自动刷首领阵营脚本（零大模型开销，支持 `--cards` + `--card3-keywords` 分卡位筛选 `金筹博弈资本` / `不死者联盟`（邪愿莲华主） / `绘师家族产业`（无量塔绘世）及结算页自动续跑，用于 `4073012` / `4075208` / `4075303`） |
| `cw_boss_guard.py` | 货币战争 Boss 4fps 本地盯屏守卫（一阶段血量低于阈值或出现 `豪赌`/`幸福傀儡`/`怨火灼身` 时 200ms 内瞬时关自动战斗 + 可选切 1 倍速交还手操，支持 `--auto-esc` 自动连按暂停防超时结算） |
| `laugh_step.py` | 历战余响「贪欢的月亮」（`4075707`）安全单步手操器（禁按 `V` 自动与大招键，按行动数/阶段变化安全停驻） |
| `credits_jump_pid.py` | 30fps 双墙无限跳全高帘幕扫荡脚本（在右侧开放走廊执行错位双墙全高往返扫荡 + 实时成就弹窗监测，专克 `4045703 全明星阵容解锁`） |
| `blade_loop.py` / `blade_calyx_6ult.py` | `千冶·刃` 支援战斗成就（`4075302` / `4075305`）高速手动循环 |
| `catcake_breed_auto.py` / `catcake_breed_bag.py` | 生命烘焙箱猫糕自动培育（`4052914 午夜的孩子` 垃圾糕，静态模板位于 `assets/templates/bag_tpl.png`） |
| `credits_helper.py` | V4.7 演职员表小游戏雷达与自动清扫（`4045703 全明星阵容解锁`） |
| `pixel_plane_auto.py` / `pixel_plane_helper.py` | V4.3 像素战机 OCR 有限状态机（`4055312 全机型制霸`） |
| `rabbit_starship.py` | 星轨之兔时间轴控制器与帧追踪器 |
| `dice_swap_auto.py` / `dream_dice6_auto.py` | 骰子交换（`4055221`）与美梦往事掷三六循环 |
| `jq_loop.py` / `sunday_loop.py` | 椒丘 / 星期日语音与无抢人头手动战斗循环 |
| `tea_battle_once.py` / `tea_loop.ps1` | 三月七·巡猎忘却之庭端茶事件循环（`4073406`） |
| `cw_reroll.ps1` | 货币战争 A0 首领池一键重开脚本 |

---

## 四、规划演进方向
1. **`cloud-game.mjs`**：独立无头 Chrome + CDP 操控云·星穹铁道，不占用本地前台键鼠与屏幕。
2. **多分辨率自适应**：将 `f_template.json`、`nav_ctrl.py` 固定 UI 坐标与 `scripts/tools/`、`scripts/tasks/` 中的 1440p 绝对坐标全面迁移为归一化比例坐标。
