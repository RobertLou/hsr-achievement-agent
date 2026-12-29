# 自我反思与系统进化复盘（Retrospectives）

> 本文件位于 `progress/`（已 `.gitignore`），用于记录每批次或每次会话后的深度复盘。常驻仅保留最近 **5 轮**，更早轮次请滚动归档至 `progress/archive/`；**仅经实机证实的通用规律**才晋升写入 `docs/lessons-learned.md` 与 `guides/`。

---

## YYYY-MM-DD · 批次/会话复盘

- **推进概况**：完成 `<N>` 条成就 / 止损 `<M>` 条 / 总耗时 `<T>`
- **效率瓶颈与根因**：
  - <哪类操作耗时最长？为什么？>
- **已落地的改进（进化记录）**：
  - [ ] 已证实的通用坑点已按主题追加至 `docs/lessons-learned.md`（顺手去重/淘汰旧坑）
  - [ ] 已通关成就卡片已回写 `guides/achievement/<系列目录>/<成就ID>.md`（`verified: true` + 脚本用法）并运行 `python scripts/validate_guides.py --rebuild-index`
  - [ ] 新增/升级脚本已通过冒烟校验并登记至 `scripts/README.md`
  - [ ] 若本文件超过 5 轮，旧轮次已滚动归档至 `progress/archive/`
- **下一轮待优化动作**：
  1. <最值得自动化的高重复步骤或控制引擎改进>
