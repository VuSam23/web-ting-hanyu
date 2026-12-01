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

async function main() {
  const staticSrv = await startStaticServer(ROOT_DIR);
  const browser = await playwright.chromium.launch({ headless: true });

  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    const page = await context.newPage();

    await page.goto(staticSrv.url, { waitUntil: 'domcontentloaded' });
    await page.click('#nav-video');
    await page.waitForSelector('#studio-subtitles-list');

    // Case 1: True repeats (3 pairs = 6 cues) -> keeps 6 cues, sets same_as, sends only 3 root cues to AI
    const case1 = await page.evaluate(async () => {
      const raw = [
        { start: 0, end: 3.5, text: '我喜欢喝茶。' },
        { start: 4.0, end: 6.0, text: '我喜欢喝茶。' },
        { start: 7.0, end: 10.5, text: '今天天气很好。' },
        { start: 11.0, end: 13.0, text: '今天天气很好。' },
        { start: 14.0, end: 17.5, text: '明天我去北京。' },
        { start: 18.0, end: 20.0, text: '明天我去北京。' }
      ];
      editableCues = detectRepeatClusters(raw);
      wizardSkipRepeatTranslate = true;

      let sentTexts = [];
      const origFetch = window.fetch;
      window.fetch = async (url, opts) => {
        if (String(url).includes('/api/translate')) {
          const body = JSON.parse(opts.body);
          sentTexts = body.texts || [];
          return new Response(JSON.stringify({
            translations: sentTexts.map((t, idx) => `Dịch gốc #${idx + 1}: ${t}`),
            source: 'mock',
            draft: true
          }), { status: 200 });
        }
        return origFetch(url, opts);
      };
      try {
        await batchGeneratePinyinAndVi();
      } finally {
        window.fetch = origFetch;
      }
      return {
        totalLen: editableCues.length,
        sentLen: sentTexts.length,
        cue0: editableCues[0],
        cue1: editableCues[1],
        cue4: editableCues[4],
        cue5: editableCues[5]
      };
    });
    assert.equal(case1.totalLen, 6, 'Case 1: Must keep all 6 cues');
    assert.equal(case1.sentLen, 3, 'Case 1: Must send ONLY 3 root cues to AI');
    assert.equal(case1.cue0.repeat_index, 0);
    assert.equal(case1.cue0.cue_speed, 'slow', 'Longer duration first cue should be marked slow');
    assert.equal(case1.cue1.repeat_index, 1);
    assert.equal(case1.cue1.same_as, 0);
    assert.equal(case1.cue1.translation, case1.cue0.translation, 'Repeat cue must copy translation from root');
    assert.equal(case1.cue5.same_as, 4);
    assert.equal(case1.cue5.translation, case1.cue4.translation);

    // Case 2: Fuzzy ASR/Whisper match (punctuation + 1-char diff for >= 6 Hanzi)
    const case2 = await page.evaluate(() => detectRepeatClusters([
      { start: 0, end: 3.0, text: '我今年十八岁了' },
      { start: 3.5, end: 6.5, text: '我今年十八岁啦。' }
    ]));
    assert.equal(case2[0].repeat_group, case2[1].repeat_group, 'Case 2: Fuzzy 1-char diff >=6 Hanzi must group together');
    assert.equal(case2[1].same_as, 0);

    // Case 3: False positive 1 (Different speakers A: vs B:) -> must NOT group
    const case3 = await page.evaluate(() => detectRepeatClusters([
      { start: 0, end: 2.0, text: 'A: 你好' },
      { start: 2.5, end: 4.5, text: 'B: 你好' }
    ]));
    assert.equal(case3[0].repeat_group, undefined, 'Case 3: Different speakers A: and B: must NOT group');
    assert.equal(case3[1].repeat_group, undefined);

    // Case 4: False positive 2 (Gap > 4s: 0-2s and 15-17s) -> must NOT group
    const case4 = await page.evaluate(() => detectRepeatClusters([
      { start: 0, end: 2.0, text: '你好吗？' },
      { start: 15.0, end: 17.0, text: '你好吗？' }
    ]));
    assert.equal(case4[0].repeat_group, undefined, 'Case 4: Gap > 4s must NOT group');
    assert.equal(case4[1].repeat_group, undefined);

    // Case 5: Step 2 Wizard banner + toggle + Dictation skips repeat_index > 0 while Subtitles keeps all
    await page.evaluate(() => {
      openImportSrtModal();
      editableCues = [
        { start: 0, end: 3.5, text: '我喜欢喝茶。', phonetic: 'wǒ xǐ huan hē chá.', translation: 'Tôi thích uống trà.' },
        { start: 4.0, end: 6.0, text: '我喜欢喝茶。', phonetic: 'wǒ xǐ huan hē chá.', translation: 'Tôi thích uống trà.' },
        { start: 7.0, end: 10.0, text: '今天天气很好。', phonetic: 'jīn tiān tiān qì hěn hǎo.', translation: 'Thời tiết hôm nay rất đẹp.' }
      ];
      goToWizardStep(2);
    });
    const bannerVisible = await page.locator('#s2-repeat-banner').evaluate(el => !el.classList.contains('hidden'));
    const bannerText = await page.locator('#s2-repeat-banner-text').textContent();
    assert.ok(bannerVisible, 'Case 5: Step 2 repeat banner must be visible');
    assert.ok(bannerText.includes('1 cụm câu lặp') && bannerText.includes('2 câu gốc thay vì 3 câu'), `Unexpected banner text: ${bannerText}`);

    // Toggle repeat mode off -> back on
    await page.click('#btn-s2-repeat-mode');
    assert.ok((await page.locator('#btn-s2-repeat-mode').textContent()).includes('Dịch toàn bộ từng câu'));
    await page.click('#btn-s2-repeat-mode');
    assert.ok((await page.locator('#btn-s2-repeat-mode').textContent()).includes('Chỉ dịch câu gốc'));

    // Save and test Dictation skips cue 1 (repeat_index=1) -> goes directly from 0 to 2
    await page.evaluate(() => saveImportedLesson());
    await page.waitForSelector('#import-srt-modal', { state: 'hidden', timeout: 5000 });
    const subCardCount = await page.locator('#studio-subtitles-list > div').count();
    assert.equal(subCardCount, 3, 'Subtitles tab must keep all 3 cues');

    await page.click('#tab-studio-dictation');
    await page.evaluate(() => { jumpToCue(0, false); nextStudioCue(); });
    assert.equal(await page.evaluate(() => currentCueIdx), 2, 'Dictation nextStudioCue must skip repeat_index=1 (idx 1) and jump to idx 2');

    console.log('PASS: All 5 Smart Repeat Detection E2E scenarios passed!');
  } finally {
    await browser.close();
    staticSrv.server.close();
  }
}

main().catch((err) => {
  console.error('FAIL:', err);
  process.exit(1);
});

