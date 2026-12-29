## 贡献类型（勾选适用项）

- [ ] 新增 / 更新 **成就攻略卡片**（`guides/achievement/<系列目录>/<成就ID>.md`）
- [ ] 新增 / 更新 **地图宝箱攻略**（`guides/chests/<星球目录>/<子地图名>.md`）
- [ ] 新增 / 更新 **星球 / 系列通用机制**（`_overview.md`）
- [ ] 沉淀 **通用避坑经验**（`docs/lessons-learned.md`）
- [ ] 新增 / 改进 **自动化脚本或工具**（`scripts/`）
- [ ] 文档修订 / 纠错 / 其他

---

## 改动摘要

<!-- 简述本次新增或修正了哪些地图、成就、机制或工具 -->
- 

## 验证程度与参考来源

- **验证状态**：
  - [ ] ✅ 已在游戏内实机跑通验证（`verified: true`）
  - [ ] 🟡 多视频交叉核对，待实机验证（`verified: false`）
  - [ ] 仅文档 / 工具改动（不涉及攻略实机验证）
- **参考来源（建议 ≥ 2–3 个独立 B 站攻略 BV 号，或简要说明实机验证经过）**：
  - 

---

## 提交前自检（必勾）

- [ ] 严格基于对应模板编写（[templates/guide-card.md](templates/guide-card.md) / [templates/chest-map-guide.md](templates/chest-map-guide.md)）
- [ ] 成就卡片修改后已运行 `python scripts/validate_guides.py --rebuild-index` 同步 `index.json` 与 `README.md`
- [ ] 地图宝箱新增/修改后已在 `guides/chests/README.md` 登记，且本星球通用机制已归入对应 `<星球目录>/_overview.md`
- [ ] 已运行 `python scripts/validate_guides.py` 确认 `ok: true`（0 errors、0 断链）
- [ ] 确认**未包含任何个人隐私与账号状态**（无 UID、昵称、本机路径、Cookie、日期流水账或个人完成勾选）
- [ ] 若涉及脚本改动，已确保保留前台窗口锁与安全红线（0 领成就星琼 / 0 动后备开拓力与燃料 / 0 改遗器光锥），并同步登记到 `scripts/README.md`
