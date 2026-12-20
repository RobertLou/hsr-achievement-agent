#!/usr/bin/env node
/**
 * B站星穹铁道成就攻略快速三视频对照采集脚本（零浏览器依赖，3-8秒完成）
 *
 * 用法：
 *   node scripts/bili-guide.mjs "好大的气球"
 *   node scripts/bili-guide.mjs "沐浴之王" --count 3 --max-frames 15
 *   node scripts/bili-guide.mjs --bvid BV1hJyoYaE3U,BV1rN4y1q7aY
 *   node scripts/bili-guide.mjs "好大的气球" --cookie D:\path\to\bili-cookie.txt
 *
 * 原理（多源轻量并行采集）：
 *   1. WBI 签名搜索（先按精确成就名搜，若星铁结果不足 3 条自动补搜「星穹铁道 <成就名>」），
 *      过滤非星铁无关视频，按「单成就短视频优先 + 标题精确命中 + 不同 UP 主去重 + 播放量」挑前 N 个。
 *   2. 并行拉取每个视频的：
 *      - /x/web-interface/view           → 标题、UP主、时长、简介、分P列表、数据
 *      - /x/v2/reply/wbi/main            → UP主置顶评论 + 高赞前 15 条热评与热回（常含精确补充、换编队/前置与避坑）
 *      - /x/player/videoshot?index=1     → 官方 480x270 关键帧雪碧图 + 精确秒级时间戳，
 *                                          调用 crop-storyboard.py 裁切并打时间戳拼成一张紧凑关键帧总图
 *      - （可选，提供 BILI_COOKIE_FILE 或 --cookie 时自动解锁）：
 *        /x/web-interface/view/conclusion/get → B站官方 AI 总结与时间轴大纲
 *        /x/player/wbi/v2                     → CC / AI 字幕完整文稿
 *   3. 输出到 cache/bili/<成就名>/summary.md + 3 张带时间戳的关键帧拼图，供 Agent 一眼交叉核对。
 */

import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import { execFileSync } from 'node:child_process'

const ROOT = path.resolve(import.meta.dirname, '..')
const UA =
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
const BASE_HEADERS = { 'User-Agent': UA, Referer: 'https://www.bilibili.com/' }

const MIXIN_KEY_ENC_TAB = [
  46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
  33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
  61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
  36, 20, 34, 44, 52,
]

const HSR_RE =
  /崩铁|星穹铁道|星铁|崩坏：星穹铁道|崩坏:星穹铁道|隐藏成就|成就|折纸|匹诺康尼|翁法罗斯|禁闭舱段|空间站|黑塔|罗浮|仙舟|幽囚狱|竞锋舰|派对车厢|流梦礁|雅利洛|二相乐园|模拟宇宙|差分宇宙|黄金与机械|寰宇蝗灾|不可知域/i

function loadLocalConfigCookie() {
  const cfgPath = path.join(ROOT, 'config.local.json')
  if (!fs.existsSync(cfgPath)) return ''
  try {
    const cfg = JSON.parse(fs.readFileSync(cfgPath, 'utf8'))
    const raw = String(cfg?.bili_cookie_file || '').trim()
    if (!raw) return ''
    return path.isAbsolute(raw) ? raw : path.resolve(ROOT, raw)
  } catch {
    return ''
  }
}

function parseArgs(argv) {
  const opts = {
    query: '',
    bvids: [],
    count: 3,
    maxFrames: 15,
    cookieFile: process.env.BILI_COOKIE_FILE || loadLocalConfigCookie(),
  }
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    if (a === '--count') opts.count = Number(argv[++i] || 3)
    else if (a === '--max-frames') opts.maxFrames = Number(argv[++i] || 15)
    else if (a === '--cookie') opts.cookieFile = argv[++i] || ''
    else if (a === '--bvid') opts.bvids = (argv[++i] || '').split(',').map((s) => s.trim()).filter(Boolean)
    else if (a === '--help' || a === '-h') {
      console.log('Usage: node scripts/bili-guide.mjs "<成就名>" [--count 3] [--max-frames 15] [--bvid BV1,BV2] [--cookie path]')
      process.exit(0)
    } else if (!opts.query) opts.query = a
  }
  if (!opts.query && !opts.bvids.length) {
    console.error('请提供成就名或 --bvid，例如：node scripts/bili-guide.mjs "好大的气球"')
    process.exit(1)
  }
  return opts
}

function cleanHtml(s) {
  return String(s || '').replace(/<[^>]+>/g, '').replace(/&quot;/g, '"').replace(/&amp;/g, '&').trim()
}

function parseDuration(d) {
  if (typeof d === 'number') return d
  const parts = String(d || '0').split(':').map(Number)
  if (parts.length === 2) return parts[0] * 60 + parts[1]
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2]
  return Number(d) || 0
}

