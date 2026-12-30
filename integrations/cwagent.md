---
name: "货币战争 Agent（cwagent / hsr-currency-wars-agent）"
slug: "cwagent"
repo: "https://github.com/64673a/hsr-currency-wars-agent"
homepage: "https://github.com/64673a/hsr-currency-wars-agent"
license: "GPL-3.0"
platforms: ["windows", "macos", "linux"]
cli_entry: "cwagent serve / MCP (http://127.0.0.1:8770/mcp)"
requires_foreground: true
consumes_stamina: false
---

# 货币战争 Agent（cwagent）集成说明卡

**cwagent（`64673a/hsr-currency-wars-agent`）** 是专为《崩坏：星穹铁道》「货币战争」玩法打造的 **LLM 自主游玩代理 + Streamable HTTP MCP 服务**。游戏端通过 `cwagent serve` 负责抓图、识别局面与执行棋盘操作，而由 **Antigravity / 支持 MCP 的 AI 模型** 负责高难临场决策与动态转阵。

- **官方仓库**：<https://github.com/64673a/hsr-currency-wars-agent>
- **开源协议**：`GPL-3.0`（通过本地独立服务或 Antigravity 全局 MCP 插件通信，本仓库不拷贝或分发其源码）
- **核心优势**：高难段位冲分（如 `A8-1`）、发牌员不利时灵活转阵运营、半路接手进行中的对局、支持跨机局域网远程下棋（装游戏的电脑跑 `cwagent serve`，另一台电脑的 AI 客户端连 MCP 下棋）

---

## 1. 与本仓库及三月七小助手的分工边界

| 需求场景 | 推荐执行方 | 原因 |
| --- | :---: | --- |
| **货币战争高难冲分 / 灵活临场运营 / 中途接手关键局** | **优先 cwagent** | LLM 按实时截图与增量攻略推理，灵活度远超规则机 |
| **货币战争周常积分挂机 / 循环刷图鉴（追求零 Token）** | **优先三月七小助手**（[march7th-assistant.md](march7th-assistant.md)） | 纯本地 CV+OCR 规则机，零 Token 成本、适合挂机 |
| **货币战争相关隐藏成就 / 其他大世界成就与寻箱** | **本仓库 AI Agent** | 需对照本仓库 `guides/achievement/` 卡片做特定条件验收 |

---

## 2. 本机探测与安装引导

### 检查是否已接入
1. **检查 Antigravity 插件 / MCP 注册**：查看当前会话工具列表或 `<mcp_servers>` 中是否存在 `cwagent_cwagent`（插件安装）或 `cwagent`（手动配置），以及是否已加载 `cwagent-play` 技能。
2. **检查本机服务端目录**：可读取本仓库 `config.local.json` 的 `integrations.cwagent_dir` 定位 `cwagent serve` / `start.bat` 所在目录。
3. **检查服务端是否在线**：调用只读工具 `status` / `observe`（或探测 `http://127.0.0.1:8770/mcp`）验证连通性——`observe` 仅截屏不发键鼠、不会创建对局。

### 尚未安装时的官方指引
1. 前往官方仓库 <https://github.com/64673a/hsr-currency-wars-agent> 下载便携包或按文档部署，在装游戏的电脑上启动 `cwagent serve`（默认监听 `8770` 端口；跨机连接时在 `config.yaml` 将 `server.host` 设为 `0.0.0.0` 或使用 SSH 端口转发）。
2. 在运行 Antigravity 的电脑上安装全局插件（会一并配置 MCP、`cwagent-play` Skill 与自动续行 Hook）：
   ```powershell
   python integrations/antigravity/install.py --url http://127.0.0.1:8770
   ```
   跨机时将地址替换为游戏机的局域网 IP（如 `http://192.168.x.x:8770`）；不希望自动续行可加 `--no-hooks`。
3. **重启 Antigravity** 生效；平时不下棋时可在 Plugins 页面直接停用该插件。

---

## 3. 启动前安全红线核对

1. **前台窗口互斥**：`cwagent serve` 在游戏机上会控制 `StarRail.exe` 窗口与键鼠，运行期间**严禁同时运行本仓库的实机子 Agent（`nav_ctrl.py`）或三月七小助手**。
2. **不触碰体力与星琼**：货币战争本身为 **0 体力免费玩法**；对局结束后未经用户明确指令不得自行开启下一局。
3. **开局前确认意图**：用户仅做连通性检查或读图测试时，只调 `status` / `observe` / `snapshot`，**切勿调用 `start_run`**。

---

## 4. 标准 MCP 调用流程速查

若已安装 `cwagent` 插件，直接遵循内置 `cwagent-play` Skill 即可；核心 MCP 工具分工如下：

| MCP 工具 | 用途 | 是否会发键鼠/开局 |
| --- | --- | :---: |
| `status` / `observe` | 检查服务状态、仅截取当前游戏画面（排障/连通性测试用） | 否 |
| `rules` | 读取完整玩法规则与操作说明（开局前及上下文压缩后必读） | 否 |
| `snapshot` | 恢复完整对局档案与最近一张标号截图 | 否 |
| `lookup` | 按需查询特定条目、阵容攻略或经验 | 否 |
| `start_run` | 开启新的一局（可传 `difficulty`，如 `"A8-1"`；不传则用网页设置） | 是 |
| `wait` | 接手已开始的对局，或等待战斗结束进入下一个需决策的局面 | 否（等待） |
| `act` | 提交当前轮次 `turn`、局势判断 `analysis` 与操作列表 `actions` | 是 |
| `stop_run` | 立即停止当前对局 | 是 |

### 典型对话指令示例
- `调用 cwagent 的 status 和 observe 检查服务连接和当前游戏画面`
- `用 cwagent-play 打一局标准博弈 A8-1`
- `接手当前正在进行的货币战争对局，一直下到结算`

> [!NOTE]
> - 战斗阶段 `wait` / `act` 可能等待数分钟；若返回「还在等待」继续调用 `wait` 即可，若超时先查 `status` 切勿重复提交上一轮操作。
> - 局面交出后 15 分钟无响应会自动暂停；下棋期间无需读取本仓库的 `AGENTS.md` / `docs/` 开发文档，以免干扰对局上下文。

---

## 5. 跑后交棒验收

对局返回「对局结束」或调用 `stop_run` 停止后：
1. 向用户简短汇报本局战绩与结算结果；
2. 如需切回本仓库继续清成就或找宝箱，先运行 `python scripts/observe.py --json` 确认游戏已退出货币战争结算页并回到干净大世界。
