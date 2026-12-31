#!/usr/bin/env node
/**
 * Sync or import Honkai: Star Rail personal achievements and cross-match with
 * `guides/achievement/<series_id>-<series>/<achievement_id>.md` cards (sorted by difficulty).
 * Zero external npm dependencies (requires Node.js 20+ native fetch).
 *
 * Usage:
 *   node scripts/sync_achievements.mjs --cookie path/to/mys-cookie.txt [--init-status]
 *   node scripts/sync_achievements.mjs --from-json path/to/exported.json [--init-status]
 *   node scripts/sync_achievements.mjs --scan-guides-only
 *
 * Outputs (all gitignored under progress/):
 *   - progress/achievements.json        (normalized snapshot when syncing/importing)
 *   - progress/unfinished-matched.md    (unfinished list cross-matched against guides/achievement/ by difficulty)
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { DEFAULT_COOKIE_FILE, DEFAULT_STOKEN_FILE, refreshCookieFromSToken } from './mys_login.mjs'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const ROOT = path.dirname(__dirname)
const GUIDES_DIR = path.join(ROOT, 'guides', 'achievement')
const PROGRESS_DIR = path.join(ROOT, 'progress')

const UA =
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'

const SERIES_BY_PREFIX = {
  '401': '我，开拓者',
  '402': '流光遗痕',
  '403': '通往群星的轨道',
  '404': '众秘探奇',
  '405': '与你同行的回忆',
  '406': '不屈者的荣光',
  '407': '战意奔涌',
  '408': '瞬息欢愉',
  '409': '果壳中的宇宙',
}

const DIFFICULTY_ORDER = ['L1-简单', 'L2-中等', 'L3-困难', 'L4-特殊受限']
const DIFFICULTY_RANK = Object.fromEntries(DIFFICULTY_ORDER.map((d, i) => [d, i]))

function parseArgs(argv) {
  const opts = {
    cookieFile: process.env.MYS_COOKIE_FILE || '',
    stokenFile: process.env.MYS_STOKEN_FILE || DEFAULT_STOKEN_FILE,
    fromJson: '',
    initStatus: false,
    scanGuidesOnly: false,
    outDir: PROGRESS_DIR,
  }
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    if (a === '--cookie') opts.cookieFile = argv[++i] || ''
    else if (a === '--stoken') opts.stokenFile = path.resolve(ROOT, argv[++i] || 'mys-stoken.json')
    else if (a === '--from-json') opts.fromJson = argv[++i] || ''
    else if (a === '--out-dir') opts.outDir = path.resolve(ROOT, argv[++i] || 'progress')
    else if (a === '--init-status') opts.initStatus = true
    else if (a === '--scan-guides-only') opts.scanGuidesOnly = true
    else if (a === '--help' || a === '-h') {
      console.log(
        [
          'Usage:',
          '  node scripts/sync_achievements.mjs [--cookie <cookie.txt>] [--init-status]',
          '  node scripts/sync_achievements.mjs --from-json <file.json> [--init-status]',
          '  node scripts/sync_achievements.mjs --scan-guides-only',
          '',
          'Note: When mys-stoken.json exists (created via `node scripts/mys_login.mjs`),',
          'expired cookies are refreshed automatically without re-scanning.',
        ].join('\n')
      )
      process.exit(0)
    }
  }
  return opts
}

function parseFrontmatter(content) {
  const m = content.match(/^---\r?\n([\s\S]*?)\r?\n---/)
  if (!m) return {}
  const meta = {}
  for (const rawLine of m[1].split(/\r?\n/)) {
    const line = rawLine.trim()
    if (!line || line.startsWith('#')) continue
    const colon = line.indexOf(':')
    if (colon <= 0) continue
    const key = line.slice(0, colon).trim()
    let val = line.slice(colon + 1).trim()
    if (val === 'true') meta[key] = true
    else if (val === 'false') meta[key] = false
    else if (val.startsWith('[') && val.endsWith(']')) {
      try {
        meta[key] = JSON.parse(val)
      } catch {
        meta[key] = []
      }
    } else if ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'"))) {
      meta[key] = val.slice(1, -1)
    } else {
      meta[key] = val
    }
  }
  return meta
}

function scanGuideCoverage() {
  /** Map<achievementId, { id, title, series, series_id, difficulty, hidden, automation, scripts, relPath }> */
  const idToCard = new Map()
  if (!fs.existsSync(GUIDES_DIR)) return idToCard

  for (const entry of fs.readdirSync(GUIDES_DIR, { withFileTypes: true })) {
    if (!entry.isDirectory() || !/^40[1-9]-/.test(entry.name)) continue
    const dirPath = path.join(GUIDES_DIR, entry.name)
    for (const file of fs.readdirSync(dirPath)) {
      if (!/^40[1-9]\d{4}\.md$/.test(file)) continue
      const fullPath = path.join(dirPath, file)
      const content = fs.readFileSync(fullPath, 'utf8')
      const meta = parseFrontmatter(content)
      const id = String(meta.id || file.replace(/\.md$/, ''))
      const seriesId = String(meta.series_id || id.slice(0, 3))
      const series = String(meta.series || SERIES_BY_PREFIX[seriesId] || '其他')
      const difficulty = DIFFICULTY_ORDER.includes(meta.difficulty) ? meta.difficulty : 'L2-中等'
      idToCard.set(id, {
        id,
        title: String(meta.title || id),
        series,
        series_id: seriesId,
        series_dir: entry.name,
        difficulty,
        verified: Boolean(meta.verified),
        hidden: Boolean(meta.hidden),
        automation: String(meta.automation || 'nav'),
        scripts: Array.isArray(meta.scripts) ? meta.scripts : [],
        relPath: `${entry.name}/${file}`,
      })
    }
  }
  return idToCard
}

