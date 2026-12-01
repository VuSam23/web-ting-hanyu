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

    // Case 1: Invariant Check + word_timestamps split vs needs_split flag
    const case1 = await page.evaluate(() => {
      const orig = '用这个吧卫生巾既能抑菌还超吸收这么好';
      const punctuatedValid = '用这个吧。卫生巾。既能抑菌。还超吸收。这么好。';
      const punctuatedAltered = '用这个吧。卫生纸。既能抑菌。还超吸收。这么好。';

      const words = [
        { word: '用这个吧', start: 81.0, end: 81.8 },
        { word: '卫生巾', start: 81.9, end: 82.6 },
        { word: '既能抑菌', start: 82.7, end: 83.6 },
        { word: '还超吸收', start: 83.7, end: 84.6 },
        { word: '这么好', start: 84.7, end: 85.4 }
      ];

      const splitWithWords = splitCueWithWordTimestamps(
        { start: 81.0, end: 85.4, text: orig, word_timestamps: words },
        punctuatedValid
      );
      const splitRejectedAltered = splitCueWithWordTimestamps(
        { start: 81.0, end: 85.4, text: orig, word_timestamps: words },
        punctuatedAltered
      );
      const noWordsFlagged = splitCueWithWordTimestamps(
        { start: 81.0, end: 85.4, text: orig },
        punctuatedValid
      );
      return { splitWithWords, splitRejectedAltered, noWordsFlagged };
    });

    assert.equal(case1.splitWithWords.length, 5, 'Case 1a: Must split into 5 cues when word_timestamps present');
    assert.equal(case1.splitWithWords[0].text, '用这个吧。');
    assert.equal(case1.splitWithWords[0].start, 81.0);
    assert.equal(case1.splitWithWords[4].text, '这么好。');
    assert.equal(case1.splitWithWords[4].end, 85.4);
    assert.equal(case1.splitRejectedAltered.length, 1, 'Case 1b: Invariant violation (1 char altered) must discard AI output');
    assert.equal(case1.splitRejectedAltered[0].text, '用这个吧卫生巾既能抑菌还超吸收这么好');
    assert.equal(case1.noWordsFlagged.length, 1, 'Case 1c: Missing word_timestamps must keep original cue intact');
    assert.equal(case1.noWordsFlagged[0].needs_split, true, 'Case 1c: Missing word_timestamps must flag needs_split=true');

    // Case 2: Short cue "看喷泉？" is preserved (not dropped)
    const case2 = await page.evaluate(() => {
      const raw = [
        { start: 75.0, end: 78.0, text: '我们去前面看看吧。' },
        { start: 80.0, end: 80.8, text: '看喷泉？' },
        { start: 81.0, end: 85.4, text: '用这个吧卫生巾既能抑菌还超吸收这么好' }
      ];
      const guard = applyTranscriptResourceGuards(raw);
      return { ok: guard.ok, cues: guard.cues };
    });
    assert.equal(case2.ok, true);
    assert.ok(case2.cues.some(c => c.text.includes('看喷泉')), 'Case 2: Short cue 看喷泉？ must be preserved');
    assert.equal(case2.cues[2].needs_split, true, 'Long unpunctuated cue without word_timestamps must flag needs_split');

    // Case 3 & 4: Step 2 Wizard ASR review (asr_original + suggested + low_confidence) & Edit/Split-at-cursor/Merge
    await page.evaluate(() => {
      openImportSrtModal();
      editableCues = [
        { start: 80.0, end: 80.8, text: '看喷泉？', asr_original: '看喷泉？' },
        {
          start: 82.7,
          end: 84.6,
          text: '既能抑菌还超吸收',
          asr_original: '既能抑菌还超吸收',
          suggested: '既能抑菌，还超吸收。',
          low_confidence: true,
          needs_split: true
        }
      ];
      goToWizardStep(2);
    });

    assert.equal(await page.locator('[data-s2-badge="low_confidence"]').count(), 1, 'Case 3: Should show low_confidence badge');
    assert.equal(await page.locator('[data-s2-badge="needs_split"]').count(), 1, 'Case 3: Should show needs_split badge');
    assert.equal(await page.locator('[data-s2-suggestion="1"]').count(), 1, 'Case 3: Should show ASR suggestion box');

    // Accept suggestion on cue 1
    await page.click('[data-s2-suggestion="1"] button[data-s2-suggest-action="accept"]');
    const acceptedText = await page.locator('#s2-cue-input-1').inputValue();
    assert.equal(acceptedText, '既能抑菌，还超吸收。', 'Case 4a: Accepting suggestion updates cue text');
    assert.equal(await page.locator('[data-s2-suggestion="1"]').count(), 0, 'Suggestion box closes after accept');

    // Split at cursor position (pos 5) on cue 1
    await page.evaluate(() => {
      const inp = document.getElementById('s2-cue-input-1');
      inp.focus();
      inp.setSelectionRange(5, 5);
    });
    await page.locator('#s2-cues-list > div').nth(1).locator('button[data-s2-action="split"]').click();
    assert.equal(await page.locator('#s2-cues-list > div').count(), 3, 'Case 4b: Split at cursor creates 3 cues');
    assert.equal(await page.locator('#s2-cue-input-1').inputValue(), '既能抑菌，');
    assert.equal(await page.locator('#s2-cue-input-2').inputValue(), '还超吸收。');

    // Merge cue 1 with cue 2
    await page.locator('#s2-cues-list > div').nth(1).locator('button[data-s2-action="merge"]').click();
    assert.equal(await page.locator('#s2-cues-list > div').count(), 2, 'Case 4c: Merge restores 2 cues');

    console.log('PASS: All 4 Cue Split & ASR Review E2E scenarios passed!');
  } finally {
    await browser.close();
    staticSrv.server.close();
  }
}

main().catch((err) => {
  console.error('FAIL:', err);
  process.exit(1);
});

