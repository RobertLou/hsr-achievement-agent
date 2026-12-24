# 游戏操控手册（Windows 本地客户端）

## 1. 运行环境参数（默认标定基准）
- **分辨率**：`2560 × 1440`（主屏 `\\.\DISPLAY1`，16:9）；其他分辨率可参考 `observe.py` 的等比缩放逻辑并按需重新标定坐标。
- **本机配置**：在仓库根目录复制 `config.example.json` 为 `config.local.json`（已 `.gitignore`），填写本机 `game_exe_path`、`resolution` 等参数；`scripts/config_loader.py` 会自动加载。
- **权限要求**：`StarRail.exe` 默认以管理员（High Integrity）权限运行；所有实机操控脚本必须在**管理员权限终端**下调用，否则 Windows UIPI 会静默拦截模拟输入。
- **DPI 声明**：`scripts/nav_ctrl.py` 与 `scripts/hsr_ctrl.ps1` 均内置 `SetProcessDPIAware()`，所有 `click` / `move` / `drag` 坐标严格为 `0..2559, 0..1439` 物理像素。

## 2. 工具分工（为什么采用 `nav_ctrl.py` + `observe.py`）
- Unity 引擎默认忽略无硬件扫描码或 0 ms 按住时长的普通虚拟输入；同时高频调用 PowerShell 会产生 ~1.5 秒 C# 编译冷启动。
- **首选执行链**：
  - **控键与移动**：`python scripts/nav_ctrl.py`（零冷启动 `ctypes` Win32 硬件扫描码键鼠 + 闭环转向 + 默认疾跑光流防卡墙 + RapidOCR `walk_until_text:` / `click_text:` + `launch` 直接拉起游戏）。
  - **感知与抓屏**：`python scripts/observe.py --json`（纯 JSON 零图片开销，返回小地图朝向 `heading_deg`、光流位移 `moved_px`、`F` 提示文字 `f_text`、战斗 HUD 满大招判定与自动成就横幅抓拍）；仅在岔路口/菜单界面用 `--save --json` 生成 `~45–55 KB` 紧凑拼图（UI 模式自动叠印 `2560×1440` 坐标网格）。
  - **跨任务通用助手与长循环**：全图自动传送 `tools/teleport.py`、3D 机巧鸟 `tools/bird_pilot.py`、2D 冻结单步 `tools/jump2d_step.py`、支援猎手 `tools/support_hunter.py`、编队选人 `tools/pick_cells.py`、模拟宇宙跑房 `tools/su_room_runner.py` 与 `loop_runner.py`（完整清单见 [scripts/README.md](../scripts/README.md)）。
  - **兜底后端**：`scripts/hsr_ctrl.ps1`（纯 PowerShell Win32 方案，仅在 Python 环境不可用时作为后备）。

## 3. 视角标定与常用动作节奏
- **首次使用标定**：切回游戏探索画面后运行 `.\scripts\calibrate.ps1`，自动双向旋转并将精确 `px_per_deg` 写入本地 `scripts/calibration.json`（已 `.gitignore`）。
- **闭环转向（首选）**：直接用 `python scripts/nav_ctrl.py turn_to:<角度>`（`0=北, 90=东, 180=南, 270=西`），或相对转向 `turn_deg:<相对角度>`。
- **常用按键与点击习惯**：
  - 单次交互 / 开菜单：`60~100ms`（`f`、`m`、`esc`、`space`、`1..4`、`r`）；Unity 确认/进入按钮建议 `click:x,y,left,150`。
  - 狭小空间微调：`key:w,300` ~ `key:w,500`；大世界赶路优先 `sprint:<ms>` 或 `walk_until_text:<目标>|exclude:旁听,<maxMs>`。
  - 列表/楼层项（对 `click:` 偶发无响应）：优先 `drag:x,y,x,y,80` 零像素轻按；左侧活动栏滚轮失效时用 `drag:220,1050,220,350,400`。
  - **大世界推对话铁律**：严禁按鼠标左键（对话结束瞬间易触发普攻位移），一律用 `space` 与数字键 `1`–`4`。

## 4. 已验证固定 UI 坐标速查（2560 × 1440）

| 界面元素 / 区域 | 物理坐标 `(x, y)` | 备注 |
| --- | --- | --- |
| 地图右侧「传送」按钮 | `(2200, 1295)` | `nav_ctrl.py teleport_btn` / `tools/teleport.py` 已封装 |
| 地图右上「星轨航图」按钮 | `(2200, 215)` | 切换星球 |
| 地图右侧栏顶「星穹列车」入口 | `(2150, 295)` | 星穹列车不在星轨航图内，固定置顶于 `M` 地图右侧栏 |
| 地图左下/右侧楼层按钮（2层示例） | `(84, 1170)` | 多楼层地图须选实心亮白锚点，优先用 `tools/teleport.py` |
| 剧情右上角「跳过」按钮 / 弹窗「确认」 | `(1940, 82)` / `(1560, 895)` | `nav_ctrl.py skip` 已封装（点击跳过后约 0.8s 弹确认） |
| 手机菜单「成就」图标 | `(2308, 668)` | `nav_ctrl.py open_achievements` 已封装 |
| 战斗右上角「2 倍速」/「自动战斗」 | `(2180, 70)` / `(2305, 70)` | 开关自动战斗优先用快捷键 `V`（倍速快捷键 `B`） |
| `F1` 活动页「常时传略」入口 | `奖励指南 (460, 100)` → `(160, 320)` | 4.x 新版收纳位置；左侧栏滑动用 `drag:220,1050,220,350,400` |
| `F1` 锋芒崭露「进入试用」/「退出确认」 | `(2240, 1300)` / `(1580, 860)` | 退出后需再按 `Esc` 关闭 `F1` 返回大世界 |
| 2D `二次元JUMP` `[F]` 交互提示带 | `x=1525..1850, y=715..765` | 相比 3D 大世界（`y≈810`）整体上移 |

## 5. 前台窗口保护锁与安全预检
- 启动实机任务前先跑 `python scripts/nav_ctrl.py preflight`，一次性核验管理员权限、游戏运行状态、本地 `game_exe_path` 配置与前台窗口。
- 每次发送键鼠前，脚本都会校验 `GetForegroundWindow()` 标题精确匹配《崩坏：星穹铁道》/ `Honkai: Star Rail`；一旦用户切走窗口，立即抛出 `ERR:NOT_FOREGROUND` 安全中止，严禁与用户抢桌面。
