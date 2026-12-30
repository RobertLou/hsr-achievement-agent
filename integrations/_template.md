---
name: "<工具中文名 / English Name>"
slug: "<tool-slug>"
repo: "https://github.com/<owner>/<repo>"
homepage: "https://<official-site-or-repo>"
license: "GPL-3.0 / MIT / Apache-2.0"
platforms: ["windows"]
cli_entry: "<executable-or-command>"
requires_foreground: true
consumes_stamina: false
---

# <工具名称> 接入指南

> 一句话说明该工具的核心定位，以及与本仓库的分工边界。

- **官方仓库**：<https://github.com/owner/repo>
- **开源协议**：`<License>`（通过本机独立进程 CLI 调用，不拷入本仓库源码）
- **适用场景**：列出最适合交给该工具的任务

---

## 1. 本地自动探测与安装引导

### 如何查找本机是否已安装（按优先级）
1. 自动登记文件（如有，例如 `%LOCALAPPDATA%\...`）；
2. 本仓库 `config.local.json` 中的 `integrations.<slug>_dir`；
3. 若未找到，直接询问用户路径，**不要全盘扫描磁盘**。

### 尚未安装时
- 引导用户前往官方 GitHub Releases 下载并完成首次界面初始化；
- **严禁** AI 未经用户确认自动下载或运行不明来源二进制文件。

---

## 2. 启动前安全红线核对

在执行任何任务前，AI 必须确认：
- [ ] 当前无本仓库实机子 Agent 在运行（避免抢夺 `StarRail.exe` 窗口）。
- [ ] 若任务会消耗开拓力或领取奖励，已获得用户本次对话的明确授权。
- [ ] 已检查该工具配置文件未开启消耗燃料/星琼换体力、遗器分解、抽卡等高危选项。

---

## 3. 常用 CLI 命令与参数

| 命令 | 作用 | 是否消耗体力 |
| --- | --- | :---: |
| `<cli> --help` | 查看帮助与子命令 | 否 |

---

## 4. 退出码、异常中止与跑后验收

- **中途紧急停止**：说明如何优雅停止（命令或热键）。
- **跑后交棒验收**：外部工具退出后，运行 `python scripts/observe.py --json` 确认游戏已回到大世界无遮挡弹窗，再继续本仓库其他任务。