function mergeCookies(existing, setCookies) {
  const map = new Map()
  for (const part of String(existing || '').split(';')) {
    const idx = part.indexOf('=')
    if (idx > 0) map.set(part.slice(0, idx).trim(), part.slice(idx + 1).trim())
  }
  for (const sc of setCookies || []) {
    const first = String(sc).split(';')[0]
    const idx = first.indexOf('=')
    if (idx > 0) map.set(first.slice(0, idx).trim(), first.slice(idx + 1).trim())
  }
  return [...map.entries()].map(([k, v]) => `${k}=${v}`).join('; ')
}

async function fetchJson(url, opts = {}) {
  const r = await fetch(url, opts)
  const setCookies = r.headers.getSetCookie?.() || []
  const j = await r.json()
  return { ok: r.ok, status: r.status, j, setCookies }
}

async function fetchFromMiYouShe(cookieFile) {
  if (!cookieFile || !fs.existsSync(cookieFile)) {
    throw new Error(`Cookie 文件不存在: ${cookieFile || '(未指定)'}`)
  }
  let cookie = fs.readFileSync(cookieFile, 'utf8').trim()
  if (!cookie) throw new Error('Cookie 文件为空')

  const baseHeaders = () => ({
    'User-Agent': UA,
    Referer: 'https://act.mihoyo.com/',
    Origin: 'https://act.mihoyo.com',
    Cookie: cookie,
  })

  const roleApis = [
    'https://act-api-takumi.mihoyo.com/binding/api/getUserGameRolesByCookie?game_biz=hkrpg_cn',
    'https://act-api-takumi.mihoyo.com/binding/api/getUserGameRolesByCookieToken',
    'https://api-takumi.mihoyo.com/binding/api/getUserGameRolesByCookie?game_biz=hkrpg_cn',
  ]
  let role = null
  for (const url of roleApis) {
    try {
      const res = await fetchJson(url, { headers: baseHeaders() })
      cookie = mergeCookies(cookie, res.setCookies)
      const found = (res.j?.data?.list || []).find((x) => String(x.game_biz || '').startsWith('hkrpg'))
      if (found) {
        role = found
        break
      }
    } catch {
      // try next endpoint
    }
  }
  if (!role) {
    throw new Error('未能获取到星穹铁道角色信息，请确认 Cookie 为已登录米游社网页会话且未过期。')
  }

  const badge = await fetchJson('https://act-api-takumi.mihoyo.com/common/badge/v1/login/account', {
    method: 'POST',
    headers: { ...baseHeaders(), 'Content-Type': 'application/json' },
    body: JSON.stringify({
      region: role.region,
      uid: role.game_uid,
      game_biz: role.game_biz,
    }),
  })
  cookie = mergeCookies(cookie, badge.setCookies)
  if (badge.j?.retcode !== 0) {
    throw new Error(`badge 游戏登录失败: retcode=${badge.j?.retcode} ${badge.j?.message || ''}`)
  }

  const params = new URLSearchParams({
    game_biz: role.game_biz,
    badge_region: role.region,
    badge_uid: String(role.badge_uid ?? role.game_uid),
    show_hide: 'true',
    need_all: 'true',
  })
  const ach = await fetchJson(
    `https://act-api-takumi.mihoyo.com/event/rpgcultivate/achievement/list?${params}`,
    { headers: baseHeaders() }
  )
  if (ach.j?.retcode !== 0) {
    throw new Error(`成就列表拉取失败: retcode=${ach.j?.retcode} ${ach.j?.message || ''}`)
  }

  return {
    fetched_at: new Date().toISOString(),
    role: {
      nickname: role.nickname || '',
      level: role.level || '',
      region: role.region || '',
      uid: role.game_uid || '',
    },
    series: ach.j.data?.achievement_series_list || [],
    list: ach.j.data?.achievement_list || [],
  }
}

