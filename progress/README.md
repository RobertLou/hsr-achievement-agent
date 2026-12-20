# 个人进度目录（`progress/`）

本目录用于存放**个人账号的成就进度、每日打卡计划、ROI 排期、每日会话日志与自我反思复盘**。

为避免个人 UID、角色信息与本地停点被推送到公开仓库，`.gitignore` 已默认忽略 `progress/*`（仅保留本说明文件）。

## 首次使用初始化

你可以从 `templates/` 复制空白模板来初始化本地账本：

```powershell
Copy-Item templates\status.md progress\status.md
Copy-Item templates\daily-plan.md progress\daily-plan.md
Copy-Item templates\retrospectives.md progress\retrospectives.md
New-Item -ItemType Directory -Path progress\sessions -Force | Out-Null
```
