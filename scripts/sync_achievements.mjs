#!/usr/bin/env node
/**
 * Sync or import Honkai: Star Rail personal achievements and cross-match with `guides/*.md`.
 * Zero external npm dependencies (requires Node.js 20+ native fetch).
 *
 * Usage:
 *   node scripts/sync_achievements.mjs --cookie path/to/mys-cookie.txt [--init-status]
 *   node scripts/sync_achievements.mjs --from-json path/to/exported.json [--init-status]
 *   node scripts/sync_achievements.mjs --scan-guides-only
 *
 * Outputs (all gitignored under progress/):
 *   - progress/achievements.json        (normalized snapshot when syncing/importing)
 *   - progress/unfinished-matched.md    (unfinished list cross-matched against guides/)
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const ROOT = path.dirname(__dirname)
const GUIDES_DIR = path.join(ROOT, 'guides')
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

function parseArgs(argv) {
  const opts = {
    cookieFile: process.env.MYS_COOKIE_FILE || '',
    fromJson: '',
    initStatus: false,
    scanGuidesOnly: false,
    outDir: PROGRESS_DIR,
  }
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    if (a === '--cookie') opts.cookieFile = argv[++i] || ''
    else if (a === '--from-json') opts.fromJson = argv[++i] || ''
    else if (a === '--out-dir') opts.outDir = path.resolve(ROOT, argv[++i] || 'progress')
    else if (a === '--init-status') opts.initStatus = true
    else if (a === '--scan-guides-only') opts.scanGuidesOnly = true
    else if (a === '--help' || a === '-h') {
      console.log(
        [
          'Usage:',
          '  node scripts/sync_achievements.mjs --cookie <cookie.txt> [--init-status]',
          '  node scripts/sync_achievements.mjs --from-json <file.json> [--init-status]',
          '  node scripts/sync_achievements.mjs --scan-guides-only',
        ].join('\n')
      )
      process.exit(0)
    }
  }
  return opts
}

function scanGuideCoverage() {
  /** Map<achievementId, Set<guideFilename>> */
  const idToGuides = new Map()
  if (!fs.existsSync(GUIDES_DIR)) return idToGuides
  const files = fs.readdirSync(GUIDES_DIR).filter((f) => f.endsWith('.md') && f !== 'README.md')
  const idRe = /\b(40[1-9]\d{4})\b/g
  for (const file of files) {
    const content = fs.readFileSync(path.join(GUIDES_DIR, file), 'utf8')
    let m
    while ((m = idRe.exec(content)) !== null) {
      const id = m[1]
      if (!idToGuides.has(id)) idToGuides.set(id, new Set())
      idToGuides.get(id).add(file)
    }
  }
  return idToGuides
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

function normalizeImportedJson(raw) {
  // Format 1: MiYouShe raw API response { retcode, data: { achievement_list, achievement_series_list } }
  if (raw?.data?.achievement_list) {
    return {
      fetched_at: new Date().toISOString(),
      role: raw.role || {},
      series: raw.data.achievement_series_list || [],
      list: raw.data.achievement_list || [],
    }
  }
  // Format 2: Already normalized { list, series }
  if (Array.isArray(raw?.list)) {
    return {
      fetched_at: raw.fetched_at || new Date().toISOString(),
      role: raw.role || {},
      series: Array.isArray(raw.series) ? raw.series : [],
      list: raw.list,
    }
  }
  // Format 3: Generic array of achievement objects [{ id, title/name, finished/completed/status, desc }]
  const arr = Array.isArray(raw) ? raw : Array.isArray(raw?.achievements) ? raw.achievements : null
  if (arr) {
    const list = arr
      .filter((x) => x && (x.id !== undefined || x.achievement_id !== undefined))
      .map((x) => {
        const id = String(x.id ?? x.achievement_id)
        const fin =
          typeof x.finished === 'boolean'
            ? x.finished
            : typeof x.completed === 'boolean'
              ? x.completed
              : typeof x.status === 'string'
                ? ['finished', 'completed', 'done', 'unlocked'].includes(x.status.toLowerCase())
                : Boolean(x.is_finished)
        return {
          id,
          title: String(x.title || x.name || id),
          desc: String(x.desc || x.description || ''),
          finished: fin,
          is_hide: Boolean(x.is_hide || x.hidden),
          sub_achievements: Array.isArray(x.sub_achievements) ? x.sub_achievements : [],
        }
      })
    return { fetched_at: new Date().toISOString(), role: {}, series: [], list }
  }
  throw new Error('无法识别的 JSON 格式：需要米游社成就接口返回 JSON、{list: [...]} 或成就对象数组。')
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
        title: String(a.title || id),
        series: SERIES_BY_PREFIX[prefix] || '其他',
        is_hide: Boolean(a.is_hide),
        desc: String(a.desc || a.hide_desc || '').replace(/<[^>]+>/g, '').replace(/\s+/g, ' ').trim(),
      })
    }
  }
  return { totalCount, finishedCount, unfinished }
}

