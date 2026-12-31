#!/usr/bin/env node
/**
 * MiYouShe (米游社) App QR-code login & long-lived SToken cookie auto-refresher.
 * Zero external npm dependencies (requires Node.js 20+ native fetch).
 *
 * Security notes:
 *   - QR codes are generated 100% locally offline (login tickets are NEVER sent to third-party QR APIs).
 *   - Credentials (`mys-stoken.json` and `mys-cookie.txt`) are gitignored and stored locally only.
 *
 * Usage:
 *   node scripts/mys_login.mjs                # Pop up QR code for MiYouShe App scan, save stoken + fresh cookie
 *   node scripts/mys_login.mjs --refresh      # Silently refresh cookie from existing mys-stoken.json (no scan)
 *   node scripts/mys_login.mjs --no-open      # Do not auto-open browser HTML (print QR in terminal only)
 *   node scripts/mys_login.mjs --no-sync-external  # Do not mirror refreshed cookie to external_tracker_dir/data/cookie.txt
 */
import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const ROOT = path.dirname(__dirname)

export const DEFAULT_STOKEN_FILE = path.join(ROOT, 'mys-stoken.json')
export const DEFAULT_COOKIE_FILE = path.join(ROOT, 'mys-cookie.txt')
const QR_HTML_PATH = path.join(ROOT, 'cache', 'mys_qr.html')

const MYS_APP_ID = 'bll8iq97cem8'
const MYS_APP_VERSION = '2.119.0'
const MYS_UA =
  'Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) miHoYoBBS/2.119.0'

// ============================================================================
// Pure-JS Offline QR Code Generator (ISO/IEC 18004, Byte Mode, EC Level M, V1-V10)
// ============================================================================

const QR_VERSIONS_M = [
  null,
  { v: 1, size: 21, ecPerBlock: 10, blocks: [[1, 16]], align: [] },
  { v: 2, size: 25, ecPerBlock: 16, blocks: [[1, 28]], align: [6, 18] },
  { v: 3, size: 29, ecPerBlock: 26, blocks: [[1, 44]], align: [6, 22] },
  { v: 4, size: 33, ecPerBlock: 18, blocks: [[2, 32]], align: [6, 26] },
  { v: 5, size: 37, ecPerBlock: 24, blocks: [[2, 43]], align: [6, 30] },
  { v: 6, size: 41, ecPerBlock: 16, blocks: [[4, 27]], align: [6, 34] },
  { v: 7, size: 45, ecPerBlock: 18, blocks: [[4, 31]], align: [6, 22, 38] },
  { v: 8, size: 49, ecPerBlock: 22, blocks: [[2, 38], [2, 39]], align: [6, 24, 42] },
  { v: 9, size: 53, ecPerBlock: 22, blocks: [[3, 36], [2, 37]], align: [6, 26, 46] },
  { v: 10, size: 57, ecPerBlock: 26, blocks: [[4, 43], [1, 44]], align: [6, 28, 50] },
]

function gfMul(a, b) {
  let r = 0
  for (let i = 0; i < 8; i++) {
    if (b & 1) r ^= a
    const hi = a & 0x80
    a = (a << 1) & 0xff
    if (hi) a ^= 0x1d
    b >>= 1
  }
  return r
}

function rsGeneratorPoly(degree) {
  let poly = [1]
  let root = 1
  for (let i = 0; i < degree; i++) {
    const next = new Array(poly.length + 1).fill(0)
    for (let j = 0; j < poly.length; j++) {
      next[j] ^= poly[j]
      next[j + 1] ^= gfMul(poly[j], root)
    }
    poly = next
    root = gfMul(root, 2)
  }
  return poly
}

function rsComputeRemainder(data, ecLen) {
  const gen = rsGeneratorPoly(ecLen)
  const rem = new Array(ecLen).fill(0)
  for (const b of data) {
    const factor = b ^ rem[0]
    rem.shift()
    rem.push(0)
    for (let i = 0; i < ecLen; i++) {
      rem[i] ^= gfMul(gen[i + 1], factor)
    }
  }
  return rem
}