function _isItemFinished(x) {
  if (typeof x.finished === 'boolean') return x.finished
  if (typeof x.completed === 'boolean') return x.completed
  if (typeof x.is_finished === 'boolean') return x.is_finished
  if (typeof x.status === 'number') return x.status >= 2
  if (typeof x.status === 'string') {
    return ['finished', 'completed', 'done', 'unlocked', '2', '3'].includes(x.status.toLowerCase())
  }
  return Boolean(x.timestamp && Number(x.timestamp) > 0)
}

function normalizeImportedJson(raw) {
  // 1. Official MiYouShe achievement API response
  if (raw?.data?.achievement_list) {
    return {
      fetched_at: new Date().toISOString(),
      role: raw.role || {},
      series: raw.data.achievement_series_list || [],
      list: raw.data.achievement_list || [],
    }
  }
  // 2. Normalized snapshot or UIAF / Cocogoat / StarRailTracker `{ info, list: [{ id, status, ... }] }`
  if (Array.isArray(raw?.list)) {
    const first = raw.list[0]
    const looksNormalized = first && typeof first === 'object' && 'finished' in first && 'title' in first
    if (looksNormalized) {
      return {
        fetched_at: raw.fetched_at || new Date().toISOString(),
        role: raw.role || {},
        series: Array.isArray(raw.series) ? raw.series : [],
        list: raw.list,
      }
    }
    const list = raw.list
      .filter((x) => x && (x.id !== undefined || x.achievement_id !== undefined))
      .map((x) => {
        const id = String(x.id ?? x.achievement_id)
        return {
          id,
          title: String(x.title || x.name || id),
          desc: String(x.desc || x.description || ''),
          finished: _isItemFinished(x),
          is_hide: Boolean(x.is_hide || x.hidden),
          sub_achievements: Array.isArray(x.sub_achievements) ? x.sub_achievements : [],
        }
      })
    return { fetched_at: new Date().toISOString(), role: raw.role || {}, series: [], list }
  }
  // 3. Finished-ID-list or ID-map exports (e.g. `{ finished: [4053035, ...] }` or `{ achievements: { "4053035": true } }`)
  const finishedIdsArr = Array.isArray(raw?.finished)
    ? raw.finished
    : Array.isArray(raw?.completed)
      ? raw.completed
      : Array.isArray(raw?.achievement_ids)
        ? raw.achievement_ids
        : null
  const idBoolMap =
    raw?.achievements && !Array.isArray(raw.achievements) && typeof raw.achievements === 'object'
      ? raw.achievements
      : null
  if (finishedIdsArr || idBoolMap) {
    const doneSet = new Set(
      finishedIdsArr
        ? finishedIdsArr.map((x) => String(x))
        : Object.entries(idBoolMap)
            .filter(([, v]) => Boolean(v))
            .map(([k]) => String(k))
    )
    // Cross-expand against all known cards in guides/achievement/ so unfinished guide cards appear cleanly
    const idToCard = scanGuideCoverage()
    const allIds = new Set([...doneSet, ...idToCard.keys()])
    const list = [...allIds].map((id) => {
      const card = idToCard.get(id)
      return {
        id,
        title: card?.title || id,
        desc: '',
        finished: doneSet.has(id),
        is_hide: Boolean(card?.hidden),
        sub_achievements: [],
      }
    })
    return { fetched_at: new Date().toISOString(), role: {}, series: [], list }
  }
  // 4. Generic array of achievement objects
  const arr = Array.isArray(raw) ? raw : Array.isArray(raw?.achievements) ? raw.achievements : null
  if (arr) {
    const list = arr
      .filter((x) => x && (x.id !== undefined || x.achievement_id !== undefined))
      .map((x) => {
        const id = String(x.id ?? x.achievement_id)
        return {
          id,
          title: String(x.title || x.name || id),
          desc: String(x.desc || x.description || ''),
          finished: _isItemFinished(x),
          is_hide: Boolean(x.is_hide || x.hidden),
          sub_achievements: Array.isArray(x.sub_achievements) ? x.sub_achievements : [],
        }
      })
    return { fetched_at: new Date().toISOString(), role: {}, series: [], list }
  }
  throw new Error(
    '无法识别的 JSON 格式：支持米游社成就接口 JSON、UIAF/椰羊/星穹工坊 `{list:[{id,status}]}`, `{finished:[...]}`, `{achievements:{id:bool}}` 或成就对象数组。'
  )
}

