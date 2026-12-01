import fs from 'node:fs';
import path from 'node:path';
import http from 'node:http';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { validateLesson } from './validator.js';

const require = createRequire(import.meta.url);
let playwright;
try {
  playwright = require('playwright');
} catch {
  playwright = require('d:/Project/chinese-listening-training/node_modules/playwright');
}

const ROOT_DIR = path.resolve('d:/Project/ting-chinese');
const TINGFLOW_DATA_DIR = path.resolve('d:/Project/chinese-listening-training/data');

function loadExistingTingflowIds() {
  const ids = new Set();
  if (!fs.existsSync(TINGFLOW_DATA_DIR)) return ids;
  for (const file of fs.readdirSync(TINGFLOW_DATA_DIR)) {
    if (!file.endsWith('.json')) continue;
    const data = JSON.parse(fs.readFileSync(path.join(TINGFLOW_DATA_DIR, file), 'utf8'));
    if (data?.id) ids.add(String(data.id));
  }
  return ids;
}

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

async function run() {
  const existingIds = loadExistingTingflowIds();
  assert.ok(existingIds.size > 0, 'Expected existing IDs in chinese-listening-training/data');

  const { server, url } = await startStaticServer(ROOT_DIR);
  const browser = await playwright.chromium.launch({ headless: true });
  const results = [];

  try {
    const page = await browser.newPage();

    // Stub window.YT.Player before index.html scripts execute
    await page.addInitScript(() => {
      window.__stubYt = {
        currentTime: 0,
        duration: 180,
        playerState: 1,
        title: 'Stub YouTube Lesson Title',
        playerVars: null
      };
      window.YT = {
        PlayerState: { ENDED: 0, PLAYING: 1, PAUSED: 2 },
        Player: function (_id, opts) {
          window.__stubYt.playerVars = opts?.playerVars || {};
          setTimeout(() => opts?.events?.onReady?.({ target: this }), 10);
          return {
            cueVideoById: () => {},
            loadVideoById: () => {},
            playVideo: () => { window.__stubYt.playerState = 1; },
            pauseVideo: () => { window.__stubYt.playerState = 2; },
            seekTo: (t) => { window.__stubYt.currentTime = Number(t) || 0; },
            setPlaybackRate: () => {},
            getCurrentTime: () => window.__stubYt.currentTime,
            getDuration: () => window.__stubYt.duration,
            getPlayerState: () => window.__stubYt.playerState,
            getVideoData: () => ({ title: window.__stubYt.title })
          };
        }
      };
    });

    await page.goto(url, { waitUntil: 'networkidle' });
    await page.evaluate(() => switchView('video'));
    await page.waitForTimeout(250);

    // 1. Check YT.Player playerVars & real duration (trigger YT player creation explicitly since default lesson uses zh-CN TTS)
    const ytCheck = await page.evaluate(() => {
      playerMode = 'youtube';
      createOrLoadYTPlayer('testVideoId');
      syncDurationFromYouTubePlayer();
      return {
        playerVars: window.__stubYt.playerVars,
        totalText: document.getElementById('studio-time-total')?.textContent,
        progressText: document.getElementById('studio-lesson-progress-text')?.textContent
      };
    });
    assert.equal(ytCheck.playerVars.controls, 0, 'controls must be 0');
    assert.equal(ytCheck.playerVars.cc_load_policy, 0, 'cc_load_policy must be 0');
    assert.equal(ytCheck.playerVars.rel, 0, 'rel must be 0');
    assert.equal(ytCheck.playerVars.playsinline, 1, 'playsinline must be 1');
    assert.equal(ytCheck.totalText, '03:00', 'studio-time-total must reflect getDuration()=180');
    assert.match(ytCheck.progressText || '', /^\d+%$/, 'progress text must be integer % (not e%)');
    results.push('PASS: YT playerVars (controls=0), getDuration()=03:00, and progress integer %');

    // 2. Check subtitle sync at 0s, 2s, 6s, 11s, 15s (builtin lesson 0: 0-4.2, 4.2-8.5, 8.5-13.0, 13.0-17.5)
    const checkpoints = [
      { t: 0, expectedIdx: 0 },
      { t: 2, expectedIdx: 0 },
      { t: 6, expectedIdx: 1 },
      { t: 11, expectedIdx: 2 },
      { t: 15, expectedIdx: 3 }
    ];
    for (const cp of checkpoints) {
      const activeIdx = await page.evaluate((sec) => {
        window.__stubYt.currentTime = sec;
        syncPlaybackTick();
        return playingCueIdx;
      }, cp.t);
      assert.equal(activeIdx, cp.expectedIdx, `At ${cp.t}s expected cue ${cp.expectedIdx}, got ${activeIdx}`);
    }
    results.push('PASS: Subtitle sync at 0s, 2s, 6s, 11s, 15s');

    // 3. Check Đồng bộ Sub offset (-0.5s / +0.5s)
    const offsetCheck = await page.evaluate(() => {
      window.__stubYt.currentTime = 4.0; // cue 0 ends at 4.2
      shiftLessonSubOffset(0.5); // effectiveTime = 4.5 -> cue 1
      syncPlaybackTick();
      const idxPlus = playingCueIdx;
      resetLessonSubOffset();
      syncPlaybackTick();
      const idxReset = playingCueIdx;
      return { idxPlus, idxReset };
    });
    assert.equal(offsetCheck.idxPlus, 1, 'Offset +0.5s at 4.0s should advance to cue 1');
    assert.equal(offsetCheck.idxReset, 0, 'Reset offset at 4.0s should return to cue 0');
    results.push('PASS: Đồng bộ Sub offset (+0.5s / 0.0s)');

    // 4. Unified active cue border (indigo)
    const splitStateCheck = await page.evaluate(() => {
      jumpToCue(0, true);
      window.__stubYt.currentTime = 1.0;
      syncPlaybackTick();
      const el0 = document.getElementById('studio-cue-0')?.className || '';
      return { playingCueIdx, selectedCueIdx, el0 };
    });
    assert.equal(splitStateCheck.playingCueIdx, 0);
    assert.equal(splitStateCheck.selectedCueIdx, 0);
    assert.ok(splitStateCheck.el0.includes('indigo'), 'Active cue must have unified indigo border');
    results.push('PASS: Unified active cue state (indigo)');

    // 4b. Dictation star slots + 44px tools + cue pills + speed cycle + bottom bar + 27 Grammar points
    await page.evaluate(() => switchStudioTab('dictation'));
    const dictCheck = await page.evaluate(() => ({
      slotsCount: document.querySelectorAll('#dictation-slots-grid [data-dc-slot]').length,
      slotTexts: Array.from(document.querySelectorAll('#dictation-slots-grid [data-dc-slot]')).map(b => b.textContent),
      maskVisible: !document.getElementById('studio-video-mask')?.classList.contains('hidden'),
      fallbackOrig: document.getElementById('fallback-stage-orig')?.textContent || '',
      cuePillsCount: document.querySelectorAll('#studio-cue-pills [data-cue-pill]').length,
      hasBottomBar: Boolean(document.getElementById('studio-bottom-bar')),
      speedLabel: document.getElementById('btn-speed-cycle')?.textContent,
      pinyinHintBefore: Boolean(document.getElementById('dc-hint-pinyin'))
    }));
    assert.ok(dictCheck.slotsCount > 0, 'Dictation tab must render * slots immediately');
    assert.ok(dictCheck.slotTexts.every(t => t === '*'), 'Unrevealed dictation slots must only contain *');
    assert.ok(dictCheck.maskVisible, '18% video mask must be visible in Dictation mode');
    assert.equal(dictCheck.fallbackOrig, '', 'Fallback stage must hide Hanzi in Dictation mode');
    assert.equal(dictCheck.cuePillsCount, 5, 'Cue pills must render 5 quick buttons');
    assert.ok(dictCheck.hasBottomBar, 'Fixed bottom action bar must exist');
    assert.equal(dictCheck.speedLabel, '1.0x', 'Speed cycle button must start at 1.0x');
    assert.equal(dictCheck.pinyinHintBefore, false, 'Pinyin hint must not be in DOM when toggled off');
    results.push(`PASS: Ergonomic player, cue pills (${dictCheck.cuePillsCount}), * slots (${dictCheck.slotsCount}), & bottom bar`);

    await page.evaluate(() => switchView('grammar'));
    await page.waitForTimeout(150);
    const grammarCount = await page.locator('#grammar-cards-grid article').count();
    assert.equal(grammarCount, 27, 'Grammar tab must display all 27 HSK 1-3 points');
    results.push('PASS: Grammar tab displays 27 HSK 1-3 points');

    // 5. Pinyin original tones (no 一/不 tone sandhi)
    const pinyinResults = await page.evaluate(() => ({
      nihao: getChinesePinyin('你好'),
      budui: getChinesePinyin('不对'),
      yiqi: getChinesePinyin('一起'),
      yige: getChinesePinyin('一个')
    }));
    assert.ok(pinyinResults.budui.includes('bù'), `Expected original tone bù in 不对, got: ${pinyinResults.budui}`);
    assert.ok(pinyinResults.yiqi.includes('yī'), `Expected original tone yī in 一起, got: ${pinyinResults.yiqi}`);
    assert.ok(pinyinResults.yige.includes('yī'), `Expected original tone yī in 一个, got: ${pinyinResults.yige}`);
    assert.ok(pinyinResults.nihao.includes('nǐ'), `Expected nǐ in 你好, got: ${pinyinResults.nihao}`);
    results.push(`PASS: Pinyin original tones (${JSON.stringify(pinyinResults)})`);

    // 6. Export JSON schema validation across stages 1..4 + no ID collision
    for (const stage of [1, 2, 3, 4]) {
      const exported = await page.evaluate((st) => {
        return buildTingflowLessonPayload({
          title: `Kiểm thử Stage ${st}`,
          level: 'HSK 3',
          stage: st,
          recommendedSpeed: 1.1,
          sourceType: 'youtube',
          youtubeId: 'M7lc1UVf-VE',
          duration: 25,
          cues: [
            { start: 0, end: 4.5, text: '你好，请问这里可以扫码点单吗？', translation: 'Xin chào, ở đây quét mã được không?' },
            { start: 4.5, end: 9.0, text: '我要一杯冰美式，不加糖。', translation: 'Tôi lấy một ly Americano đá, không đường.' }
          ]
        });
      }, stage);

      const validation = validateLesson(exported);
      assert.equal(validation.valid, true, `Stage ${stage} export invalid: ${validation.errors.join('; ')}`);
      assert.equal(exported.stage, stage);
      assert.equal(exported.recommended_speed, 1.1);
      assert.ok(exported.id.startsWith('lab-'), `Exported id must start with lab-, got ${exported.id}`);
      assert.ok(!existingIds.has(exported.id), `Exported id collided with Tingflow data/: ${exported.id}`);
      assert.deepEqual(exported.sentences[0].audio_xray, [], 'audio_xray must be empty []');
      assert.deepEqual(exported.sentences[0].cloze_targets, [], 'cloze_targets must be empty []');
    }
    results.push('PASS: Tingflow JSON export validated for stages 1, 2, 3, 4 with no ID collision');

    console.log('\n=== PLAYWRIGHT QA SUMMARY ===');
    for (const line of results) console.log(line);
    console.log('ALL TESTS PASSED');
  } finally {
    await browser.close();
    server.close();
  }
}

run().catch((err) => {
  console.error('TEST FAILED:', err);
  process.exit(1);
});