function encodeQrMatrix(text) {
  const bytes = Array.from(Buffer.from(text, 'utf8'))
  let spec = null
  for (let v = 1; v <= 10; v++) {
    const s = QR_VERSIONS_M[v]
    const dataCap = s.blocks.reduce((acc, [cnt, dc]) => acc + cnt * dc, 0)
    const countBits = v <= 9 ? 8 : 16
    const overheadBits = 4 + countBits
    if (overheadBits + bytes.length * 8 <= dataCap * 8) {
      spec = { ...s, dataCap, countBits }
      break
    }
  }
  if (!spec) throw new Error(`QR text too long (${bytes.length} bytes > 213 bytes)`)

  // 1. Build bit stream (Byte mode = 0100)
  const bits = []
  const pushBits = (val, len) => {
    for (let i = len - 1; i >= 0; i--) bits.push((val >> i) & 1)
  }
  pushBits(0b0100, 4)
  pushBits(bytes.length, spec.countBits)
  for (const b of bytes) pushBits(b, 8)
  const totalDataBits = spec.dataCap * 8
  const term = Math.min(4, totalDataBits - bits.length)
  pushBits(0, term)
  while (bits.length % 8 !== 0) bits.push(0)

  const codewords = []
  for (let i = 0; i < bits.length; i += 8) {
    let byte = 0
    for (let j = 0; j < 8; j++) byte = (byte << 1) | bits[i + j]
    codewords.push(byte)
  }
  const padBytes = [0xec, 0x11]
  let padIdx = 0
  while (codewords.length < spec.dataCap) {
    codewords.push(padBytes[padIdx % 2])
    padIdx++
  }

  // 2. Split blocks + RS error correction + interleave
  const dataBlocks = []
  const ecBlocks = []
  let offset = 0
  for (const [cnt, dc] of spec.blocks) {
    for (let i = 0; i < cnt; i++) {
      const db = codewords.slice(offset, offset + dc)
      offset += dc
      dataBlocks.push(db)
      ecBlocks.push(rsComputeRemainder(db, spec.ecPerBlock))
    }
  }
  const finalBytes = []
  const maxDataLen = Math.max(...dataBlocks.map((b) => b.length))
  for (let i = 0; i < maxDataLen; i++) {
    for (const db of dataBlocks) if (i < db.length) finalBytes.push(db[i])
  }
  for (let i = 0; i < spec.ecPerBlock; i++) {
    for (const eb of ecBlocks) finalBytes.push(eb[i])
  }

  // 3. Place function patterns
  const N = spec.size
  const mat = Array.from({ length: N }, () => new Array(N).fill(0))
  const isFunc = Array.from({ length: N }, () => new Array(N).fill(false))
  const setFunc = (r, c, dark) => {
    if (r < 0 || r >= N || c < 0 || c >= N) return
    mat[r][c] = dark ? 1 : 0
    isFunc[r][c] = true
  }

  const drawFinder = (tr, tc) => {
    for (let dr = -1; dr <= 7; dr++) {
      for (let dc = -1; dc <= 7; dc++) {
        const r = tr + dr
        const c = tc + dc
        if (r < 0 || r >= N || c < 0 || c >= N) continue
        const dist = Math.max(Math.abs(dr - 3), Math.abs(dc - 3))
        setFunc(r, c, dist !== 2 && dist !== 4)
      }
    }
  }
  drawFinder(0, 0)
  drawFinder(0, N - 7)
  drawFinder(N - 7, 0)

  // Timing patterns
  for (let i = 0; i < N; i++) {
    if (!isFunc[6][i]) setFunc(6, i, i % 2 === 0)
    if (!isFunc[i][6]) setFunc(i, 6, i % 2 === 0)
  }

  // Alignment patterns
  const ap = spec.align
  for (let i = 0; i < ap.length; i++) {
    for (let j = 0; j < ap.length; j++) {
      const cr = ap[i]
      const cc = ap[j]
      if ((i === 0 && j === 0) || (i === 0 && j === ap.length - 1) || (i === ap.length - 1 && j === 0)) continue
      for (let dr = -2; dr <= 2; dr++) {
        for (let dc = -2; dc <= 2; dc++) {
          setFunc(cr + dr, cc + dc, Math.max(Math.abs(dr), Math.abs(dc)) !== 1)
        }
      }
    }
  }

  // Reserve format info + dark module
  for (let i = 0; i <= 8; i++) {
    if (!isFunc[8][i]) setFunc(8, i, false)
    if (!isFunc[i][8]) setFunc(i, 8, false)
  }
  for (let i = 0; i < 8; i++) setFunc(8, N - 1 - i, false)
  for (let i = 0; i < 7; i++) setFunc(N - 1 - i, 8, false)
  setFunc(N - 8, 8, true)

  // Version info (V7+)
  if (spec.v >= 7) {
    let rem = spec.v << 12
    for (let i = 5; i >= 0; i--) {
      if ((rem >> (i + 12)) & 1) rem ^= 0x1f25 << i
    }
    const vbits = (spec.v << 12) | rem
    for (let i = 0; i < 18; i++) {
      const dark = Boolean((vbits >> i) & 1)
      const a = N - 11 + (i % 3)
      const b = Math.floor(i / 3)
      setFunc(b, a, dark)
      setFunc(a, b, dark)
    }
  }

  // 4. Zigzag data placement
  const dataBits = []
  for (const byte of finalBytes) {
    for (let i = 7; i >= 0; i--) dataBits.push((byte >> i) & 1)
  }
  let bitIdx = 0
  for (let right = N - 1; right >= 1; right -= 2) {
    if (right === 6) right = 5
    const upward = ((right + 1) & 2) === 0
    for (let vert = 0; vert < N; vert++) {
      const r = upward ? N - 1 - vert : vert
      for (let j = 0; j < 2; j++) {
        const c = right - j
        if (!isFunc[r][c]) {
          mat[r][c] = bitIdx < dataBits.length ? dataBits[bitIdx++] : 0
        }
      }
    }
  }

  // 5. Evaluate 8 masks & pick lowest penalty
  const maskFn = [
    (r, c) => (r + c) % 2 === 0,
    (r) => r % 2 === 0,
    (_, c) => c % 3 === 0,
    (r, c) => (r + c) % 3 === 0,
    (r, c) => (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0,
    (r, c) => ((r * c) % 2) + ((r * c) % 3) === 0,
    (r, c) => (((r * c) % 2) + ((r * c) % 3)) % 2 === 0,
    (r, c) => (((r + c) % 2) + ((r * c) % 3)) % 2 === 0,
  ]

  const writeFormat = (grid, maskId) => {
    // EC Level M = 00
    const data5 = (0b00 << 3) | maskId
    let rem = data5 << 10
    for (let i = 4; i >= 0; i--) {
      if ((rem >> (i + 10)) & 1) rem ^= 0x537 << i
    }
    const fbits = ((data5 << 10) | rem) ^ 0x5412
    const bit = (i) => (fbits >> i) & 1

    for (let i = 0; i <= 5; i++) grid[8][i] = bit(14 - i)
    grid[8][7] = bit(8)
    grid[8][8] = bit(7)
    grid[7][8] = bit(6)
    for (let i = 9; i < 15; i++) grid[14 - i][8] = bit(14 - i)

    for (let i = 0; i < 8; i++) grid[8][N - 1 - i] = bit(i)
    for (let i = 0; i < 7; i++) grid[N - 1 - i][8] = bit(14 - i)
  }

  const penalty = (grid) => {
    let score = 0
    // Rule 1: adjacent runs
    for (let r = 0; r < N; r++) {
      let run = 1
      for (let c = 1; c < N; c++) {
        if (grid[r][c] === grid[r][c - 1]) {
          run++
        } else {
          if (run >= 5) score += 3 + (run - 5)
          run = 1
        }
      }
      if (run >= 5) score += 3 + (run - 5)
    }
    for (let c = 0; c < N; c++) {
      let run = 1
      for (let r = 1; r < N; r++) {
        if (grid[r][c] === grid[r - 1][c]) {
          run++
        } else {
          if (run >= 5) score += 3 + (run - 5)
          run = 1
        }
      }
      if (run >= 5) score += 3 + (run - 5)
    }
    // Rule 2: 2x2 blocks
    for (let r = 0; r < N - 1; r++) {
      for (let c = 0; c < N - 1; c++) {
        const v = grid[r][c]
        if (v === grid[r][c + 1] && v === grid[r + 1][c] && v === grid[r + 1][c + 1]) score += 3
      }
    }
    // Rule 3: finder-like patterns (10111010000 or 00001011101)
    const isFinderLike = (arr) => {
      let hits = 0
      for (let i = 0; i <= arr.length - 11; i++) {
        if (
          (arr[i] === 1 &&
            arr[i + 1] === 0 &&
            arr[i + 2] === 1 &&
            arr[i + 3] === 1 &&
            arr[i + 4] === 1 &&
            arr[i + 5] === 0 &&
            arr[i + 6] === 1 &&
            arr[i + 7] === 0 &&
            arr[i + 8] === 0 &&
            arr[i + 9] === 0 &&
            arr[i + 10] === 0) ||
          (arr[i] === 0 &&
            arr[i + 1] === 0 &&
            arr[i + 2] === 0 &&
            arr[i + 3] === 0 &&
            arr[i + 4] === 1 &&
            arr[i + 5] === 0 &&
            arr[i + 6] === 1 &&
            arr[i + 7] === 1 &&
            arr[i + 8] === 1 &&
            arr[i + 9] === 0 &&
            arr[i + 10] === 1)
        ) {
          hits++
        }
      }
      return hits * 40
    }
    for (let r = 0; r < N; r++) score += isFinderLike(grid[r])
    for (let c = 0; c < N; c++) {
      const col = []
      for (let r = 0; r < N; r++) col.push(grid[r][c])
      score += isFinderLike(col)
    }
    // Rule 4: dark ratio balance
    let dark = 0
    for (let r = 0; r < N; r++) for (let c = 0; c < N; c++) dark += grid[r][c]
    const k = Math.floor(Math.abs((dark * 100) / (N * N) - 50) / 5)
    score += k * 10
    return score
  }

  let bestGrid = null
  let bestScore = Infinity
  for (let m = 0; m < 8; m++) {
    const g = mat.map((row, r) => row.map((v, c) => (isFunc[r][c] ? v : v ^ (maskFn[m](r, c) ? 1 : 0))))
    writeFormat(g, m)
    const sc = penalty(g)
    if (sc < bestScore) {
      bestScore = sc
      bestGrid = g
    }
  }
  return bestGrid
}

function renderQrSvg(mat, scale = 8, margin = 4) {
  const N = mat.length
  const total = (N + margin * 2) * scale
  const rects = []
  for (let r = 0; r < N; r++) {
    for (let c = 0; c < N; c++) {
      if (mat[r][c]) {
        rects.push(`<rect x="${(c + margin) * scale}" y="${(r + margin) * scale}" width="${scale}" height="${scale}"/>`)
      }
    }
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${total} ${total}" width="${total}" height="${total}" shape-rendering="crispEdges"><rect width="100%" height="100%" fill="#ffffff"/><g fill="#000000">${rects.join('')}</g></svg>`
}

function renderQrTerminal(mat) {
  const N = mat.length
  const pad = 2
  const get = (r, c) => (r >= 0 && r < N && c >= 0 && c < N ? mat[r][c] : 0)
  const lines = []
  for (let r = -pad; r < N + pad; r += 2) {
    let line = ''
    for (let c = -pad; c < N + pad; c++) {
      const top = get(r, c)
      const bot = get(r + 1, c)
      // White background (light terminal or inverted): dark module = space/black, light = block
      // Using inverted blocks so white quiet zone renders cleanly on dark terminals:
      if (!top && !bot) line += '█'
      else if (!top && bot) line += '▀'
      else if (top && !bot) line += '▄'
      else line += ' '
    }
    lines.push(line)
  }
  return lines.join('\n')
}

function writeQrHtml(mat, htmlPath) {
  const svg = renderQrSvg(mat, 8, 4)
  const html = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>米游社 App 扫码登录 · HSR Agent</title>
<style>
  body { margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
         background: #0f172a; color: #f8fafc; font-family: "Microsoft YaHei", system-ui, sans-serif; }
  .card { background: #1e293b; border-radius: 16px; padding: 32px 40px; text-align: center;
          box-shadow: 0 20px 50px rgba(0,0,0,.45); max-width: 460px; }
  h1 { font-size: 20px; margin: 0 0 8px; }
  p { color: #cbd5e1; font-size: 14px; line-height: 1.6; margin: 8px 0 20px; }
  .qr { background: #fff; padding: 12px; border-radius: 12px; display: inline-block; }
  .hint { font-size: 12px; color: #94a3b8; margin-top: 16px; }
</style>
</head>
<body>
  <div class="card">
    <h1>米游社 App 扫码登录</h1>
    <p>打开手机 <b>米游社 App</b> → 右上角「扫一扫」→ 确认登录<br/>扫码后将保存长效 <code>stoken</code>，之后数月自动续期 Cookie</p>
    <div class="qr">${svg}</div>
    <div class="hint">100% 本地离线生成二维码 · 扫码完成后可关闭此窗口</div>
  </div>
</body>
</html>`
  fs.mkdirSync(path.dirname(htmlPath), { recursive: true })
  fs.writeFileSync(htmlPath, html, 'utf8')
}

function openFileInDefaultApp(filePath) {
  try {
    if (process.platform === 'win32') {
      spawn('cmd', ['/c', 'start', '', filePath], { detached: true, stdio: 'ignore' }).unref()
    } else if (process.platform === 'darwin') {
      spawn('open', [filePath], { detached: true, stdio: 'ignore' }).unref()
    } else {
      spawn('xdg-open', [filePath], { detached: true, stdio: 'ignore' }).unref()
    }
  } catch {
    // Non-fatal: user can still scan terminal QR or open file manually
  }
}

// ============================================================================
// MiYouShe Passport QR Login + SToken -> Fresh Cookie Exchange
// ============================================================================

function getPassportHeaders(deviceId) {
  return {
    'Content-Type': 'application/json',
    'User-Agent': MYS_UA,
    'x-rpc-app_id': MYS_APP_ID,
    'x-rpc-app_version': MYS_APP_VERSION,
    'x-rpc-client_type': '2',
    'x-rpc-device_id': deviceId,
  }
}

function loadExternalCookiePath() {
  try {
    const cfgPath = path.join(ROOT, 'config.local.json')
    if (!fs.existsSync(cfgPath)) return ''
    const cfg = JSON.parse(fs.readFileSync(cfgPath, 'utf8'))
    const extDir = String(cfg.external_tracker_dir || '').trim()
    if (!extDir) return ''
    const dataDir = path.join(extDir, 'data')
    if (fs.existsSync(dataDir)) return path.join(dataDir, 'cookie.txt')
  } catch {
    // ignore
  }
  return ''
}

function extractSetCookieMap(headers) {
  const map = new Map()
  const rawList = headers.getSetCookie?.() || []
  for (const sc of rawList) {
    const first = String(sc).split(';')[0]
    const idx = first.indexOf('=')
    if (idx > 0) map.set(first.slice(0, idx).trim(), first.slice(idx + 1).trim())
  }
  return map
}

/**
 * Exchange long-lived SToken (from `mys-stoken.json`) for fresh `cookie_token_v2` + `ltoken_v2`
 * via the current Passport `ma-cn-session/app/exchange` API and write updated cookie files.
 * Exported so `sync_achievements.mjs` can auto-refresh silently.
 */
export async function refreshCookieFromSToken(opts = {}) {
  const stokenFile = opts.stokenFile || DEFAULT_STOKEN_FILE
  const cookieFile = opts.cookieFile || DEFAULT_COOKIE_FILE
  const syncExternal = opts.syncExternal !== false

  if (!fs.existsSync(stokenFile)) {
    throw new Error(`未找到长效凭据文件 ${path.relative(ROOT, stokenFile)}，请先运行 node scripts/mys_login.mjs 扫码登录`)
  }
  const saved = JSON.parse(fs.readFileSync(stokenFile, 'utf8'))
  const { stoken, mid, aid } = saved
  const deviceId = saved.device_id || crypto.randomUUID().replace(/-/g, '')
  if (!stoken || !mid || !aid) {
    throw new Error('mys-stoken.json 缺少 stoken/mid/aid 字段，请重新运行 node scripts/mys_login.mjs 扫码登录')
  }

  const exchangeHeaders = getPassportHeaders(deviceId)
  const exchangeToken = async (dstType, label) => {
    const r = await fetch('https://passport-api.mihoyo.com/account/ma-cn-session/app/exchange', {
      method: 'POST',
      headers: exchangeHeaders,
      body: JSON.stringify({
        dst_token_type: dstType,
        src_token: { token: stoken, token_type: 1 },
        mid,
      }),
    })
    const j = await r.json()
    const tokenObj = j?.data?.token
    const tokenVal = typeof tokenObj === 'string' ? tokenObj : tokenObj?.token
    if (j?.retcode !== 0 || !tokenVal) {
      throw new Error(
        `stoken 换取 ${label} 失败 (retcode=${j?.retcode} ${j?.message || ''})，可能 stoken 已过期，请运行 node scripts/mys_login.mjs 重新扫码`
      )
    }
    return {
      token: tokenVal,
      expireInSeconds: Number(j.data?.expire_in_seconds || 0),
      uid: String(j.data?.user_info?.aid || aid),
      headers: r.headers,
    }
  }

  const ltokenRes = await exchangeToken(2, 'ltoken_v2')
  const cookieTokenRes = await exchangeToken(4, 'cookie_token_v2')
  const uid = cookieTokenRes.uid || ltokenRes.uid || String(aid)

  const cookieMap = new Map([
    ['account_id_v2', uid],
    ['account_mid_v2', mid],
    ['ltuid_v2', uid],
    ['ltmid_v2', mid],
    ['ltoken_v2', ltokenRes.token],
    ['cookie_token_v2', cookieTokenRes.token],
    ['account_id', uid],
    ['ltuid', uid],
    ['mid', mid],
  ])
  for (const [k, v] of extractSetCookieMap(ltokenRes.headers)) {
    if (k !== 'aliyungf_tc') cookieMap.set(k, v)
  }
  for (const [k, v] of extractSetCookieMap(cookieTokenRes.headers)) {
    if (k !== 'aliyungf_tc') cookieMap.set(k, v)
  }

  const cookieLine = [...cookieMap.entries()].map(([k, v]) => `${k}=${v}`).join('; ') + ';'
  fs.writeFileSync(cookieFile, cookieLine + '\n', 'utf8')

  const writtenFiles = [cookieFile]
  if (syncExternal) {
    const extPath = loadExternalCookiePath()
    if (extPath && path.resolve(extPath) !== path.resolve(cookieFile)) {
      fs.writeFileSync(extPath, cookieLine + '\n', 'utf8')
      writtenFiles.push(extPath)
    }
  }

  return {
    ok: true,
    uid,
    cookieFile,
    writtenFiles,
    cookieTokenExpireHours: Math.round((cookieTokenRes.expireInSeconds || 0) / 3600),
    ltokenExpireDays: Math.round((ltokenRes.expireInSeconds || 0) / 86400),
    refreshedAt: new Date().toISOString(),
  }
}

async function qrLoginFlow(opts) {
  const deviceId = crypto.randomUUID().replace(/-/g, '')
  const headers = getPassportHeaders(deviceId)

  const createResp = await fetch('https://passport-api.mihoyo.com/account/ma-cn-passport/app/createQRLogin', {
    method: 'POST',
    headers,
    body: '{}',
  })
  const createJson = await createResp.json()
  if (createJson?.retcode !== 0 || !createJson?.data?.url || !createJson?.data?.ticket) {
    throw new Error(`创建二维码失败: retcode=${createJson?.retcode} ${createJson?.message || ''}`)
  }

  const { url, ticket } = createJson.data
  const mat = encodeQrMatrix(url)
  writeQrHtml(mat, QR_HTML_PATH)

  console.log('\n======================================================')
  console.log('  请打开手机「米游社 App」→ 右上角扫一扫 → 确认登录')
  console.log('======================================================\n')
  console.log(renderQrTerminal(mat))
  console.log(`\n高清二维码页面: ${QR_HTML_PATH}`)

  if (!opts.noOpen) {
    openFileInDefaultApp(QR_HTML_PATH)
    console.log('已自动在默认浏览器打开高清二维码，等待扫码中（最长等待 180 秒）...')
  } else {
    console.log('等待扫码中（最长等待 180 秒）...')
  }

  let lastStatus = ''
  const deadline = Date.now() + 180_000
  let confirmedData = null

  try {
    while (Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 2000))
      const qResp = await fetch('https://passport-api.mihoyo.com/account/ma-cn-passport/app/queryQRLoginStatus', {
        method: 'POST',
        headers,
        body: JSON.stringify({ ticket }),
      })
      const qJson = await qResp.json()
      if (qJson?.retcode === -3501 || qJson?.retcode === -106) {
        throw new Error('二维码已过期，请重新运行脚本获取新二维码')
      }
      if (qJson?.retcode !== 0) {
        throw new Error(`轮询扫码状态失败: retcode=${qJson?.retcode} ${qJson?.message || ''}`)
      }
      const st = qJson.data?.status || ''
      if (st !== lastStatus) {
        lastStatus = st
        if (st === 'Scanned') {
          console.log('[已扫码] 请在手机米游社 App 中点击「确认登录」...')
        }
      }
      if (st === 'Confirmed') {
        confirmedData = qJson.data
        break
      }
    }
  } finally {
    try {
      if (fs.existsSync(QR_HTML_PATH)) fs.unlinkSync(QR_HTML_PATH)
    } catch {
      // ignore cleanup error
    }
  }

  if (!confirmedData) {
    throw new Error('等待扫码超时（180 秒），请重新运行脚本')
  }

  const tokens = Array.isArray(confirmedData.tokens) ? confirmedData.tokens : []
  const stokenObj = tokens.find((t) => Number(t.token_type) === 1) || tokens[0]
  const stoken = stokenObj?.token || ''
  const aid = String(confirmedData.user_info?.aid || '')
  const mid = String(confirmedData.user_info?.mid || '')

  if (!stoken || !aid || !mid) {
    throw new Error('扫码成功但未返回完整的 stoken/aid/mid 字段')
  }

  const savedPayload = {
    saved_at: new Date().toISOString(),
    device_id: deviceId,
    aid,
    mid,
    stoken,
  }
  fs.writeFileSync(opts.stokenFile, JSON.stringify(savedPayload, null, 2) + '\n', 'utf8')
  console.log(`\n✅ 扫码成功！长效凭据已保存至 ${path.relative(ROOT, opts.stokenFile)}`)

  const refreshRes = await refreshCookieFromSToken({
    stokenFile: opts.stokenFile,
    cookieFile: opts.cookieFile,
    syncExternal: !opts.noSyncExternal,
  })
  console.log(
    JSON.stringify(
      {
        ok: true,
        mode: 'qr-login',
        uid: refreshRes.uid,
        stoken_file: path.relative(ROOT, opts.stokenFile),
        written_cookies: refreshRes.writtenFiles,
      },
      null,
      2
    )
  )
}

function parseArgs(argv) {
  const opts = {
    refresh: false,
    noOpen: false,
    noSyncExternal: false,
    stokenFile: DEFAULT_STOKEN_FILE,
    cookieFile: DEFAULT_COOKIE_FILE,
    testQr: '',
  }
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    if (a === '--refresh') opts.refresh = true
    else if (a === '--no-open') opts.noOpen = true
    else if (a === '--no-sync-external') opts.noSyncExternal = true
    else if (a === '--stoken') opts.stokenFile = path.resolve(ROOT, argv[++i] || 'mys-stoken.json')
    else if (a === '--out' || a === '--cookie') opts.cookieFile = path.resolve(ROOT, argv[++i] || 'mys-cookie.txt')
    else if (a === '--test-qr') opts.testQr = argv[++i] || ''
    else if (a === '--help' || a === '-h') {
      console.log(
        [
          'Usage:',
          '  node scripts/mys_login.mjs                      # QR scan login (saves long-lived stoken + fresh cookie)',
          '  node scripts/mys_login.mjs --refresh            # Silently refresh cookie using saved mys-stoken.json',
          '  node scripts/mys_login.mjs --no-open            # Terminal QR only (do not open browser)',
          '  node scripts/mys_login.mjs --no-sync-external   # Do not mirror cookie to external_tracker_dir',
        ].join('\n')
      )
      process.exit(0)
    }
  }
  return opts
}

async function main() {
  const opts = parseArgs(process.argv.slice(2))
  if (opts.testQr) {
    const mat = encodeQrMatrix(opts.testQr)
    const svg = renderQrSvg(mat, 8, 4)
    const outSvg = path.join(ROOT, 'cache', 'test_qr.svg')
    fs.mkdirSync(path.dirname(outSvg), { recursive: true })
    fs.writeFileSync(outSvg, svg, 'utf8')
    console.log(JSON.stringify({ ok: true, size: mat.length, svg: outSvg }))
    return
  }
  if (opts.refresh) {
    const res = await refreshCookieFromSToken({
      stokenFile: opts.stokenFile,
      cookieFile: opts.cookieFile,
      syncExternal: !opts.noSyncExternal,
    })
    console.log(JSON.stringify({ ...res, mode: 'refresh' }, null, 2))
    return
  }
  await qrLoginFlow(opts)
}

const isDirectRun = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)
if (isDirectRun) {
  main().catch((err) => {
    console.error(JSON.stringify({ ok: false, error: String(err?.message || err) }))
    process.exit(1)
  })
}