function extractUnfinished(normalized) {
  const subIds = new Set()
  for (const a of normalized.list) {
    for (const s of a.sub_achievements || []) subIds.add(String(s.id))
  }

  let totalCount = 0
  let finishedCount = 0
  const unfinished = []

  for (const a of normalized.list) {
    const id = String(a.id)
    if (subIds.has(id)) continue
    totalCount += 1
    const subs = a.sub_achievements || []
    const isDone = Boolean(a.finished) || subs.some((s) => Boolean(s.finished))
    if (isDone) {
      finishedCount += 1
    } else {
      const prefix = id.slice(0, 3)
      unfinished.push({
        id,
        title: String(a.title || id).replace(/\u00a0/g, ' '),
        series_id: prefix,
        series: SERIES_BY_PREFIX[prefix] || '其他',
        is_hide: Boolean(a.is_hide),
        desc: String(a.desc || a.hide_desc || '').replace(/<[^>]+>/g, '').replace(/\s+/g, ' ').trim(),
      })
    }
  }
  return { totalCount, finishedCount, unfinished }
}

function renderMatchedReport({ role, totalCount, finishedCount, unfinished }, idToCard) {
  const pct = totalCount ? ((finishedCount / totalCount) * 100).toFixed(1) : '0.0'
  const matched = []
  const unmatchedBySeries = new Map()

  for (const item of unfinished) {
    const card = idToCard.get(item.id)
    if (card) {
      matched.push({ ...item, card })
    } else {
      const key = `${item.series_id}-${item.series}`
      if (!unmatchedBySeries.has(key)) unmatchedBySeries.set(key, [])
      unmatchedBySeries.get(key).push(item)
    }
  }

  matched.sort((a, b) => {
    const dr = (DIFFICULTY_RANK[a.card.difficulty] ?? 99) - (DIFFICULTY_RANK[b.card.difficulty] ?? 99)
    if (dr !== 0) return dr
    if (a.series_id !== b.series_id) return a.series_id.localeCompare(b.series_id)
    return a.id.localeCompare(b.id)
  })

  const byDifficulty = new Map()
  for (const d of DIFFICULTY_ORDER) byDifficulty.set(d, [])
  for (const m of matched) {
    if (!byDifficulty.has(m.card.difficulty)) byDifficulty.set(m.card.difficulty, [])
    byDifficulty.get(m.card.difficulty).push(m)
  }

  const diffSummary = DIFFICULTY_ORDER.map((d) => `${d} ${byDifficulty.get(d).length}`).join(' / ')

  const lines = [
    '# 个人未完成成就与攻略匹配清单',
    '',
    `- **同步时间**：${new Date().toISOString().slice(0, 16).replace('T', ' ')}`,
    role?.uid ? `- **角色**：${role.nickname || '未命名'}（UID \`${role.uid}\`）` : '- **来源**：本地 JSON 导入',
    `- **当前进度**：\`${finishedCount} / ${totalCount}\`（${pct}%，剩余 **${unfinished.length}** 条）`,
    `- **已命中 \`guides/achievement/\` 现成攻略卡片**：**${matched.length}** 条（${diffSummary}）`,
    '',
    '## 一、仓库已有攻略的未完成成就（按难度分级 `L1 → L4` 优先推荐）',
    '',
  ]

  if (matched.length === 0) {
    lines.push(
      '- 当前未完成成就暂未命中 `guides/achievement/` 已有卡片，请按 `AGENTS.md §2` 运行 `node scripts/bili-guide.mjs "<成就名>"` 建卡并归档至 `guides/achievement/<系列目录>/<成就ID>.md`。',
      ''
    )
  } else {
    for (const d of DIFFICULTY_ORDER) {
      const items = byDifficulty.get(d)
      if (!items.length) continue
      lines.push(`### ${d}（${items.length} 条）`, '')
      lines.push('| ID | 成就名 | 官方系列 | 攻略验证 | 自动化 / 脚本 | 攻略卡片 | 说明 |')
      lines.push('| --- | --- | --- | :---: | --- | --- | --- |')
      for (const it of items) {
        const tag = it.is_hide ? '🔒 ' : ''
        const ver = it.card.verified ? '✅ 已实机验证' : '🟡 待实机'
        const sc = it.card.scripts.length
          ? `\`${it.card.automation}\` (${it.card.scripts.map((s) => `\`${s.split('/').pop()}\``).join(', ')})`
          : `\`${it.card.automation}\``
        const descShort = it.desc.length > 48 ? `${it.desc.slice(0, 48)}…` : it.desc
        lines.push(
          `| \`${it.id}\` | ${tag}**${it.title}** | ${it.series} | ${ver} | ${sc} | [${it.card.relPath}](../guides/achievement/${it.card.relPath}) | ${descShort} |`
        )
      }
      lines.push('')
    }
  }

  lines.push('## 二、尚未建卡的未完成成就（按官方系列分组）', '')
  for (const [seriesKey, items] of [...unmatchedBySeries.entries()].sort((a, b) => a[0].localeCompare(b[0]))) {
    lines.push(`### ${seriesKey}（${items.length} 条）`)
    for (const it of items) {
      const tag = it.is_hide ? '🔒 ' : ''
      lines.push(`- \`${it.id}\` ${tag}**${it.title}** — ${it.desc}`)
    }
    lines.push('')
  }

  return { markdown: lines.join('\n'), matchedCount: matched.length, matched, byDifficulty }
}

