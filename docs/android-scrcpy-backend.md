# Android 虚拟屏幕 + UHID 虚拟手柄后端接入方案

> 状态：设计定稿（待新会话实施） · 前置底座：已合并 `upstream/main`（`scripts/ui_coords.py` + `config/ui_layout.json`）

本方案旨在为 `hsr-achievement-agent` 新增一套可选的 **Android 后端（`android_scrcpy`）**，通过 **ADB + `scrcpy-server` 虚拟屏幕（固定 `1280×720/240`）+ H.264 视频流抓帧 + 免 Root UHID 虚拟 Xbox 手柄 + `adb input -d` 触控补充** 控制《崩坏：星穹铁道》Android 客户端，实现**熄屏后台无头跑图、零抢电脑前台**。

---

## 1. 真机可行性实测结论（已验证）

已在 Android 13 / MIUI 14（6 GB 内存档，天玑 1100，国服星铁 `4.8.0`）上完整跑通端到端链路：

| 验证项 | 结果 | 实测结论 |
| --- | :---: | --- |
| `scrcpy-server v3.1` 创建虚拟屏幕 | ✅ | `1280×720/240`（`90 KB` jar，无需在手机安装任何 App） |
| 物理屏幕熄灭运行 | ✅ | 主屏 `Display 0: state OFF` 时，虚拟屏 `state ON` 正常渲染 |
| 星铁驻留与输入焦点 | ✅ | `am start --display <vd_id>` 启动后未被系统拉回主屏，直接获得 `topDisplayFocusedRootTask` |
| UHID 虚拟 Xbox 手柄 | ✅ | 免 Root 注册 `045E:02FD`，系统自动匹配 `Vendor_045e_Product_02fd.kl` |
| 游戏内「手柄模式」切换 | ✅ | `设置 → 其他 → 切换操控模式 → 手柄模式`（确认后游戏自动重载回登录页） |
| 手柄全功能响应 | ✅ | 登录页 `A` 键进大世界、右摇杆 `800ms` 顺时针转视角约 `80°–90°`、左摇杆 `900ms` 奔跑位移 |
| `1280×720/240` 稳定性 | ✅ | 连续运行 `>5 分钟` / `7142 帧` 无闪退无 OOM；`2560×1440/320` 在 6 GB 内存机上进大世界后出现内存压力退出 |

### 已确认的关键技术踩坑（实施时必须规避）

1. **`2560×1440` 不能免除移动端 UI 适配**：即使虚拟屏设成 `2560×1440`，Android 端小地图、按钮间距、菜单竖栏仍与 PC 端不同，因此必须使用独立的移动端布局文件 `config/ui_layout_android_gamepad.json`。
2. **`adb screencap -d <logical_id>` 不可用**：虚拟屏没有 SurfaceFlinger physical display ID，返回空文件；抓屏必须解码 `scrcpy` H.264 视频流。
3. **`scrcpy-server` 默认启动后自删**：启动参数必须带 `cleanup=false`，或每次启动前重新 `adb push`。
4. **触控注入 `pointerId` 陷阱**：`scrcpy` 的 `INJECT_TOUCH_EVENT` 若传鼠标 `pointerId`（`0xFFFFFFFFFFFFFFFF`），星铁会忽略；UI 点击应走 **`adb shell input -d <vd_id> tap/swipe`**（已验证 100% 命中虚拟屏），或将 `scrcpy` `pointerId` 改为普通手指 ID。
5. **H.264 抽帧解码**：若使用 `ffmpeg -sseof`，必须放在 `-i` **之前**；更稳妥的做法是在后台读取线程缓存 `SPS/PPS` config 包 + 当前 GOP，按需快速解码最新帧。

---

## 2. 总体架构

保持默认 PC `win32` 后端零侵入，通过配置项 `HSR_BACKEND=android_scrcpy`（或 `config.local.json` 中 `"backend": "android_scrcpy"`）切换：

```mermaid
flowchart LR
    Agent["上层脚本 / 子 Agent\n(nav_ctrl / observe / teleport / loop_runner)"]
    Cfg["backend 配置\nconfig.local.json / HSR_BACKEND"]
    Win["Win32 后端 (默认)\nwin_capture.py + ctypes\nconfig/ui_layout.json"]
    And["Android 后端 (新增)\nbackends/android_scrcpy.py\nconfig/ui_layout_android_gamepad.json"]
    Scrcpy["scrcpy-server v3.1 (手机端)\nVirtualDisplay 1280x720/240\nH.264 + /dev/uhid Xbox 手柄"]

    Agent --> Cfg
    Cfg -->|win32| Win
    Cfg -->|android_scrcpy| And
    And -->|"ADB forward TCP"| Scrcpy
    And -->|"UI 点击补充: adb input -d"| Scrcpy
```

