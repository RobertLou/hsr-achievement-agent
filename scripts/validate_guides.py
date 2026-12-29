#!/usr/bin/env python3
"""Validate guides/achievement/<series_id>-<series>/<achievement_id>.md cards,
keep guides/achievement/index.json & README.md in sync, and check guides/chests/
for privacy/status hygiene.

Usage:
    python scripts/validate_guides.py
    python scripts/validate_guides.py --rebuild-index
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
import urllib.parse
from collections import Counter, defaultdict

ROOT = pathlib.Path(__file__).resolve().parent.parent
GUIDES_ROOT = ROOT / "guides"
GUIDES_DIR = GUIDES_ROOT / "achievement"
CHESTS_DIR = GUIDES_ROOT / "chests"

SERIES_MAP = {
    "401": "我，开拓者",
    "402": "流光遗痕",
    "403": "通往群星的轨道",
    "404": "众秘探奇",
    "405": "与你同行的回忆",
    "406": "不屈者的荣光",
    "407": "战意奔涌",
    "408": "瞬息欢愉",
    "409": "果壳中的宇宙",
}

DIFFICULTY_ORDER = [
    "L1-简单",
    "L2-中等",
    "L3-困难",
    "L4-特殊受限",
]
DIFFICULTY_SET = set(DIFFICULTY_ORDER)

DIFFICULTY_DESC = {
    "L1-简单": "单点直达、纯对话、一键演奏或常规 0 体力速通（1–3 分钟稳拿）",
    "L2-中等": "多点跑图、多楼层解谜、特定配队控伤、0 体力支援战斗或常规小游戏",
    "L3-困难": "高精度小游戏、2D 实时跳跳乐、3D 机巧鸟、高难多阶段控伤或模拟宇宙长局规划（推荐配合 `scripts/tools/` 与 `scripts/tasks/`）",
    "L4-特殊受限": "现实跨日刷新、极低概率 RNG、非 0 体力常驻入口或需好友实时互动",
}

AUTOMATION_SET = {"nav", "combat", "script", "hybrid", "manual"}
REQUIRED_KEYS = (
    "id",
    "title",
    "series",
    "series_id",
    "difficulty",
    "verified",
    "hidden",
    "automation",
    "scripts",
    "bvids",
)
CHEST_REQUIRED_KEYS = (
    "planet",
    "map",
    "version",
    "chests_total",
    "verified",
    "scripts",
    "bvids",
)

FORBIDDEN_PATTERNS = [
    (r"(?:UID|uid)\s*[:：]?\s*`?\d{9}`?", "个人 UID"),
    (r"BaiduSyncdisk", "本机网盘路径"),
    (r"[A-Za-z]:\\Game", "本机游戏绝对路径"),
    (r"[A-Za-z]:\\Users", "本机用户绝对路径"),
    (r"202\d-\d\d-\d\d", "会话日期记录"),
    (r"✅\s*已完成", "个人完成态勾选"),
    (r"\[x\]", "个人完成勾选框"),
]

PRIVACY_PATTERNS_FILE = ROOT / ".privacy-patterns"
_EXTRA_FORBIDDEN_CACHE: list[tuple[str, str]] | None = None


def _load_extra_forbidden() -> list[tuple[str, str]]:
    """Optionally load personal sensitive regexes from gitignored .privacy-patterns."""
    global _EXTRA_FORBIDDEN_CACHE
    if _EXTRA_FORBIDDEN_CACHE is None:
        items: list[tuple[str, str]] = []
        if PRIVACY_PATTERNS_FILE.exists():
            for raw in PRIVACY_PATTERNS_FILE.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if line and not line.startswith("#"):
                    items.append((line, "本地自定义敏感词"))
        _EXTRA_FORBIDDEN_CACHE = items
    return _EXTRA_FORBIDDEN_CACHE

LEGACY_FLAT_GUIDES = [
    "erxiang-misc.md",
    "penacony-misc.md",
    "penacony-part2.md",
    "luofu-misc.md",
    "new-wave-1.md",
    "minigames.md",
    "seclusion-zone.md",
    "party-car.md",
    "misc-worlds.md",
    "quick-gems.md",
    "support-combat.md",
    "swarm-disaster.md",
    "simulated-universe.md",
    "non-su-batch2.md",
    "paperfold-university.md",
    "erxiang-melody.md",
]


def parse_scalar_or_list(raw: str):
    val = raw.strip()
    if val == "true":
        return True
    if val == "false":
        return False
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        try:
            parsed = json.loads(val)
            if isinstance(parsed, list):
                return parsed
        except json.JSONDecodeError:
            pass
        return [item.strip().strip('"').strip("'") for item in inner.split(",") if item.strip()]
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        try:
            return json.loads(val) if val.startswith('"') else val[1:-1]
        except json.JSONDecodeError:
            return val[1:-1]
    return val


def parse_frontmatter(text: str) -> tuple[dict | None, str, list[str]]:
    errors: list[str] = []
    if not text.startswith("---\n") and not text.startswith("---\r\n"):
        return None, text, ["缺少 YAML frontmatter 开头 `---`"]
    lines = text.splitlines()
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return None, text, ["YAML frontmatter 未闭合（缺少结束 `---`）"]

    meta: dict = {}
    for line_no, raw_line in enumerate(lines[1:end_idx], start=2):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            errors.append(f"frontmatter 第 {line_no} 行格式无效: {raw_line}")
            continue
        key, val = line.split(":", 1)
        meta[key.strip()] = parse_scalar_or_list(val)

    body = "\n".join(lines[end_idx + 1 :]).strip()
    return meta, body, errors


def check_forbidden(rel_label: str, text: str) -> list[str]:
    errs: list[str] = []
    for pat, label in list(FORBIDDEN_PATTERNS) + _load_extra_forbidden():
        m = re.search(pat, text)
        if m:
            errs.append(f"{rel_label}: 包含禁止内容（{label}: `{m.group(0)}`）")
    for old_name in LEGACY_FLAT_GUIDES:
        if old_name in text:
            errs.append(f"{rel_label}: 包含已移除的旧扁平攻略引用 `{old_name}`")
    if "\u00a0" in text:
        errs.append(f"{rel_label}: 包含不间断空格 U+00A0，请替换为普通空格")
    return errs


def check_relative_links(md_path: pathlib.Path, rel_label: str, text: str) -> list[str]:
    errs: list[str] = []
    # Strip fenced code blocks before scanning links
    cleaned = re.sub(r"```[\s\S]*?```", "", text)
    for m in re.finditer(r"\[[^\]]*\]\(([^)]+)\)", cleaned):
        target = m.group(1).strip()
        if not target or target.startswith(("http://", "https://", "file://", "#", "mailto:")) or "<" in target:
            continue
        target_path = target.split("#", 1)[0].strip()
        if not target_path:
            continue
        resolved = (md_path.parent / urllib.parse.unquote(target_path)).resolve()
        if not resolved.exists():
            errs.append(f"{rel_label}: 相对链接目标不存在 `{target}`")
    return errs


CHESTS_TABLE_START = "<!-- CHESTS-TABLE-START -->"
CHESTS_TABLE_END = "<!-- CHESTS-TABLE-END -->"


def render_chests_table(chest_entries: list[dict]) -> str:
    lines = [
        "| 星球 / 区域 | 星球通用知识 | 子地图 | 战利品总数 | 特殊收集物 | 验证状态 | 攻略文档 |",
        "| --- | --- | --- | :---: | --- | :---: | --- |",
    ]
    if not chest_entries:
        lines.append("| — | — | 待补充 | — | — | — | — |")
    else:
        for e in chest_entries:
            planet = e["planet"]
            ov_path = CHESTS_DIR / planet / "_overview.md"
            ov_cell = f"[_overview.md]({planet}/_overview.md)" if ov_path.exists() else "—"
            extra_list = e.get("extra_collectibles") or []
            extra_cell = "、".join(extra_list) if extra_list else "—"
            ver = "✅ 实机验证通关" if e.get("verified") else "🟡 视频核对"
            fname = e["path"].split("/")[-1]
            lines.append(
                f"| `{planet}` | {ov_cell} | {e['map']} | `{e['chests_total']}` | {extra_cell} | {ver} | [{fname}]({e['path']}) |"
            )
    return "\n".join(lines)


def sync_chests_readme_table(chest_entries: list[dict]) -> bool:
    readme_p = CHESTS_DIR / "README.md"
    if not readme_p.exists():
        return False
    text = readme_p.read_text(encoding="utf-8")
    if CHESTS_TABLE_START not in text or CHESTS_TABLE_END not in text:
        return False
    table_md = render_chests_table(chest_entries)
    new_text = re.sub(
        re.escape(CHESTS_TABLE_START) + r"[\s\S]*?" + re.escape(CHESTS_TABLE_END),
        f"{CHESTS_TABLE_START}\n{table_md}\n{CHESTS_TABLE_END}",
        text,
        count=1,
    )
    if new_text != text:
        readme_p.write_text(new_text, encoding="utf-8")
        return True
    return False


def validate_chests(errors: list[str], warnings: list[str]) -> list[dict]:
    chest_entries: list[dict] = []
    if not CHESTS_DIR.exists():
        return chest_entries

    for root_md in sorted(CHESTS_DIR.glob("*.md")):
        crel = root_md.relative_to(GUIDES_ROOT).as_posix()
        text = root_md.read_text(encoding="utf-8")
        errors.extend(check_forbidden(crel, text))
        if root_md.name != "README.md":
            errors.extend(check_relative_links(root_md, crel, text))
            errors.append(
                f"{crel}: guides/chests/ 根目录不允许放置散落地图攻略，请归类到 `<编号>-<星球名>/<子地图名>.md`"
            )

    for pdir in sorted(p for p in CHESTS_DIR.iterdir() if p.is_dir()):
        if not re.fullmatch(r"\d{2}-.+", pdir.name):
            errors.append(f"chests/{pdir.name}/: 星球目录命名必须符合 `<两位编号>-<星球名>`（如 `06-二相乐园`）")
            continue

        for cmd in sorted(pdir.glob("*.md")):
            crel = cmd.relative_to(GUIDES_ROOT).as_posix()
            text = cmd.read_text(encoding="utf-8")
            errors.extend(check_forbidden(crel, text))
            errors.extend(check_relative_links(cmd, crel, text))

            if cmd.name == "_overview.md":
                if len(text.strip()) < 30:
                    errors.append(f"{crel}: 星球通用说明内容过短")
                continue

            meta, body, fm_errors = parse_frontmatter(text)
            for fe in fm_errors:
                errors.append(f"{crel}: {fe}")
            if meta is None:
                continue

            for key in CHEST_REQUIRED_KEYS:
                if key not in meta:
                    errors.append(f"{crel}: 缺少必填字段 `{key}`")

            planet = str(meta.get("planet", "")).strip()
            map_name = str(meta.get("map", "")).strip()
            version = str(meta.get("version", "")).strip()
            chests_total = meta.get("chests_total")
            verified = meta.get("verified")
            scripts = meta.get("scripts", [])
            bvids = meta.get("bvids", [])
            extra = meta.get("extra_collectibles", [])

            ct_int = 0
            if planet != pdir.name:
                errors.append(f"{crel}: frontmatter planet `{planet}` 应与目录名 `{pdir.name}` 一致")
            if not map_name:
                errors.append(f"{crel}: map 不能为空")
            try:
                ct_int = int(chests_total)
                if ct_int < 0:
                    raise ValueError
            except (TypeError, ValueError):
                errors.append(f"{crel}: chests_total `{chests_total}` 必须为非负整数")
            if not isinstance(verified, bool):
                errors.append(f"{crel}: verified 必须为布尔值 true/false")
            if not isinstance(scripts, list):
                errors.append(f"{crel}: scripts 必须为列表")
            else:
                for sp in scripts:
                    if not (ROOT / sp).exists():
                        warnings.append(f"{crel}: 引用的脚本路径不存在 `{sp}`")
            if not isinstance(bvids, list):
                errors.append(f"{crel}: bvids 必须为列表")
            else:
                for bv in bvids:
                    if not re.fullmatch(r"BV[0-9A-Za-z]+", str(bv)):
                        errors.append(f"{crel}: 非法 BV 号 `{bv}`")
            if extra and not isinstance(extra, list):
                errors.append(f"{crel}: extra_collectibles 必须为列表")
            if len(body) < 30:
                errors.append(f"{crel}: 正文过短（{len(body)} chars）")
            if not body.startswith("# "):
                errors.append(f"{crel}: 正文应以 `# <标题>` 开头")

            chest_entries.append(
                {
                    "planet": planet,
                    "map": map_name,
                    "version": version,
                    "chests_total": ct_int,
                    "extra_collectibles": [str(x) for x in extra] if isinstance(extra, list) else [],
                    "verified": bool(verified),
                    "scripts": list(scripts) if isinstance(scripts, list) else [],
                    "bvids": list(bvids) if isinstance(bvids, list) else [],
                    "path": f"{pdir.name}/{cmd.name}",
                }
            )

    chest_entries.sort(key=lambda e: (e["planet"], e["path"]))
    return chest_entries


def build_index_entries(cards: list[dict]) -> list[dict]:
    diff_rank = {d: i for i, d in enumerate(DIFFICULTY_ORDER)}
    ordered = sorted(
        cards,
        key=lambda c: (c["series_id"], diff_rank.get(c["difficulty"], 99), c["id"]),
    )
    entries = []
    for c in ordered:
        entry = {
            "id": c["id"],
            "title": c["title"],
            "series": c["series"],
            "series_id": c["series_id"],
            "difficulty": c["difficulty"],
            "verified": c["verified"],
            "hidden": c["hidden"],
            "automation": c["automation"],
            "scripts": c["scripts"],
            "bvids": c["bvids"],
            "path": c["path"],
        }
        if c.get("related"):
            entry["related"] = c["related"]
        entries.append(entry)
    return entries


def render_guides_readme(entries: list[dict]) -> str:
    diff_counts = Counter(e["difficulty"] for e in entries)
    verified_total = sum(1 for e in entries if e.get("verified"))
    unverified_total = len(entries) - verified_total
    script_cards_total = sum(1 for e in entries if e.get("scripts"))
    by_series: dict[str, list[dict]] = defaultdict(list)
    for e in entries:
        folder = f"{e['series_id']}-{e['series']}"
        by_series[folder].append(e)

    lines = [
        "# 公共成就攻略卡片库（`guides/achievement/`）",
        "",
        "本目录采用 **「按星铁官方成就大类分文件夹 + 一成就一 Markdown 卡片 + 难度分级 + 实机验证状态 + 脚本直链」** 结构，完全无状态（不含个人账号完成勾选），方便 AI 按成就 ID 精准读取与社区多人零冲突共建。",
        "",
        f"- **实机验证覆盖**：✅ 实机验证通关 **{verified_total}** 条 / 🟡 仅视频核对·待实机验证 **{unverified_total}** 条（共 **{len(entries)}** 条，其中 **{script_cards_total}** 条已挂载自动化脚本）",
        "",
        "## 难度分级标准",
        "",
        "| 分级 | 数量 | 含义与执行建议 |",
        "| --- | :---: | --- |",
    ]
    for d in DIFFICULTY_ORDER:
        lines.append(f"| `{d}` | **{diff_counts.get(d, 0)}** | {DIFFICULTY_DESC[d]} |")

    lines.extend(
        [
            "",
            f"## 官方大类目录总览（共 **{len(entries)}** 条独立成就卡片）",
            "",
            "| 官方系列目录 | 卡片数 | 实机验证（已通 / 待验） | 通用规划 | 难度分布（L1 / L2 / L3 / L4） |",
            "| --- | :---: | :---: | --- | :---: |",
        ]
    )

    for folder in sorted(by_series.keys()):
        items = by_series[folder]
        overview_path = GUIDES_DIR / folder / "_overview.md"
        overview_cell = f"[_overview.md]({folder}/_overview.md)" if overview_path.exists() else "—"
        dc = Counter(x["difficulty"] for x in items)
        dist = " / ".join(str(dc.get(d, 0)) for d in DIFFICULTY_ORDER)
        v_ok = sum(1 for x in items if x.get("verified"))
        v_todo = len(items) - v_ok
        lines.append(f"| `{folder}/` | **{len(items)}** | ✅ {v_ok} / 🟡 {v_todo} | {overview_cell} | {dist} |")

    lines.extend(
        [
            "",
            "> 机器可读全量索引见 [index.json](index.json)；新增/修改卡片后请运行 `python scripts/validate_guides.py --rebuild-index` 自动校验并同步索引与本页（新卡片模板见 [templates/guide-card.md](../../templates/guide-card.md)）。",
            "",
            "---",
            "",
        ]
    )

    for folder in sorted(by_series.keys()):
        items = by_series[folder]
        lines.append(f"## {folder}（{len(items)} 条）")
        lines.append("")
        lines.append("| ID | 成就名 | 难度 | 验证 | 隐藏 | 自动化 | 关联脚本 | 卡片 |")
        lines.append("| --- | --- | :---: | :---: | :---: | :---: | --- | --- |")
        for e in items:
            hid = "🔒" if e["hidden"] else "公开"
            ver = "✅ 已验证" if e.get("verified") else "🟡 待实机"
            rel = e["path"]
            fname = rel.split("/")[-1]
            sc_list = e.get("scripts") or []
            sc_cell = (
                " / ".join(f"[`{s.split('/')[-1]}`](../../{s})" for s in sc_list)
                if sc_list
                else "—"
            )
            lines.append(
                f"| `{e['id']}` | {e['title']} | `{e['difficulty']}` | {ver} | {hid} | `{e['automation']}` | {sc_cell} | [{fname}]({rel}) |"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def validate_all(rebuild_index: bool = False) -> int:
    errors: list[str] = []
    warnings: list[str] = []

    if not GUIDES_DIR.exists():
        print("ERROR: guides/achievement/ directory not found", file=sys.stderr)
        return 1

    # Check top-level guides/README.md (forbidden check first; link check runs after rebuild)
    top_readme = GUIDES_ROOT / "README.md"
    if top_readme.exists():
        top_text = top_readme.read_text(encoding="utf-8")
        errors.extend(check_forbidden("guides/README.md", top_text))
    chest_entries = validate_chests(errors, warnings)
    chest_guides_count = len(chest_entries)

    # Reject stray root-level .md files in guides/achievement/ other than README.md
    for root_md in sorted(GUIDES_DIR.glob("*.md")):
        if root_md.name != "README.md":
            errors.append(
                f"achievement/{root_md.name}: guides/achievement/ 根目录不允许放置散落攻略，请归类到 `<series_id>-<series>/<id>.md`"
            )

    series_dirs = sorted(p for p in GUIDES_DIR.iterdir() if p.is_dir())
    cards: list[dict] = []
    seen_ids: set[str] = set()

    for sdir in series_dirs:
        m = re.fullmatch(r"(40[1-9])-(.+)", sdir.name)
        if not m:
            errors.append(f"{sdir.name}/: 目录命名必须符合 `<series_id>-<官方系列名>`")
            continue
        dir_sid, dir_sname = m.group(1), m.group(2)
        expected_sname = SERIES_MAP.get(dir_sid)
        if expected_sname != dir_sname:
            errors.append(f"{sdir.name}/: 系列名不匹配官方定义，应为 `{dir_sid}-{expected_sname}`")

        for md_path in sorted(sdir.glob("*.md")):
            rel = md_path.relative_to(GUIDES_DIR).as_posix()
            text = md_path.read_text(encoding="utf-8")
            errors.extend(check_forbidden(rel, text))
            errors.extend(check_relative_links(md_path, f"achievement/{rel}", text))

            if md_path.name == "_overview.md":
                if len(text.strip()) < 30:
                    errors.append(f"{rel}: 通用说明内容过短")
                continue

            if not re.fullmatch(r"40[1-9]\d{4}\.md", md_path.name):
                errors.append(f"{rel}: 卡片文件名必须为 `<7位成就ID>.md`")
                continue

            file_id = md_path.stem
            meta, body, fm_errors = parse_frontmatter(text)
            for fe in fm_errors:
                errors.append(f"{rel}: {fe}")
            if meta is None:
                continue

            for key in REQUIRED_KEYS:
                if key not in meta:
                    errors.append(f"{rel}: 缺少必填字段 `{key}`")

            cid = str(meta.get("id", ""))
            sid = str(meta.get("series_id", ""))
            sname = str(meta.get("series", ""))
            title = str(meta.get("title", "")).strip()
            diff = str(meta.get("difficulty", ""))
            verified = meta.get("verified")
            auto = str(meta.get("automation", ""))
            hidden = meta.get("hidden")
            scripts = meta.get("scripts", [])
            bvids = meta.get("bvids", [])
            related = meta.get("related", [])

            if cid != file_id:
                errors.append(f"{rel}: frontmatter id `{cid}` 与文件名 `{file_id}` 不一致")
            if cid in seen_ids:
                errors.append(f"{rel}: 重复的成就 ID `{cid}`")
            seen_ids.add(cid)

            if not title:
                errors.append(f"{rel}: title 不能为空")
            if sid != dir_sid or (cid and sid != cid[:3]):
                errors.append(f"{rel}: series_id `{sid}` 与目录 `{dir_sid}` 或成就 ID 前缀不一致")
            if sname != expected_sname:
                errors.append(f"{rel}: series `{sname}` 应为 `{expected_sname}`")
            if diff not in DIFFICULTY_SET:
                errors.append(f"{rel}: difficulty `{diff}` 必须是 {DIFFICULTY_ORDER} 之一")
            if not isinstance(verified, bool):
                errors.append(f"{rel}: verified 必须为布尔值 true/false")
            if auto not in AUTOMATION_SET:
                errors.append(f"{rel}: automation `{auto}` 必须是 {sorted(AUTOMATION_SET)} 之一")
            if not isinstance(hidden, bool):
                errors.append(f"{rel}: hidden 必须为布尔值 true/false")
            if not isinstance(scripts, list):
                errors.append(f"{rel}: scripts 必须为列表")
            else:
                for sp in scripts:
                    if not (ROOT / sp).exists():
                        warnings.append(f"{rel}: 引用的脚本路径不存在 `{sp}`")
                if scripts and "### 关联自动化脚本与用法" not in body:
                    errors.append(f"{rel}: YAML 已声明 scripts，但正文缺少 `### 关联自动化脚本与用法` 小节")
            if not isinstance(bvids, list):
                errors.append(f"{rel}: bvids 必须为列表")
            else:
                for bv in bvids:
                    if not re.fullmatch(r"BV[0-9A-Za-z]+", str(bv)):
                        errors.append(f"{rel}: 非法 BV 号 `{bv}`")
            if related and not isinstance(related, list):
                errors.append(f"{rel}: related 必须为列表")

            if len(body) < 30:
                errors.append(f"{rel}: 正文过短（{len(body)} chars）")
            if not body.startswith("# "):
                errors.append(f"{rel}: 正文应以 `# <成就名>（\\`<ID>\\`）` 开头")

            card = {
                "id": cid,
                "title": title,
                "series": sname,
                "series_id": sid,
                "difficulty": diff,
                "verified": bool(verified),
                "hidden": bool(hidden),
                "automation": auto,
                "scripts": list(scripts) if isinstance(scripts, list) else [],
                "bvids": list(bvids) if isinstance(bvids, list) else [],
                "path": rel,
            }
            if isinstance(related, list) and related:
                card["related"] = [str(r) for r in related]
            cards.append(card)

    entries = build_index_entries(cards)
    index_path = GUIDES_DIR / "index.json"
    readme_path = GUIDES_DIR / "README.md"
    chests_index_path = CHESTS_DIR / "index.json"

    if rebuild_index:
        index_path.write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        readme_path.write_text(render_guides_readme(entries), encoding="utf-8")
        if CHESTS_DIR.exists():
            chests_index_path.write_text(
                json.dumps(chest_entries, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            sync_chests_readme_table(chest_entries)
    else:
        if not index_path.exists():
            errors.append("guides/achievement/index.json 不存在，请运行 `python scripts/validate_guides.py --rebuild-index`")
        else:
            try:
                cur_index = json.loads(index_path.read_text(encoding="utf-8"))
                if cur_index != entries:
                    errors.append("guides/achievement/index.json 与当前卡片不一致，请运行 `python scripts/validate_guides.py --rebuild-index`")
            except json.JSONDecodeError as exc:
                errors.append(f"guides/achievement/index.json 解析失败: {exc}")
        if readme_path.exists():
            rtext = readme_path.read_text(encoding="utf-8")
            errors.extend(check_forbidden("achievement/README.md", rtext))
            errors.extend(check_relative_links(readme_path, "achievement/README.md", rtext))
        else:
            errors.append("guides/achievement/README.md 不存在，请运行 `python scripts/validate_guides.py --rebuild-index`")

        if CHESTS_DIR.exists():
            if not chests_index_path.exists():
                errors.append("guides/chests/index.json 不存在，请运行 `python scripts/validate_guides.py --rebuild-index`")
            else:
                try:
                    cur_chests = json.loads(chests_index_path.read_text(encoding="utf-8"))
                    if cur_chests != chest_entries:
                        errors.append("guides/chests/index.json 与当前宝箱攻略不一致，请运行 `python scripts/validate_guides.py --rebuild-index`")
                except json.JSONDecodeError as exc:
                    errors.append(f"guides/chests/index.json 解析失败: {exc}")

    # Verify links in top-level & chests README after index files have been generated
    if top_readme.exists():
        errors.extend(check_relative_links(top_readme, "guides/README.md", top_readme.read_text(encoding="utf-8")))
    chests_readme_path = CHESTS_DIR / "README.md"
    if chests_readme_path.exists():
        errors.extend(
            check_relative_links(
                chests_readme_path,
                "chests/README.md",
                chests_readme_path.read_text(encoding="utf-8"),
            )
        )

    diff_counts = Counter(e["difficulty"] for e in entries)
    series_counts = Counter(f"{e['series_id']}-{e['series']}" for e in entries)
    summary = {
        "ok": len(errors) == 0,
        "total_cards": len(entries),
        "chest_guides": chest_guides_count,
        "verified_true": sum(1 for e in entries if e.get("verified")),
        "verified_false": sum(1 for e in entries if not e.get("verified")),
        "cards_with_scripts": sum(1 for e in entries if e.get("scripts")),
        "by_difficulty": {d: diff_counts.get(d, 0) for d in DIFFICULTY_ORDER},
        "by_series": dict(sorted(series_counts.items())),
        "rebuilt_index": rebuild_index,
        "warnings": warnings,
        "errors": errors,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate HSR achievement guide cards and index.")
    parser.add_argument(
        "--rebuild-index",
        action="store_true",
        help="Regenerate guides/achievement/index.json and guides/achievement/README.md from all cards.",
    )
    args = parser.parse_args()
    return validate_all(rebuild_index=args.rebuild_index)


if __name__ == "__main__":
    raise SystemExit(main())