function maybeInitStatus(outDir, { role, totalCount, finishedCount, unfinished }, byDifficulty) {
  const statusPath = path.join(outDir, 'status.md')
  if (fs.existsSync(statusPath)) {
    const cur = fs.readFileSync(statusPath, 'utf8')
    const isTemplate = cur.includes('<你的UID>') || cur.includes('<已完成>')
    if (!isTemplate) return { updated: false, reason: 'status.md already contains real progress' }
  }
  const pct = totalCount ? ((finishedCount / totalCount) * 100).toFixed(1) : '0.0'

  const queueLines = []
  let idx = 1
  for (const d of DIFFICULTY_ORDER) {
    const items = byDifficulty.get(d) || []
    if (!items.length) continue
    // Group within each difficulty by official series dir
    const bySeries = new Map()
    for (const it of items) {
      const key = it.card.series_dir
      if (!bySeries.has(key)) bySeries.set(key, [])
      bySeries.get(key).push(it)
    }
    for (const [sdir, sitems] of bySeries.entries()) {
      const preview = sitems
        .slice(0, 4)
        .map((x) => `${x.title}(\`${x.id}\`)`)
        .join('、')
      queueLines.push(
        `${idx++}. **[\`${d}\`] \`guides/achievement/${sdir}/\`**（${sitems.length} 条）— ${preview}${sitems.length > 4 ? ' 等' : ''}`
      )
      if (idx > 12) break
    }
    if (idx > 12) break
  }

  const content = [
    '# 全局成就进度看板',
    '',
    `- **账号**：${role?.nickname || '本地导入账号'}${role?.uid ? `（UID \`${role.uid}\`）` : ''}`,
    `- **当前进度**：\`${finishedCount} / ${totalCount}\`（${pct}%，剩余 **${unfinished.length}** 条）`,
    `- **最后更新**：${new Date().toISOString().slice(0, 16).replace('T', ' ')}`,
    '- **完整匹配清单**：[unfinished-matched.md](unfinished-matched.md)',
    '',
    '## 近期优先待清队列（自动匹配 `guides/achievement/` 卡片，按难度 `L1 → L4` 排序）',
    ...(queueLines.length
      ? queueLines
      : ['1. 暂未命中已有攻略卡片，请从 `progress/unfinished-matched.md` 挑同系列/同地图成就先建卡。']),
    '',
    '## 最近会话记录',
    '- 待首次实机运行后追加 `progress/sessions/YYYY-MM-DD.md`',
    '',
  ].join('\n')

  fs.writeFileSync(statusPath, content, 'utf8')
  return { updated: true, path: statusPath }
}

