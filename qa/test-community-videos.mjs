import fs from 'node:fs';
import path from 'node:path';
import http from 'node:http';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
let playwright;
try {
  playwright = require('playwright');
} catch {
  playwright = require('d:/Project/chinese-listening-training/node_modules/playwright');
}

const ROOT_DIR = path.resolve('d:/Project/ting-chinese');

function startStaticServer(rootDir) {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const reqPath = (req.url || '/').split('?')[0];
      const rel = reqPath === '/' ? 'index.html' : reqPath.replace(/^\/+/, '');
      const fullPath = path.join(rootDir, rel);
      if (fs.existsSync(fullPath) && fs.statSync(fullPath).isFile()) {
        const ext = path.extname(fullPath);
        const ct = ext === '.html'
          ? 'text/html; charset=utf-8'
          : ext === '.js'
          ? 'application/javascript; charset=utf-8'
          : ext === '.css'
          ? 'text/css; charset=utf-8'
          : ext === '.json'
          ? 'application/json; charset=utf-8'
          : 'application/octet-stream';
        res.writeHead(200, { 'Content-Type': ct });
        fs.createReadStream(fullPath).pipe(res);
      } else {
        res.writeHead(404);
        res.end('Not found');
      }
    });
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address();
      resolve({ server, url: `http://127.0.0.1:${addr.port}` });
    });
  });
}

function startMockCommunityBackend() {
  const store = new Map();
  let aiFetchCount = 0;

  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      res.setHeader('Access-Control-Allow-Origin', '*');
      res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
      res.setHeader('Access-Control-Allow-Headers', 'Content-Type');
      if (req.method === 'OPTIONS') {
        res.writeHead(204);
        res.end();
        return;
      }

      const urlObj = new URL(req.url || '/', 'http://127.0.0.1');
      const pathname = urlObj.pathname;

      if (req.method === 'GET' && pathname === '/health') {
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ status: 'ok' }));
        return;
      }

      if (req.method === 'GET' && pathname === '/api/videos') {
        const items = Array.from(store.values());
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ ok: true, items, total: items.length }));
        return;
      }

      if (req.method === 'GET' && pathname.startsWith('/api/videos/')) {
        const vid = decodeURIComponent(pathname.slice('/api/videos/'.length));
        const sParam = urlObj.searchParams.get('start_sec');
        const eParam = urlObj.searchParams.get('end_sec');
        let found = null;
        for (const rec of store.values()) {
          if (rec.video_id !== vid) continue;
          if (sParam !== null && eParam !== null) {
            if (Number(rec.start_sec || 0) === Number(sParam) && Number(rec.end_sec || 0) === Number(eParam)) {
              found = rec;
              break;
            }
          } else {
            found = rec;
            break;
          }
        }
        if (!found) {
          res.writeHead(404, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: false, exists: false, detail: 'Video not found' }));
          return;
        }
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ ok: true, exists: true, video: found }));
        return;
      }

      let bodyRaw = '';
      req.on('data', (chunk) => { bodyRaw += chunk; });
      req.on('end', () => {
        const body = bodyRaw ? JSON.parse(bodyRaw) : {};

        if (req.method === 'POST' && pathname === '/api/fetch-captions') {
          aiFetchCount += 1;
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({
            ok: true,
            source: 'youtube_cc',
            cues: [
              { start: 0.0, end: 4.0, text: 'zhù zài běijīng.\n住在北京。' },
              { start: 9.0, end: 11.5, text: 'wǒ xǐhuan hē chá.' },
              { start: 9.0, end: 12.0, text: '我喜欢喝茶。' }
            ]
          }));
          return;
        }

        if (req.method === 'POST' && pathname === '/api/videos') {
          const vid = String(body.video_id || '').trim();
          const segStart = Number(body.start_sec || 0);
          const segEnd = Number(body.end_sec || body.duration_sec || 0);
          const segKey = `${vid}:${segStart}:${segEnd}`;
          const existing = store.get(segKey) || Array.from(store.values()).find(r => r.video_id === vid && (!body.cues || !body.cues.length));
          if (existing && (!body.cues || !body.cues.length || store.has(segKey))) {
            existing.plays_count += 1;
            store.set(`${existing.video_id}:${existing.start_sec}:${existing.end_sec}`, existing);
            res.writeHead(200, { 'Content-Type': 'application/json' });
            res.end(JSON.stringify({ ok: true, created: false, duplicate: true, video: existing }));
            return;
          }
          const rec = {
            video_id: vid,
            start_sec: segStart,
            end_sec: segEnd,
            lang: body.lang || 'zh',
            version: 1,
            status: body.status || 'ai_draft',
            hidden: false,
            title: body.title || `Video ${vid}`,
            thumbnail_url: body.thumbnail_url || `https://i.ytimg.com/vi/${vid}/hqdefault.jpg`,
            duration_sec: body.duration_sec || 8.2,
            hsk_level: body.hsk_level || 'HSK 3',
            category: body.category || 'Khác',
            plays_count: 1,
            created_at: Date.now(),
            cues: body.cues || [],
            tingflow_lesson: body.tingflow_lesson || null
          };
          store.set(segKey, rec);
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: true, created: true, duplicate: false, video: rec }));
          return;
        }

        res.writeHead(404);
        res.end('Not found');
      });
    });

    server.listen(0, '127.0.0.1', () => {
      const addr = server.address();
      resolve({
        server,
        url: `http://127.0.0.1:${addr.port}`,
        getAiFetchCount: () => aiFetchCount,
        getStore: () => store
      });
    });
  });
}

