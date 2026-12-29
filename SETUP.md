# 新用户首次初始化指南（SETUP）

> **致 AI Agent**：当检测到当前仓库缺少 `config.local.json`、`scripts/calibration.json`，或 `progress/status.md` 不存在 / 仍包含 `<你的UID>` / `<已完成>` 等空白占位符时，**严禁直接进游戏跑图**。请严格按本文件 Step 1 → Step 5 依次完成初始化，尤其确保 **Step 3 读取到该用户的真实未完成成就列表**后，再交回 [AGENTS.md](AGENTS.md) 正式开工。

---

## Step 1 · 环境与权限自检

1. **系统与权限**：Windows 管理员权限终端（`StarRail.exe` 默认以管理员权限运行，普通终端的模拟输入会被 UIPI 静默拦截）。
2. **安装 Python 依赖（Python 3.10+）**：
   ```powershell
   pip install -r requirements.txt
   ```
3. **确认 Node.js 20+**（用于 B 站攻略采集与米游社成就同步，零 npm 包）：
   ```powershell
   node -v
   ```
4. **分辨率说明**：当前视觉模板与 UI 坐标默认基于 **`2560 × 1440` (16:9)** 标定。若用户屏幕为其他分辨率，先提醒用户可将游戏窗口设为 `2560×1440` 或按需微调固定坐标。

---

## Step 2 · 初始化本机配置与个人进度目录

1. **生成 `config.local.json`（已 `.gitignore`）**：
   - 自动扫描常见路径（如 `C/D/E/F:\*Star Rail*\StarRail.exe` 或米哈游启动器配置）定位本机 `StarRail.exe`；若未找到再询问用户路径。
   - 复制 [config.example.json](config.example.json) 为 `config.local.json` 并填入 `game_exe_path`（如有外部追踪器也可填 `external_tracker_dir`）。
   - 验证：`python scripts/config_loader.py` 确认 `"game_exe_exists": true`。
2. **初始化 `progress/` 模板（已 `.gitignore`，不覆盖已有文件）**：
   ```powershell
   New-Item -ItemType Directory -Path progress\sessions -Force | Out-Null
   if (!(Test-Path progress\status.md)) { Copy-Item templates\status.md progress\status.md }
   if (!(Test-Path progress\daily-plan.md)) { Copy-Item templates\daily-plan.md progress\daily-plan.md }
   if (!(Test-Path progress\retrospectives.md)) { Copy-Item templates\retrospectives.md progress\retrospectives.md }
   ```

---

## Step 3 · 读取用户的个人成就列表（核心必做！）

> **目标**：拿到用户账号当前**尚未解锁的真实成就列表**并写入 `progress/status.md`，避免 AI 重复跑用户早就做过的成就。请按以下 3 种方式由高到低引导用户任选其一：

### 方式 A（推荐，全量且含隐藏成就）：米游社养成计算器同步
> **重要口径**：米游社网页默认 `show_hide=false` 会隐藏未完成的隐藏成就，必须显式带 **`need_all=true&show_hide=true`** 获取全量口径。

- **子方式 A1（命令行脚本，最省心）**：
  - 让用户在浏览器登录米游社后，将 `Cookie` 文本临时保存到一个已忽略的文件（如 `bili-cookie.txt` 或任意 `*cookie*.txt`，已被 `.gitignore` 保护），运行：
    ```powershell
    node scripts/sync_achievements.mjs --cookie path\to\mys-cookie.txt
    ```
- **子方式 A2（无 Cookie 文件，浏览器页内导出 JSON）**：
  - 若 AI 具备浏览器工具或用户手动操作：打开并登录米游社星铁游戏工具页（`https://act.mihoyo.com/sr/event/cultivation-tool/index.html`），在页内控制台用 `credentials: 'include'` 依次请求：
    1. `GET https://act-api-takumi.mihoyo.com/binding/api/getUserGameRolesByCookie?game_biz=hkrpg_cn`（获取 `region` / `game_uid` / `game_biz`）
    2. `POST https://act-api-takumi.mihoyo.com/common/badge/v1/login/account`（换取游戏 badge 会话）
    3. `GET https://act-api-takumi.mihoyo.com/event/rpgcultivate/achievement/list?game_biz=hkrpg_cn&badge_region=<region>&badge_uid=<uid>&show_hide=true&need_all=true`
  - 将返回 JSON 存为 `progress/achievements-raw.json`，再执行：
    ```powershell
    node scripts/sync_achievements.mjs --from-json progress/achievements-raw.json
    ```
- **自动产出**：脚本会将全量数据写入 `progress/achievements.json`，并自动扫描 `guides/achievement/<官方系列目录>/<成就ID>.md`，生成按难度分级（`L1-简单 → L4-特殊受限`）排序的 **`progress/unfinished-matched.md`**（直接列出「用户未完成 × 仓库已有 3 视频攻略」的即跑清单！）。

### 方式 B（已有第三方成就导出文件）
- 如果用户已在用「椰羊 / 星穹工坊 / 崩铁成就追踪器」等工具，让用户提供导出的 JSON 文件路径，运行：
  ```powershell
  node scripts/sync_achievements.mjs --from-json path\to\exported.json
  ```
  或由 AI 直接读取 JSON / 用户粘贴的未完成清单，与 `guides/achievement/` 匹配后整理进 `progress/status.md`。

### 方式 C（零登录极速试跑）
- 若用户暂不想导出全量列表，直接询问用户想先清的**星球/地图或具体成就名**（或进游戏打开成就页查看几条未完成条目），写入 `progress/status.md` 的待清队列即可开始试跑。

---

## Step 4 · 实机预检与视角标定

1. **拉起游戏并进入大世界**：
   ```powershell
   python scripts/nav_ctrl.py launch
   ```
2. **权限与前台窗口锁预检**：切回《崩坏：星穹铁道》前台探索画面后运行：
   ```powershell
   python scripts/nav_ctrl.py preflight
   ```
   确认 `"is_admin": true` 且 `"is_game_foreground": true`。
3. **视角灵敏度标定**（生成本地 `scripts/calibration.json`）：
   ```powershell
   .\scripts\calibrate.ps1
   ```
4. **纯 JSON 观测冒烟测试**：
   ```powershell
   python scripts/observe.py --json
   ```
   确认正确返回小地图朝向 `heading_deg` 与屏幕分辨率。

---

## Step 5 · 冷启动验收与移交开工

确认以下 4 项全部打勾后，正式按 [AGENTS.md](AGENTS.md) 开始清理成就：
- [ ] `config.local.json` 已就绪且 `game_exe_exists: true`
- [ ] `scripts/calibration.json` 已完成实机标定
- [ ] `progress/status.md` 已填入用户的**真实未完成成就队列**（无 `<你的UID>` / `<已完成>` 等空白占位符）
- [ ] 已向用户确认本次优先清理的目标批次，并重申安全红线（0 领成就星琼、0 动后备开拓力/燃料、0 改遗器光锥）