---

## 3. 文件改动清单

### 新增文件

| 文件路径 | 职责 |
| --- | --- |
| `config/ui_layout_android_gamepad.json` | Android 手柄模式 `1280×720` 布局配置（`reference_resolution: [1280, 720]`、小地图 ROI、`(A)` 交互提示 ROI、菜单/设置坐标、复用 `safety_hard_block_texts`） |
| `scripts/backends/__init__.py` | 后端选择工厂（`get_backend_name()`，默认 `win32`） |
| `scripts/backends/android_scrcpy.py` | 核心后端实现（生命周期管理、H.264 视频流抓帧缓存、UHID Xbox 手柄上报、`adb input -d` 触控补充、本地控制端口 `127.0.0.1:27190`） |
| `scripts/f_template_android_a.json` | 手柄模式 `(A)` 交互提示特征模板（替代 PC 版 `F` 提示模板） |
| `scripts/calibration.android.example.json` | Android 手柄标定模板（`deg_per_sec`、右摇杆死区与幅值） |
| `tests/test_android_backend.py` | 纯标准库离线单元测试（HID 报告打包、布局文件校验、协议消息编解码、无真机 Mock 测试） |

### 最小修改现有文件

| 文件路径 | 改动范围 |
| --- | --- |
| `scripts/config_loader.py` | 新增 `backend`（默认 `"win32"`）、`android_adb_serial`、`android_display_spec`（默认 `"1280x720/240"`）、`android_scrcpy_jar` 配置项（支持环境变量覆盖） |
| `scripts/ui_coords.py` | 支持按 `backend` 加载对应 `ui_layout*.json`（默认仍读 `config/ui_layout.json`），保留全部 `safety_hard_block_texts` 与 Kill Switch 语义 |
| `scripts/observe.py` | 当 `backend == "android_scrcpy"` 时从 `android_scrcpy` 抓最新 RGB 帧并读取 `f_template_android_a.json`，其余箭头角度 / OCR / 战斗检测复用 |
| `scripts/nav_ctrl.py` | 当 `backend == "android_scrcpy"` 时映射上层动作到 UHID 手柄（`sprint` / `walk_until` / `turn_deg` / `turn_to` / `key:f` → `A` / `key:e` → `LB` 或秘技键 / `key:m` → `View`）与 `input -d`（`click_text` / `click_at` / `drag`） |
| `scripts/doctor.py` | 当 `backend == "android_scrcpy"` 时额外检查 `adb`、`ffmpeg`、`scrcpy-server.jar` 与设备连通性 |
| `.gitignore` | 确保 `scripts/calibration.android.json` 与 `cache/android/` 被忽略 |

> **隐私规范**：不要在代码或公开配置中硬编码设备 IP、端口、UID 或绝对路径；全部放进已 `.gitignore` 的 `config.local.json` 或环境变量。

---

## 4. `android_scrcpy.py` 关键接口与协议设计

### 4.1 UHID 虚拟 Xbox 手柄报告格式（11 字节，已实测通过）

- VID/PID：`0x045E:0x02FD`，名称：`Xbox Wireless Controller`
- `struct.pack("<HBhhhh", buttons, hat, lx, ly, rx, ry)`
  - `buttons`：`uint16` 位掩码（`bit 0 = A`, `bit 1 = B`, `bit 2 = X`, `bit 3 = Y`, `bit 4 = LB`, `bit 5 = RB`, ...）
  - `hat`：`8` 为回中，`0..7` 为 8 向十字键
  - `lx, ly, rx, ry`：`int16` 范围 `[-32767, 32767]`（前推左摇杆 `ly = -32000`，右转右摇杆 `rx = +32000`）
- **异常安全**：所有移动/转向指令必须用 `try/finally` 包裹，退出/中断/断连时立即发送全归零报告（`buttons=0, hat=8, lx=ly=rx=ry=0`）并销毁 UHID 设备（`UHID_DESTROY = 14`）。

### 4.2 scrcpy-server 启动参数

