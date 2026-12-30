---
name: "绯绯狐工具箱（FeifeiFox Toolbox）"
slug: "feifeifox-toolbox"
repo: "https://github.com/Ca5tor1ce-vesna/feifeifox-toolbox"
homepage: "https://feifeifox.com"
license: "Proprietary (Freeware Release)"
platforms: ["web", "windows"]
cli_entry: "none (Web / WebView2 GUI)"
requires_foreground: false
consumes_stamina: false
---

# 绯绯狐工具箱（FeifeiFox Toolbox）集成说明卡

**绯绯狐工具箱（FeifeiFox Toolbox）** 是社区广受好评的《崩坏：星穹铁道》**战前排轴、配速推演与伤害试算工具**。它不直接操控游戏窗口，也暂无公开 CLI / MCP 接口，定位为本仓库在攻略高难深渊（0T / 低 T）与复杂机制「战意奔涌」成就前的**上游排轴与配速规划助手**。

- **官方网站**：<https://feifeifox.com>
- **GitHub 发布仓（Windows 便携版与更新日志）**：<https://github.com/Ca5tor1ce-vesna/feifeifox-toolbox>
- **许可与性质**：免费闭源发布（公开仓仅托管安装包与 Release，不含源码；本仓库仅作文档索引与工作流衔接）

---

## 1. 核心功能与本项目分工边界

| 能力领域 | 推荐执行方 | 说明 |
| --- | :---: | --- |
| **战前行动值排轴 / 速度阈值配速 / 0T–2T 循环寻优** | **优先绯绯狐工具箱** | 支持手动与「小绯绯狐」自动辅助排轴，直观推演拉条、加速与战技点 |
| **角色面板与遗器配装伤害试算 / 多波次模拟** | **优先绯绯狐工具箱** | 支持米游社、第三方导出数据或截图粘贴录入面板，验证伤害斩杀线 |
| **将排好的技能轴落地到实机执行（如特定「战意奔涌」成就）** | **本仓库 AI Agent** | 根据排轴结论编写或调度 `scripts/tasks/`、`nav_ctrl.py` 实机执行 |
| **日常清体力 / 常规周常挂机** | **三月七小助手**（[march7th-assistant.md](march7th-assistant.md)） | 规则机零 Token 自动挂机 |

> [!TIP]
> 若后续需要 **完全开源、可供 AI 直接读源码或编程调用的排轴/面板优化工具**，社区同类开源项目还包括 [andyzhouty/HSRActionSequence](https://github.com/andyzhouty/HSRActionSequence)（开源排轴与伤害计算）与 [fribbels/hsr-optimizer](https://github.com/fribbels/hsr-optimizer)（精确小数点速度与遗器评分）。

---

## 2. 访问方式与本地安装指引

- **网页端（免安装，推荐）**：直接访问官网 <https://feifeifox.com> 使用。
- **Windows 桌面便携版**：前往 [GitHub Releases](https://github.com/Ca5tor1ce-vesna/feifeifox-toolbox/releases) 下载最新基于 WebView2 的便携压缩包，解压即可运行。
- **本地探测**：因无 CLI 调度入口，无需在 `config.local.json` 强绑定路径；若用户已导出排轴一图流或文本轴，直接交由本仓库 AI 助手读取并转化为实机操作步骤即可。

---

## 3. 安全红线核对

1. **零游戏窗口冲突**：纯战前推演工具，不注入游戏、不抢占 `StarRail.exe` 窗口，也不消耗任何体力。
2. **账号凭证自理**：若在工具内使用米游社登录导入面板，**务必由用户本人在浏览器或工具界面亲自完成**，严禁将米游社 Cookie/账号信息写入本仓库公开文件。
3. **装备配置红线**：推演阶段可自由试算不同遗器与光锥组合，但回到实机由本仓库 AI 执行战斗时，**仍严守 0 改动角色遗器与光锥红线**（如需按推演结果换装，由用户本人进游戏手动调整）。

---

## 4. 与本仓库的推荐协同工作流

1. **战前推演**：用户在绯绯狐工具箱中录入当前配队，确定目标回合（0T / 1T / 2T）的出手顺序、速度阈值与大招插队时机；
2. **导出作业**：将排轴结果（文字序列或一图流截图）发给本仓库 AI 助手；
3. **实机落地**：由本仓库 AI 助手对照目标成就卡片（`guides/achievement/407-战意奔涌/`）或深渊环境，按排轴顺序执行实机战斗并抓取解锁弹窗验收。