function fmtDur(sec) {
  sec = Math.max(0, Math.round(sec || 0))
  const m = Math.floor(sec / 60)
  const s = sec % 60
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
}

function safeDirName(s) {
  return String(s || 'bili-result').replace(/[\\/:*?"<>|]/g, '_').trim()
}

async function initSession(cookieFile) {
  let extraCookie = ''
  if (cookieFile && fs.existsSync(cookieFile)) {
    extraCookie = fs.readFileSync(cookieFile, 'utf8').trim()
  }
  const r0 = await fetch('https://www.bilibili.com/', { headers: BASE_HEADERS })
  const baseSet = (r0.headers.getSetCookie?.() || []).map((c) => c.split(';')[0])
  const mergedCookie = [extraCookie, ...baseSet].filter(Boolean).join('; ')
  const headers = { ...BASE_HEADERS, Cookie: mergedCookie }

  const nav = await (await fetch('https://api.bilibili.com/x/web-interface/nav', { headers })).json()
  const img = nav.data.wbi_img.img_url.split('/').pop().split('.')[0]
  const sub = nav.data.wbi_img.sub_url.split('/').pop().split('.')[0]
  const raw = img + sub
  const mixinKey = MIXIN_KEY_ENC_TAB.map((n) => raw[n]).join('').slice(0, 32)
  const isLogin = Boolean(nav.data?.isLogin)
  return { headers, mixinKey, isLogin }
}

function signWbi(params, mixinKey) {
  const p = { ...params, wts: Math.floor(Date.now() / 1000) }
  const qs = Object.keys(p)
    .sort()
    .map((k) => `${encodeURIComponent(k)}=${encodeURIComponent(String(p[k]).replace(/[!'()*]/g, ''))}`)
    .join('&')
  const w_rid = crypto.createHash('md5').update(qs + mixinKey).digest('hex')
  return `${qs}&w_rid=${w_rid}`
}

async function searchVideos(session, keyword, pageSize = 15) {
  const qs = signWbi({ search_type: 'video', keyword, page: 1, page_size: pageSize }, session.mixinKey)
  const r = await fetch(`https://api.bilibili.com/x/web-interface/wbi/search/type?${qs}`, {
    headers: session.headers,
  })
  const j = await r.json()
  if (j.code !== 0) throw new Error(`B站搜索失败 code=${j.code} ${j.message || ''}`)
  return (j.data?.result || []).map((v) => ({
    bvid: v.bvid,
    title: cleanHtml(v.title),
    author: v.author,
    duration: parseDuration(v.duration),
    play: Number(v.play) || 0,
    tag: String(v.tag || ''),
    desc: cleanHtml(v.description),
  }))
}

function pickTopVideos(candidates, query, count) {
  const qNorm = query.replace(/[！!？?：:。，,\s]/g, '').toLowerCase()
  const byBvid = new Map()
  for (const v of candidates) {
    if (!v.bvid || byBvid.has(v.bvid)) continue
    const blob = `${v.title} ${v.tag} ${v.desc}`
    if (!HSR_RE.test(blob)) continue

    const titleNorm = v.title.replace(/[！!？?：:。，,\s]/g, '').toLowerCase()
    let score = 0
    if (qNorm && titleNorm.includes(qNorm)) score += 60
    if (/崩铁|星穹铁道|星铁/.test(v.title)) score += 20
    if (/成就|攻略/.test(v.title)) score += 15
    // Prefer focused short guides (20s - 3.5min) over huge multi-hour compilations
    if (v.duration >= 20 && v.duration <= 210) score += 35
    else if (v.duration > 210 && v.duration <= 600) score += 10
    else if (v.duration > 900) score -= 25
    // Moderate popularity boost
    score += Math.min(20, Math.log10(Math.max(10, v.play)) * 4)
    byBvid.set(v.bvid, { ...v, score })
  }

  const ranked = [...byBvid.values()].sort((a, b) => b.score - a.score || b.play - a.play)
  // Deduplicate by author so we truly cross-check N distinct creators
  const picked = []
  const seenAuthors = new Set()
  for (const v of ranked) {
    if (seenAuthors.has(v.author)) continue
    seenAuthors.add(v.author)
    picked.push(v)
    if (picked.length >= count) break
  }
  return picked
}

async function fetchVideoDetail(session, bvid, idx, outDir, maxFrames) {
  const viewRes = await (
    await fetch(`https://api.bilibili.com/x/web-interface/view?bvid=${bvid}`, { headers: session.headers })
  ).json()
  if (viewRes.code !== 0 || !viewRes.data) {
    return { bvid, error: `view code=${viewRes.code} ${viewRes.message || ''}` }
  }
  const d = viewRes.data
  const cid = d.cid
  const aid = d.aid
  const upMid = d.owner?.mid

  const [vsRes, replyRes, aiRes, playerRes] = await Promise.all([
    fetch(`https://api.bilibili.com/x/player/videoshot?bvid=${bvid}&cid=${cid}&index=1`, { headers: session.headers })
      .then((r) => r.json())
      .catch(() => null),
    fetch(
      `https://api.bilibili.com/x/v2/reply/wbi/main?${signWbi({ type: 1, oid: aid, mode: 3, next: 0 }, session.mixinKey)}`,
      { headers: session.headers },
    )
      .then((r) => r.json())
      .catch(() => null),
    session.isLogin
      ? fetch(
          `https://api.bilibili.com/x/web-interface/view/conclusion/get?${signWbi({ bvid, cid, up_mid: upMid }, session.mixinKey)}`,
          { headers: session.headers },
        )
          .then((r) => r.json())
          .catch(() => null)
      : Promise.resolve(null),
    session.isLogin
      ? fetch(
          `https://api.bilibili.com/x/player/wbi/v2?${signWbi({ bvid, cid }, session.mixinKey)}`,
          { headers: session.headers },
        )
          .then((r) => r.json())
          .catch(() => null)
      : Promise.resolve(null),
  ])

  // Build storyboard contact sheet
  let storyboardPath = null
  let storyboardInfo = '无雪碧图'
  if (vsRes?.code === 0 && vsRes.data?.image?.length) {
    const tmpDir = path.join(outDir, '_raw')
    fs.mkdirSync(tmpDir, { recursive: true })
    const sheetPaths = []
    for (let s = 0; s < vsRes.data.image.length; s++) {
      const rawUrl = vsRes.data.image[s]
      const url = rawUrl.startsWith('//') ? `https:${rawUrl}` : rawUrl
      const buf = Buffer.from(await (await fetch(url, { headers: session.headers })).arrayBuffer())
      const sp = path.join(tmpDir, `${bvid}_sheet${s}.jpg`)
      fs.writeFileSync(sp, buf)
      sheetPaths.push(sp)
    }
    const metaPath = path.join(tmpDir, `${bvid}_meta.json`)
    fs.writeFileSync(
      metaPath,
      JSON.stringify({
        sheets: sheetPaths,
        img_x_len: vsRes.data.img_x_len,
        img_y_len: vsRes.data.img_y_len,
        img_x_size: vsRes.data.img_x_size,
        img_y_size: vsRes.data.img_y_size,
        timestamps: vsRes.data.index || [],
      }),
      'utf8',
    )
    const outImg = path.join(outDir, `${idx}_${bvid}.jpg`)
    try {
      const cropOut = execFileSync(
        'python',
        [path.join(import.meta.dirname, 'crop-storyboard.py'), metaPath, outImg, '--max-frames', String(maxFrames)],
        { encoding: 'utf8' },
      ).trim()
      storyboardPath = outImg
      storyboardInfo = cropOut
    } catch (err) {
      storyboardPath = sheetPaths[0]
      storyboardInfo = `裁切失败，已保留原始雪碧图：${err.message}`
    }
  }

  // Extract pinned + top comments
  const comments = []
  const upperTop = replyRes?.data?.top?.upper
  if (upperTop?.content?.message) {
    comments.push({ pinned: true, like: upperTop.like, user: upperTop.member?.uname, text: upperTop.content.message })
  }
  for (const r of (replyRes?.data?.replies || []).slice(0, 15)) {
    if (r?.content?.message) {
      const sub = (r.replies || [])
        .slice(0, 2)
        .map((sr) => sr?.content?.message ? `  ↳ ${sr.member?.uname}: ${sr.content.message}` : '')
        .filter(Boolean)
        .join('\n')
      const fullText = sub ? `${r.content.message}\n${sub}` : r.content.message
      comments.push({ pinned: false, like: r.like, user: r.member?.uname, text: fullText })
    }
  }

  // Extract optional AI summary
  let aiSummary = null
  if (aiRes?.code === 0 && aiRes.data?.model_result?.summary) {
    aiSummary = {
      summary: aiRes.data.model_result.summary,
      outline: (aiRes.data.model_result.outline || []).map((o) => ({
        title: o.title,
        ts: fmtDur(o.timestamp),
        points: (o.part_outline || []).map((p) => `[${fmtDur(p.timestamp)}] ${p.content}`),
      })),
    }
  }

  // Extract optional subtitles
  let subtitles = null
  const subList = playerRes?.data?.subtitle?.subtitles || []
  const zhSub = subList.find((s) => /zh|ai-zh/i.test(s.lan)) || subList[0]
  if (zhSub?.subtitle_url) {
    try {
      const su = zhSub.subtitle_url.startsWith('//') ? `https:${zhSub.subtitle_url}` : zhSub.subtitle_url
      const sj = await (await fetch(su, { headers: session.headers })).json()
      subtitles = (sj.body || []).map((b) => `[${fmtDur(b.from)}] ${b.content}`).join('\n')
    } catch {
      subtitles = null
    }
  }

  return {
    bvid,
    url: `https://www.bilibili.com/video/${bvid}/`,
    title: d.title,
    author: d.owner?.name,
    duration: d.duration,
    play: d.stat?.view,
    like: d.stat?.like,
    desc: d.desc,
    pages: (d.pages || []).length > 1 ? d.pages.map((p) => `P${p.page} ${p.part} (${fmtDur(p.duration)})`) : [],
    comments,
    storyboardPath,
    storyboardInfo,
    aiSummary,
    subtitles,
  }
}

function renderMarkdown(query, session, results) {
  const lines = [
    `# B 站攻略快速三视频对照：${query}`,
    '',
    `- **采集时间**：${new Date().toISOString()}`,
    `- **登录态**：${session.isLogin ? '已登录（含 AI 总结/字幕尝试）' : '未登录游客态（简介 + 置顶/热评 + 480×270 官方关键帧拼图）'}`,
    `- **采集视频数**：${results.length}`,
    '',
  ]

  results.forEach((v, i) => {
    lines.push(`---`, ``, `## 视频 ${i + 1}：${v.title || v.bvid}`)
    if (v.error) {
      lines.push(`- 获取失败：${v.error}`, '')
      return
    }
    lines.push(
      `- **链接**：${v.url}`,
      `- **UP主**：${v.author} ｜ **时长**：${fmtDur(v.duration)} ｜ **播放**：${v.play} ｜ **点赞**：${v.like}`,
    )
    if (v.storyboardPath) {
      lines.push(`- **关键帧拼图**：\`${v.storyboardPath}\`（${v.storyboardInfo}）`)
    }
    if (v.desc && v.desc !== '-') {
      lines.push('', '### 简介', '```text', v.desc.slice(0, 800), '```')
    }
    if (v.pages.length) {
      lines.push('', '### 分 P 列表（前 15 条）', ...v.pages.slice(0, 15).map((p) => `- ${p}`))
    }
    if (v.aiSummary) {
      lines.push('', '### B 站官方 AI 总结', v.aiSummary.summary)
      for (const o of v.aiSummary.outline) {
        lines.push(`- **${o.ts} ${o.title}**`)
        for (const pt of o.points) lines.push(`  - ${pt}`)
      }
    }
    if (v.subtitles) {
      lines.push('', '### 字幕文稿', '```text', v.subtitles.slice(0, 2500), '```')
    }
    if (v.comments.length) {
      lines.push('', '### 置顶与热评')
      for (const c of v.comments) {
        const tag = c.pinned ? '📌 UP置顶' : `👍 ${c.like}`
        lines.push(`- **${tag}（${c.user}）**：${c.text.replace(/\s+/g, ' ').slice(0, 240)}`)
      }
    }
    lines.push('')
  })
  return lines.join('\n')
}

async function main() {
  const t0 = Date.now()
  const opts = parseArgs(process.argv.slice(2))
  const session = await initSession(opts.cookieFile)

  let targetBvids = [...opts.bvids]
  if (!targetBvids.length) {
    const bare = await searchVideos(session, opts.query, 15)
    let picked = pickTopVideos(bare, opts.query, opts.count)
    if (picked.length < opts.count) {
      const qualified = await searchVideos(session, `星穹铁道 ${opts.query}`, 15)
      picked = pickTopVideos([...bare, ...qualified], opts.query, opts.count)
    }
    targetBvids = picked.map((v) => v.bvid)
    if (!targetBvids.length) {
      throw new Error(`未检索到与「${opts.query}」相关的星铁 B 站视频`)
    }
  }

  const label = opts.query || targetBvids.join('_')
  const outDir = path.join(ROOT, 'cache', 'bili', safeDirName(label))
  fs.mkdirSync(outDir, { recursive: true })

  const results = await Promise.all(
    targetBvids.map((bvid, i) => fetchVideoDetail(session, bvid, i + 1, outDir, opts.maxFrames)),
  )

  const md = renderMarkdown(label, session, results)
  const summaryPath = path.join(outDir, 'summary.md')
  fs.writeFileSync(summaryPath, md, 'utf8')

  const elapsed = ((Date.now() - t0) / 1000).toFixed(2)
  console.log(`Done in ${elapsed}s -> ${summaryPath}`)
  for (const r of results) {
    console.log(`  - ${r.bvid} (${fmtDur(r.duration)}) ${r.author} | ${r.title}`)
    if (r.storyboardPath) console.log(`    storyboard: ${r.storyboardPath}`)
  }
}

main().catch((err) => {
  console.error('ERR:', err.message)
  process.exit(1)
})
