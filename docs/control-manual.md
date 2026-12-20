# 游戏操控手册（Windows 本地客户端）

## 1. 运行环境参数（默认标定基准）
- **分辨率**：`2560 × 1440`（主屏 `\\.\DISPLAY1`，16:9）；其他分辨率可参考 `observe.py` 的等比缩放逻辑并按需重新标定坐标。
- **本机配置**：在仓库根目录复制 `config.example.json` 为 `config.local.json`（已 `.gitignore`），填写本机 `game_exe_path`、`resolution` 等参数；`scripts/config_loader.py` 会自动加载。
- **权限要求**：`StarRail.exe` 默认以管理员（High Integrity）权限运行；所有实机操控脚本必须在**管理员权限终端**下调用，否则 Windows UIPI 会静默拦截模拟输入。
- **DPI 声明**：`scripts/nav_ctrl.py` 与 `scripts/hsr_ctrl.ps1` 均内置 `SetProcessDPIAware()`，所有 `click` / `move` / `drag` 坐标严格为 `0..2559, 0..1439` 物理像素。

## 2. 工具分工（为什么采用 `nav_ctrl.py` + `observe.py`）
- Unity 游戏引擎默认忽略无硬件扫描码或 0 ms 按住时长的普通虚拟键鼠输入；同时高频调用 PowerShell 脚本会产生 ~1.5 秒 C# 编译冷启动。
- **首选执行链**：
  - **控键与移动**：`python scripts/nav_ctrl.py`（零冷启动 `ctypes` Win32 硬件扫描码键鼠 + 闭环转向 + 默认疾跑防卡墙 + RapidOCR `F` 提示过滤 + `launch` 按本地配置拉起游戏）。
  - **感知与抓屏**：`python scripts/observe.py --json`（纯 JSON 零图片开销，返回小地图朝向 `heading_deg`、光流位移 `moved_px`、`F` 提示文字 `f_text`、战斗 HUD 满大招判定与自动成就横幅抓拍）；仅在岔路口/菜单界面用 `--save --json` 生成 `~45–55 KB` 紧凑拼图（UI 模式自动叠印 `2560×1440` 坐标网格）。
  - **长循环与小游戏**：`scripts/loop_runner.py`、`scripts/tools/jump2d_step.py`（2D 冻结单步）、`scripts/tools/support_hunter.py`、`scripts/tools/pick_cells.py`、`scripts/tools/su_room_runner.py`。
  - **兜底后端**：`scripts/hsr_ctrl.ps1`（纯 PowerShell Win32 方案，仅在 Python 环境不可用时作为后备）。

## 3. 视角标定与常用动作节奏
- **首次使用标定**：切回游戏探索画面后运行 `.\scripts\calibrate.ps1`，自动双向旋转并将精确 `px_per_deg` 写入本地 `scripts/calibration.json`（已 `.gitignore`）。
- **闭环转向（首选）**：直接用 `python scripts/nav_ctrl.py turn_to:<角度>`（`0=北, 90=东, 180=南, 270=西`），无需手动估算像素差；也可用 `turn_deg:<相对角度>`。
- **常用按键时长**：
  - 单次交互 / 开菜单：`60~100ms`（`f`、`m`、`esc`、`space`、`1..4`、`r`）
  - 狭小空间微调：`key:w,300` ~ `key:w,500`
  - 大世界赶路：优先 `sprint:<ms>` 或 `walk_until_text:<目标>|exclude:旁听,<maxMs>`（自带小地图光流卡墙自救）。
  - **大世界推对话铁律**：严禁按鼠标左键（对话结束瞬间易触发普攻位移），一律用 `space` 与数字键 `1`–`4`。

## 4. 已验证固定 UI 坐标（2560 × 1440）

| 界面元素 | 物理坐标 `(x, y)` | 备注 |
| --- | --- | --- |
| 地图右侧「传送」按钮 | `(2200, 1295)` | `nav_ctrl.py teleport_btn` 已封装 |
| 地图右上「星轨航图」按钮 | `(2200, 215)` | 切换星球 |
| 地图右下「星穹列车」主页图标 | `(1685, 1315)` | 快捷切回列车 |
| 地图左侧楼层按钮（3层/2层/1层） | 2层约 `(84, 1170)` | 多楼层地图须选实心亮白锚点 |
| 剧情右上角「跳过」按钮 | `(1940, 82)` | `nav_ctrl.py skip` 已封装 |
| 剧情跳过弹窗「确认」按钮 | `(1560, 895)` | 点击跳过后约 0.8s 弹出 |
| 手机菜单「成就」图标 | `(2308, 668)` | `nav_ctrl.py open_achievements` 已封装 |

## 5. 前台窗口保护锁与安全预检
- 启动实机任务前先跑 `python scripts/nav_ctrl.py preflight`，一次性核验管理员权限、游戏运行状态、本地 `game_exe_path` 配置与前台窗口。
- 每次发送键鼠前，脚本都会校验 `GetForegroundWindow()` 标题精确匹配《崩坏：星穹铁道》/ `Honkai: Star Rail`；一旦用户切走窗口，立即抛出 `ERR:NOT_FOREGROUND` 安全中止，严禁与用户抢桌面。