```text
CLASSPATH=/data/local/tmp/scrcpy-server.jar app_process / com.genymobile.scrcpy.Server 3.1 \
  scid=<hex> log_level=info tunnel_forward=true audio=false control=true \
  send_frame_meta=true send_codec_meta=true send_device_meta=true send_dummy_byte=true \
  video_codec=h264 max_fps=30 video_bit_rate=3000000 \
  new_display=1280x720/240 cleanup=false
```

### 4.3 动作语义映射（`nav_ctrl.py` → `android_scrcpy`）

| `nav_ctrl.py` 上层动作 | Android 手柄 / 触控实现 |
| --- | --- |
| `sprint:<ms>` | `ly=-32000` + 按住 `RB`（疾跑）维持 `<ms>` 后归零 |
| `walk:<ms>` | `ly=-32000` 维持 `<ms>` 后归零 |
| `turn_deg:<deg>` | 根据 `calibration.android.json` 的 `deg_per_sec` 换算时长，推 `rx=±32000` |
| `turn_to:<deg>[,tol]` | 复用 `observe.py` 小地图角度闭环，粗转 + 微调至误差 `< tol` |
| `key:f`（交互） | 按 `A` 键（`bit 0`） |
| `key:esc`（返回/菜单） | 按 `B` 键 / `Menu` 键 |
| `key:m`（导航/地图） | 按 `View` 键 |
| `click_at` / `click_text` / `drag` | `adb -s <serial> shell input -d <vd_id> tap/swipe` |

---

## 5. 分阶段实施与验收清单（供新会话按序执行）

### Phase 1：基础后端与离线单测
- [ ] 在 `config_loader.py` 增加 `backend` 与 `android_*` 字段（含环境变量覆盖）。
- [ ] 新增 `config/ui_layout_android_gamepad.json`、`scripts/backends/__init__.py`、`scripts/backends/android_scrcpy.py`。
- [ ] 新增 `tests/test_android_backend.py`，与 `tests/test_m1_m2.py` 一起跑通（零真机依赖）。

### Phase 2：实机标定与模板采集
- [ ] 连接测试机，启动 `android_scrcpy` daemon，确认 `1280×720/240` 虚拟屏 + UHID Xbox 手柄就绪。
- [ ] 实测采集 `scripts/f_template_android_a.json`（站在 NPC 旁出现 `(A)` 提示时截取特征点）和准确小地图 ROI。
- [ ] 写标定命令测出右摇杆 `deg_per_sec`（正/反各 3 次取平均），写入本地 `scripts/calibration.android.json`。

### Phase 3：接入 `observe.py` 与 `nav_ctrl.py`
- [ ] `ui_coords.py` 支持按 `backend` 加载布局文件。
- [ ] `observe.py --json` 在 Android 后端下正确输出 `heading_deg`、`f_visible`（识别 `(A)`）、`f_text`（OCR）、`moved_px`。
- [ ] `nav_ctrl.py` 支持 `turn_to`、`sprint`、`walk_until_text`、`click_text`、`--observe` / `--save-observe`。
- [ ] `doctor.py` 增加 Android 后端预检项。

### Phase 4：端到端实机验收
- [ ] 熄屏状态下运行：
  1. `python3 scripts/observe.py --json --save` 准确读取观景车厢/大世界小地图方向与 `(A) 信使` 提示；
  2. `python3 scripts/nav_ctrl.py turn_to:90 --observe` 闭环误差 ≤ `5°`；
  3. `python3 scripts/nav_ctrl.py "walk_until_text:*,4000" --observe` 疾跑遇交互自动急刹；
  4. `python3 scripts/nav_ctrl.py click_text:设置 --observe` 准确点击 UI。
- [ ] 全程严守账号安全红线：0 领成就星琼、0 动用后备开拓力/燃料、0 改动遗器/光锥。
- [ ] 跑通 `python3 tests/test_m1_m2.py`、`python3 tests/test_android_backend.py` 与 `python3 scripts/validate_guides.py`。

---

## 6. 风险与回滚

- **默认无影响**：`backend` 默认为 `"win32"`，所有 PC 端现有流程与测试不受影响；随时切回 `backend="win32"` 即完成回滚。
- **游戏模式提示**：切换为「手柄模式」会持久化在手机端星铁设置中；如需本人直接在手机触屏游玩，在 `设置 → 其他 → 切换操控模式` 切回「触屏模式」即可。
- **已知能力边界**：视频流编码+解码延迟不适合极高帧率纯反应小游戏（如 60fps 极限闪避/弹幕），但足以覆盖绝大多数跑图、对话、寻箱与回合制成就。