function renderMatchedReport({ role, totalCount, finishedCount, unfinished }, idToGuides) {
  const pct = totalCount ? ((finishedCount / totalCount) * 100).toFixed(1) : '0.0'
  const byGuide = new Map()
  const unmatchedBySeries = new Map()

  for (const item of unfinished) {
    const guides = idToGuides.get(item.id)
    if (guides && guides.size > 0) {
      for (const g of guides) {
        if (!byGuide.has(g)) byGuide.set(g, [])
        byGuide.get(g).push(item)
      }
    } else {
      if (!unmatchedBySeries.has(item.series)) unmatchedBySeries.set(item.series, [])
      unmatchedBySeries.get(item.series).push(item)
    }
  }

  const matchedIds = new Set()
  for (const arr of byGuide.values()) for (const it of arr) matchedIds.add(it.id)

  const lines = [
    '# 个人未完成成就与攻略匹配清单',
    '',
    `- **同步时间**：${new Date().toISOString().slice(0, 16).replace('T', ' ')}`,
    role?.uid ? `- **角色**：${role.nickname || '未命名'}（UID \`${role.uid}\`）` : '- **来源**：本地 JSON 导入',
    `- **当前进度**：\`${finishedCount} / ${totalCount}\`（${pct}%，剩余 **${unfinished.length}** 条）`,
    `- **已命中 \`guides/\` 现成攻略**：**${matchedIds.size}** 条（可直接按地图分批执行）`,
    '',
    '## 一、仓库已有攻略的未完成成就（推荐优先清理）',
    '',
  ]

  if (byGuide.size === 0) {
    lines.push('- 当前未完成成就暂未命中 `guides/` 已有卡片，请按 `AGENTS.md §2` 运行 `node scripts/bili-guide.mjs "<成就名>"` 建卡。', '')
  } else {
    for (const [g, items] of [...byGuide.entries()].sort((a, b) => b[1].length - a[1].length)) {
      lines.push(`### [guides/${g}](../guides/${g})（${items.length} 条未完成）`)
      for (const it of items) {
        const tag = it.is_hide ? '🔒 ' : ''
        lines.push(`- \`${it.id}\` ${tag}**${it.title}**（${it.series}）— ${it.desc}`)
      }
      lines.push('')
    }
  }

  lines.push('## 二、尚未建卡的未完成成就（按系列分组）', '')
  for (const [series, items] of [...unmatchedBySeries.entries()].sort((a, b) => b[1].length - a[1].length)) {
    lines.push(`### ${series}（${items.length} 条）`)
    for (const it of items) {
      const tag = it.is_hide ? '🔒 ' : ''
      lines.push(`- \`${it.id}\` ${tag}**${it.title}** — ${it.desc}`)
    }
    lines.push('')
  }

  return { markdown: lines.join('\n'), matchedCount: matchedIds.size, byGuide }
}

function maybeInitStatus(outDir, { role, totalCount, finishedCount, unfinished }, byGuide) {
  const statusPath = path.join(outDir, 'status.md')
  if (fs.existsSync(statusPath)) {
    const cur = fs.readFileSync(statusPath, 'utf8')
    const isTemplate = cur.includes('<你的UID>') || cur.includes('<已完成>')
    if (!isTemplate) return { updated: false, reason: 'status.md already contains real progress' }
  }
  const pct = totalCount ? ((finishedCount / totalCount) * 100).toFixed(1) : '0.0'
  const topBatches = [...byGuide.entries()]
    .sort((a, b) => b[1].length - a[1].length)
    .slice(0, 8)
    .map(([g, items], idx) => `${idx + 1}. \`guides/${g}\`（${items.length} 条）— ${items.slice(0, 4).map((x) => x.title).join('、')}${items.length > 4 ? ' 等' : ''}`)

  const content = [
    '# 全局成就进度看板',
    '',
    `- **账号**：${role?.nickname || '本地导入账号'}${role?.uid ? `（UID \`${role.uid}\`）` : ''}`,
    `- **当前进度**：\`${finishedCount} / ${totalCount}\`（${pct}%，剩余 **${unfinished.length}** 条）`,
    `- **最后更新**：${new Date().toISOString().slice(0, 16).replace('T', ' ')}`,
    '- **完整匹配清单**：[unfinished-matched.md](unfinished-matched.md)',
    '',
    '## 近期优先待清队列（自动匹配 `guides/` 已有攻略）',
    ...(topBatches.length ? topBatches : ['1. 暂未命中已有攻略，请从 `progress/unfinished-matched.md` 挑同地图成就先建卡。']),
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
  const idToGuides = scanGuideCoverage()

  if (opts.scanGuidesOnly) {
    console.log(
      JSON.stringify(
        {
          ok: true,
          mode: 'scan-guides-only',
          guide_achievement_ids: idToGuides.size,
        },
        null,
        2
      )
    )
    return
  }

  let normalized
  if (opts.fromJson) {
    const raw = JSON.parse(fs.readFileSync(opts.fromJson, 'utf8'))
    normalized = normalizeImportedJson(raw)
  } else if (opts.cookieFile) {
    normalized = await fetchFromMiYouShe(opts.cookieFile)
  } else {
    console.error('请提供 --cookie <cookie文件路径> 或 --from-json <json路径>（查看帮助请传 --help）')
    process.exit(1)
  }

  fs.mkdirSync(opts.outDir, { recursive: true })
  const achPath = path.join(opts.outDir, 'achievements.json')
  fs.writeFileSync(achPath, JSON.stringify(normalized, null, 2), 'utf8')

  const stats = extractUnfinished(normalized)
  const report = renderMatchedReport({ role: normalized.role, ...stats }, idToGuides)
  const reportPath = path.join(opts.outDir, 'unfinished-matched.md')
  fs.writeFileSync(reportPath, report.markdown, 'utf8')

  let statusInfo = { updated: false, reason: 'pass --init-status to auto-populate blank status.md' }
  if (opts.initStatus) {
    statusInfo = maybeInitStatus(opts.outDir, { role: normalized.role, ...stats }, report.byGuide)
  }

  console.log(
    JSON.stringify(
      {
        ok: true,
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