async function main() {
  const staticSrv = await startStaticServer(ROOT_DIR);
  const backendSrv = await startMockCommunityBackend();
  const browser = await playwright.chromium.launch({ headless: true });

  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    const page = await context.newPage();

    await page.addInitScript((backendUrl) => {
      localStorage.setItem('hanflow_backend_url', JSON.stringify(backendUrl));
    }, backendSrv.url);

    await page.goto(staticSrv.url, { waitUntil: 'domcontentloaded' });
    await page.click('#nav-video');
    await page.waitForSelector('#video-grid');

    // 1. Open Create Lesson Wizard and create Video A (dQw4w9WgXcQ)
    await page.evaluate(() => openImportSrtModal());
    await page.waitForSelector('#import-srt-modal:not(.hidden)');
    await page.fill('#import-title', 'Podcast Luyện Nghe HSK 2');
    await page.selectOption('#import-hsk-level', 'HSK 2');
    await page.selectOption('#import-category', 'Podcast');

    // Paste Video A URL (not in community yet)
    await page.fill('#import-yt-url', 'https://www.youtube.com/watch?v=dQw4w9WgXcQ');
    await page.waitForTimeout(250);

    // Click Backend fetch captions -> AI/backend called once
    await page.click('#btn-method-backend');
    await page.waitForSelector('#wiz-step-2:not(.hidden)', { timeout: 8000 });
    assert.equal(backendSrv.getAiFetchCount(), 1, 'First creation should call caption extraction once');

    // Opt-in share checkbox must default to unchecked; check it to publish to community store
    await page.evaluate(() => {
      const chk = document.getElementById('chk-wiz-share-community');
      if (chk) {
        if (chk.checked) throw new Error('Share checkbox must default to unchecked');
        chk.checked = true;
      }
    });
    await page.evaluate(() => saveImportedLesson());
    await page.waitForSelector('#import-srt-modal', { state: 'hidden', timeout: 5000 });

    const savedRec = Array.from(backendSrv.getStore().values()).find(r => r.video_id === 'dQw4w9WgXcQ');
    assert.ok(savedRec, 'Video A should be saved to community store');
    assert.equal(savedRec.title, 'Podcast Luyện Nghe HSK 2');
    assert.equal(savedRec.category, 'Podcast');
    assert.equal(savedRec.hsk_level, 'HSK 2');
    assert.equal(savedRec.status, 'ai_draft', 'Unreviewed new lesson must default to ai_draft');

    // Verify 5-part segment key: querying 720..1440s on same video_id must NOT hit 0..12s cache!
    const segMiss = await page.evaluate(() => checkCommunityVideo('dQw4w9WgXcQ', 720, 1440));
    assert.equal(segMiss, null, 'Different start_sec/end_sec segment (720-1440) must NOT hit 0-12 cache');
    assert.ok(savedRec.tingflow_lesson && Array.isArray(savedRec.tingflow_lesson.sentences), 'Published payload should include validated tingflow_lesson');
    assert.equal(savedRec.cues.length, 2, 'Adjacent split Pinyin-only cue at 00:09 should be merged/dropped');
    assert.equal(savedRec.cues[0].text, '住在北京。', 'Bilingual cue text must contain only clean Hanzi');
    assert.equal(savedRec.cues[1].text, '我喜欢喝茶。', 'Second cue must contain only clean Hanzi');
    assert.ok(!/[A-Za-z]/.test(savedRec.cues[0].text), 'orig/text must not contain Latin/Pinyin characters');
    assert.ok(!savedRec.cues[0].phonetic.includes('z h ù'), 'Pinyin must not be duplicated char-by-char');
    assert.equal(savedRec.plays_count, 1);

    // Verify full-frame video mask toggle & auto-enable in Dictation tab
    await page.evaluate(() => { clearTimeout(ytLoadTimeout); ytReady = true; playerMode = 'youtube'; applyVideoMaskUI(); });
    assert.ok(await page.locator('#studio-video-mask').evaluate(el => el.classList.contains('hidden')), 'Mask starts hidden on sub tab');
    await page.evaluate(() => { playerMode = 'youtube'; toggleVideoMask(); });
    const maskState = await page.evaluate(() => ({
      videoMaskActive,
      hasHidden: document.getElementById('studio-video-mask')?.classList.contains('hidden')
    }));
    assert.equal(maskState.videoMaskActive, true, 'videoMaskActive must be true after toggle');
    assert.equal(maskState.hasHidden, false, 'Mask becomes visible after toggle');
    await page.evaluate(() => { playerMode = 'youtube'; toggleVideoMask(); });
    await page.click('#tab-studio-dictation');
    await page.evaluate(() => { playerMode = 'youtube'; applyVideoMaskUI(); });
    assert.ok(!(await page.locator('#studio-video-mask').evaluate(el => el.classList.contains('hidden'))), 'Mask auto-enables in Dictation tab');
    await page.click('#tab-studio-sub');

    // 2. Verify Community Library Card, Thumbnail, Search & Category Chips
    const cardHtml = await page.locator('#video-grid').innerHTML();
    assert.ok(cardHtml.includes('https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg'), 'Card should render YouTube thumbnail');
    assert.ok(cardHtml.includes('Podcast Luyện Nghe HSK 2'), 'Card should render title');
    assert.ok(cardHtml.includes('Podcast'), 'Card should render category');

    await page.click('#video-category-chips button[data-cat="Podcast"]');
    const podcastCards = await page.locator('#video-grid .video-library-card').count();
    assert.ok(podcastCards >= 1, 'Podcast filter should include Video A');

    await page.fill('#video-search-input', 'dQw4w9WgXcQ');
    const searchCards = await page.locator('#video-grid .video-library-card').count();
    assert.equal(searchCards, 1, 'Search by video_id should match Video A');

    // 3. Paste Video A URL again -> Cache-First instant open without calling AI!
    await page.evaluate(() => openImportSrtModal());
    await page.waitForSelector('#import-srt-modal:not(.hidden)');
    await page.fill('#import-yt-url', 'https://www.youtube.com/watch?v=dQw4w9WgXcQ');

    await page.waitForSelector('#import-srt-modal', { state: 'hidden', timeout: 5000 });
    const toastText = await page.locator('#toast-msg').textContent();
    assert.ok(
      toastText.includes('Video này đã có sẵn trong thư viện cộng đồng — mở ngay không cần tạo lại!'),
      `Expected cache-hit toast, got: ${toastText}`
    );

    assert.equal(backendSrv.getAiFetchCount(), 1, 'Duplicate URL must NOT call AI/caption extraction again');
    await page.waitForTimeout(300);
    const updatedRec = Array.from(backendSrv.getStore().values()).find(r => r.video_id === 'dQw4w9WgXcQ');
    assert.equal(updatedRec.plays_count, 2, 'Duplicate hit should increment plays_count without overwriting data');
    assert.equal(updatedRec.title, 'Podcast Luyện Nghe HSK 2', 'Title must not be overwritten');

    console.log('PASS: Community Video Library & Cache-First E2E test passed!');
  } finally {
    await browser.close();
    staticSrv.server.close();
    backendSrv.server.close();
  }
}

main().catch((err) => {
  console.error('FAIL:', err);
  process.exit(1);
});