async function main() {
  const opts = parseArgs(process.argv.slice(2))
  const idToCard = scanGuideCoverage()

  if (opts.scanGuidesOnly) {
    const byDifficulty = Object.fromEntries(DIFFICULTY_ORDER.map((d) => [d, 0]))
    const bySeries = {}
    let verifiedTrue = 0
    let cardsWithScripts = 0
    for (const card of idToCard.values()) {
      byDifficulty[card.difficulty] = (byDifficulty[card.difficulty] || 0) + 1
      bySeries[card.series_dir] = (bySeries[card.series_dir] || 0) + 1
      if (card.verified) verifiedTrue += 1
      if (card.scripts.length) cardsWithScripts += 1
    }
    console.log(
      JSON.stringify(
        {
          ok: true,
          mode: 'scan-guides-only',
          guide_achievement_ids: idToCard.size,
          verified_true: verifiedTrue,
          verified_false: idToCard.size - verifiedTrue,
          cards_with_scripts: cardsWithScripts,
          by_difficulty: byDifficulty,
          by_series: Object.fromEntries(Object.entries(bySeries).sort()),
        },
        null,
        2
      )
    )
    return
  }

  let normalized
  let cookieAutoRefreshed = false
  if (opts.fromJson) {
    const raw = JSON.parse(fs.readFileSync(opts.fromJson, 'utf8'))
    normalized = normalizeImportedJson(raw)
  } else {
    const cookiePath = opts.cookieFile || DEFAULT_COOKIE_FILE
    const hasStoken = Boolean(opts.stokenFile && fs.existsSync(opts.stokenFile))
    if (!fs.existsSync(cookiePath) && hasStoken) {
      await refreshCookieFromSToken({ stokenFile: opts.stokenFile, cookieFile: cookiePath })
      cookieAutoRefreshed = true
    }
    if (!fs.existsSync(cookiePath)) {
      console.error(
        '未找到 Cookie 或长效凭据：请先运行 `node scripts/mys_login.mjs` 手机扫码登录，或传入 --cookie / --from-json'
      )
      process.exit(1)
    }
    try {
      normalized = await fetchFromMiYouShe(cookiePath)
    } catch (err) {
      if (hasStoken && !cookieAutoRefreshed) {
        await refreshCookieFromSToken({ stokenFile: opts.stokenFile, cookieFile: cookiePath })
        cookieAutoRefreshed = true
        normalized = await fetchFromMiYouShe(cookiePath)
      } else {
        throw err
      }
    }
  }

  fs.mkdirSync(opts.outDir, { recursive: true })
  const achPath = path.join(opts.outDir, 'achievements.json')
  fs.writeFileSync(achPath, JSON.stringify(normalized, null, 2), 'utf8')

  const stats = extractUnfinished(normalized)
  const report = renderMatchedReport({ role: normalized.role, ...stats }, idToCard)
  const reportPath = path.join(opts.outDir, 'unfinished-matched.md')
  fs.writeFileSync(reportPath, report.markdown, 'utf8')

  let statusInfo = { updated: false, reason: 'pass --init-status to auto-populate blank status.md' }
  if (opts.initStatus) {
    statusInfo = maybeInitStatus(opts.outDir, { role: normalized.role, ...stats }, report.byDifficulty)
  }

  console.log(
    JSON.stringify(
      {
        ok: true,
        cookie_auto_refreshed: cookieAutoRefreshed,
        total: stats.totalCount,
        finished: stats.finishedCount,
        remaining: stats.unfinished.length,
        matched_in_guides: report.matchedCount,
        saved_json: path.relative(ROOT, achPath),
        saved_report: path.relative(ROOT, reportPath),
        status_init: statusInfo,
      },
      null,
      2
    )
  )
}

main().catch((err) => {
  console.error(JSON.stringify({ ok: false, error: String(err?.message || err) }))
  process.exit(1)
})
