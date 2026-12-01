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

    let alertTriggered = false;
    page.on('dialog', async (dialog) => {
      alertTriggered = true;
      await dialog.dismiss();
    });

    const reviewedLesson = {
      id: 'test-tr-reviewed-1',
      title: 'Bài kiểm tra Luyện dịch Reviewed',
      level: 'HSK 2',
      status: 'reviewed',
      sourceType: 'youtube',
      youtubeId: 'dQw4w9WgXcQ',
      duration: 12,
      isCustom: true,
      cues: [
        { start: 0, end: 5, text: '我喜欢喝热茶。', phonetic: 'wǒ xǐ huan hē rè chá.', translation: 'Tôi rất thích uống trà nóng mỗi sáng.' },
        { start: 5, end: 10, text: '今天天气真好。', phonetic: 'jīn tiān tiān qì zhēn hǎo.', translation: 'Thời tiết hôm nay thật đẹp <script>alert(1)</script>.' }
      ]
    };

    const draftLesson = {
      id: 'test-tr-draft-1',
      title: 'Bài kiểm tra Luyện dịch AI Draft',
      level: 'HSK 2',
      status: 'ai_draft',
      sourceType: 'youtube',
      youtubeId: '9bZkp7q19f0',
      duration: 6,
      isCustom: true,
      cues: [
        { start: 0, end: 5, text: '欢迎来到北京。', phonetic: 'huān yíng lái dào běi jīng.', translation: 'Chào mừng bạn đến Bắc Kinh du lịch.' }
      ]
    };

    await page.addInitScript(({ reviewed, draft }) => {
      localStorage.setItem('corodomo_zh_lessons_v1', JSON.stringify([reviewed, draft]));
    }, { reviewed: reviewedLesson, draft: draftLesson });

    await page.goto(staticSrv.url, { waitUntil: 'domcontentloaded' });
    await page.click('#nav-video');
    await page.waitForSelector('#tab-studio-translate');

    // Load reviewed lesson & switch to Luyện dịch tab
    await page.evaluate(() => loadLessonIntoStudio('test-tr-reviewed-1'));
    await page.click('#tab-studio-translate');
    await page.waitForSelector('#panel-studio-translate:not(.hidden)');

    // Test repeat-cluster annotation & non-Hanzi intro filtering via cleanAndMergeCues
    const mergedCues = await page.evaluate(() => cleanAndMergeCues([
      { start: 0, end: 1.5, text: 'Welcome to HSK Listening Channel!' },
      { start: 0, end: 3.0, text: '今天天气真好。' },
      { start: 3.5, end: 6.5, text: '今天天气真好' }
    ]));
    assert.equal(mergedCues.length, 2, 'Non-Hanzi intro must be dropped while keeping both repeated Hanzi cues with own timestamps');
    assert.equal(mergedCues[0].repeat_index, 0, 'First cue must have repeat_index=0');
    assert.equal(mergedCues[0].repeatCount, 2, 'First cue must have repeatCount=2');
    assert.equal(mergedCues[1].repeat_index, 1, 'Second cue must have repeat_index=1');
    assert.equal(mergedCues[1].same_as, 0, 'Second cue must point same_as=0');

    // Test 5 language/cue-ratio filter cases: (1) English, (2) vi-only no_zh_caption UI, (3) JP Kanji+Kana >5%, (4) Instrumental [Âm nhạc], (5) 3-line HSK bilingual
    const guardCheck = await page.evaluate(() => {
      const englishOnly = applyTranscriptResourceGuards([
        { start: 0, end: 3, text: 'Hello everyone welcome to my English podcast channel today!' },
        { start: 3, end: 6, text: 'Let us practice listening together.' }
      ]);
      const noZhHtml = formatBackendCaptionErrorHtml({ reason: 'no_zh_caption', available_langs: ['vi'] });
      const jpKanjiKana = applyTranscriptResourceGuards([
        { start: 0, end: 3, text: '日本の経済新聞を読みますか。' },
        { start: 3, end: 5, text: '東京の天気はとてもいいです。' }
      ]);
      const instrumental = applyTranscriptResourceGuards([
        { start: 0, end: 3, text: '[Âm nhạc]' },
        { start: 3, end: 6, text: '[Music]' }
      ]);
      const hsk3Line = applyTranscriptResourceGuards([
        { start: 0, end: 4, text: 'wǒ jīn nián shí bā suì le.\n我今年十八岁了。\nNăm nay tôi mười tám tuổi.' }
      ]);
      const longCueText = '今天我们一起来学习汉语听力练习每天都要认真听一遍然后自己翻译成越南语这样才能提高水平加油吧朋友们每天进步一点点。';
      const manyCues = Array.from({ length: 135 }, (_, i) => ({
        start: i * 5,
        end: i * 5 + 3,
        text: i === 0 ? longCueText : `第${i}句中文练习`
      }));
      const trimmedRes = applyTranscriptResourceGuards(manyCues);
      return {
        enOk: englishOnly.ok,
        noZhHasMsg: noZhHtml.includes('Không tìm thấy phụ đề tiếng Trung có sẵn'),
        jpOk: jpKanjiKana.ok,
        jpReason: jpKanjiKana.reason,
        instOk: instrumental.ok,
        hskOk: hsk3Line.ok,
        hskText: hsk3Line.cues[0]?.text || '',
        trimmedOk: trimmedRes.ok,
        trimmedFlag: trimmedRes.trimmed,
        trimmedLen: trimmedRes.cues.length,
        firstHanziLen: (trimmedRes.cues[0]?.text.match(/[\u4e00-\u9fff]/g) || []).length,
        batchSize: TRANSLATE_BATCH_SIZE
      };
    });
    assert.equal(guardCheck.enOk, false, 'Case 1: Pure English must be rejected');
    assert.equal(guardCheck.noZhHasMsg, true, 'Case 2: vi-only must show no_zh_caption message');
    assert.equal(guardCheck.jpOk, false, 'Case 3: Japanese with Kanji + >5% Kana must be rejected');
    assert.equal(guardCheck.jpReason, 'non_chinese_jp_kr', 'Case 3: Expected non_chinese_jp_kr reason');
    assert.equal(guardCheck.instOk, false, 'Case 4: Instrumental [Âm nhạc]/[Music] must be rejected');
    assert.equal(guardCheck.hskOk, true, 'Case 5: 3-line HSK bilingual cue must PASS');
    assert.equal(guardCheck.hskText, '我今年十八岁了。', 'Case 5: Must extract clean Hanzi 我今年十八岁了。');
    assert.equal(guardCheck.trimmedOk, true, 'Valid Chinese transcript should pass');
    assert.equal(guardCheck.trimmedFlag, true, '>120 cues must set trimmed=true');
    assert.equal(guardCheck.trimmedLen, 120, 'Cues must be capped at 120');
    assert.equal(guardCheck.firstHanziLen <= 60, true, `Each cue must be <= 60 Hanzi, got ${guardCheck.firstHanziLen}`);
    assert.equal(guardCheck.batchSize, 25, 'AI translate batch size must be 25');

    // Test batch integrity on HTTP 429 rate-limit failure + context_only non-duplication
    const batchIntegrityCheck = await page.evaluate(async () => {
      const origFetch = window.fetch;
      let calls = 0;
      const sentPayloads = [];
      window.fetch = async (url, opts) => {
        if (String(url).includes('/api/translate')) {
          calls++;
          sentPayloads.push(JSON.parse(opts.body));
          if (calls === 1) {
            return new Response(JSON.stringify({ translations: Array(25).fill('Dịch thử') }), { status: 200 });
          }
          return new Response(JSON.stringify({ detail: 'Rate limit 429' }), { status: 429 });
        }
        return origFetch(url, opts);
      };
      try {
        const inputs = Array.from({ length: 28 }, (_, i) => `第${i + 1}句中文`);
        const res = await translateBatchViaBackend(inputs);
        return {
          failed: res.failed,
          failedBatch: res.failedBatch,
          batch1Len: sentPayloads[0]?.texts?.length,
          batch2Len: sentPayloads[1]?.texts?.length,
          batch2Ctx: sentPayloads[1]?.context_only || [],
          translationsLen: res.translations.length
        };
      } finally {
        window.fetch = origFetch;
      }
    });
    assert.equal(batchIntegrityCheck.failed, true, '429 failure after retries must return failed=true');
    assert.equal(batchIntegrityCheck.failedBatch, 2, 'Should report failedBatch=2');
    assert.equal(batchIntegrityCheck.batch1Len, 25, 'Batch 1 should send 25 cues');
    assert.equal(batchIntegrityCheck.batch2Len, 3, 'Batch 2 should send 3 cues (not duplicating context_only)');
    assert.deepEqual(batchIntegrityCheck.batch2Ctx, ['第24句中文', '第25句中文'], 'Batch 2 must include 2 trailing context_only cues from batch 1');
    assert.equal(batchIntegrityCheck.translationsLen, 25, 'Failed batch 2 must not append partial/duplicate translations');

    // Scenario 1: Zero DOM Leak before submission + Left player clutter & full-frame mask check
    const subListTextBefore = await page.locator('#studio-subtitles-list').textContent();
    const refTextBefore = await page.locator('#translate-ref-text').textContent();
    assert.ok(!subListTextBefore.includes('uống trà nóng mỗi sáng'), 'Subtitle list must NOT leak Vietnamese translation before submit');
    assert.equal(refTextBefore.trim(), '', 'Reference box must be empty before submit');
    assert.ok(await page.locator('#studio-cue-pills').evaluate(el => el.classList.contains('hidden')), 'Left #studio-cue-pills must be hidden in Luyện dịch tab');

    // Toggle full-frame mask in Luyện dịch (1-click) -> covers entire video container
    await page.evaluate(() => { clearTimeout(ytLoadTimeout); ytReady = true; playerMode = 'youtube'; applyVideoMaskUI(); });
    await page.click('#btn-video-mask');
    assert.ok(!(await page.locator('#studio-video-mask').evaluate(el => el.classList.contains('hidden'))), 'Full-frame video mask should become visible on 1 click in Luyện dịch');
    const maskCoversFull = await page.locator('#studio-video-mask').evaluate(el => el.classList.contains('inset-0'));
    assert.ok(maskCoversFull, 'Mask must cover full frame (inset-0) to block center hardsubs');
    await page.click('#btn-video-mask');

    // Auto-enable full-frame mask when switching to Dictation tab, then return to Luyện dịch
    await page.click('#tab-studio-dictation');
    assert.ok(!(await page.locator('#studio-video-mask').evaluate(el => el.classList.contains('hidden'))), 'Full-frame mask must auto-enable in Dictation tab');
    await page.click('#tab-studio-translate');

    // Switch to Audio TTS fallback mode -> mask must auto-hide so it does not cover fallback controls
    await page.evaluate(() => togglePlayerMode());
    assert.ok(await page.locator('#studio-video-mask').evaluate(el => el.classList.contains('hidden')), 'Mask must auto-hide in Audio TTS fallback mode');

    // Single-Cue Lock & Autoplay E2E test:
    // (1) Autoplay=OFF by default in Luyện dịch: Play Cue 1 -> pauses at end, stays on Cue 1; Play 2nd time -> rewinds to Cue 1 start
    assert.equal(await page.locator('#btn-autoplay-toggle').getAttribute('aria-pressed'), 'false', 'Autoplay must default to OFF in Luyện dịch');
    await page.click('#studio-play-btn');
    await page.evaluate(() => { simCurrentTime = 4.8; });
    await page.waitForTimeout(350);
    const playbackState1 = await page.evaluate(() => ({
      isPlaying,
      currentCueIdx,
      playingCueIdx,
      activeId: document.activeElement?.id || ''
    }));
    assert.equal(playbackState1.isPlaying, false, 'Player must auto-pause at end of Cue 1');
    assert.equal(playbackState1.currentCueIdx, 0, 'currentCueIdx must stay on Cue 1 (0)');
    assert.equal(playbackState1.playingCueIdx, 0, 'playingCueIdx must stay on Cue 1 (0)');
    assert.equal(playbackState1.activeId, 'studio-translate-input', 'Translation input should be auto-focused after Cue 1 ends');

    // Click Play 2nd time -> rewinds to Cue 1 start and stays on Cue 1
    await page.click('#studio-play-btn');
    const replayState = await page.evaluate(() => ({ isPlaying, currentCueIdx, simCurrentTime }));
    assert.equal(replayState.isPlaying, true, '2nd Play click should start replaying Cue 1');
    assert.equal(replayState.currentCueIdx, 0, '2nd Play click must stay on Cue 1');
    assert.ok(replayState.simCurrentTime < 1.0, `2nd Play click must rewind to Cue 1 start, got ${replayState.simCurrentTime}`);
    await page.evaluate(() => pausePlayback());

    // (2) Click "Tiếp →" -> moves to Cue 2
    await page.click('#panel-studio-translate button:has-text("Tiếp →")');
    assert.equal(await page.evaluate(() => currentCueIdx), 1, 'Clicking Tiếp → must advance to Cue 2 (1)');
    await page.evaluate(() => pausePlayback());

    // (3) Toggle Autoplay=ON -> plays Cue 1 and automatically advances to Cue 2
    await page.click('#btn-autoplay-toggle');
    assert.equal(await page.locator('#btn-autoplay-toggle').getAttribute('aria-pressed'), 'true', 'Autoplay should now be ON');
    await page.click('#translate-cue-pills button[data-tr-cue-pill="0"]');
    await page.evaluate(() => { simCurrentTime = 4.85; });
    await page.waitForTimeout(350);
    assert.equal(await page.evaluate(() => currentCueIdx), 1, 'With Autoplay=ON, player must advance to Cue 2 automatically');
    await page.evaluate(() => pausePlayback());
    await page.click('#translate-cue-pills button[data-tr-cue-pill="0"]');
    await page.evaluate(() => pausePlayback());
    await page.click('#btn-autoplay-toggle'); // restore OFF for remaining assertions

    await page.evaluate(() => { videoMaskActive = true; videoMaskManual = true; playerMode = 'youtube'; applyVideoMaskUI(); });
    assert.ok(!(await page.locator('#studio-video-mask').evaluate(el => el.classList.contains('hidden'))), 'Mask restores when returning to YouTube video mode');

    // Scenario 2: IME guard (compositionstart + Enter with isComposing = true must NOT submit)
    await page.fill('#studio-translate-input', 'Toi thich uong tra');
    await page.evaluate(() => {
      const el = document.getElementById('studio-translate-input');
      el.dispatchEvent(new CompositionEvent('compositionstart', { bubbles: true }));
      el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', isComposing: true, bubbles: true }));
    });
    assert.ok(await page.locator('#translate-result-box').evaluate(el => el.classList.contains('hidden')), 'Enter while isComposing=true must NOT submit');

    await page.evaluate(() => {
      const el = document.getElementById('studio-translate-input');
      el.dispatchEvent(new CompositionEvent('compositionend', { bubbles: true }));
    });

    // Scenario 3: Submit on reviewed lesson -> keyword hints (diacritic-insensitive) + 3 self-eval buttons
    await page.click('#btn-tr-submit');
    await page.waitForSelector('#translate-result-box:not(.hidden)');
    const kwText = await page.locator('#translate-keywords-box').textContent();
    assert.ok(kwText.includes('Từ khóa đã có:') && kwText.includes('uống') && kwText.includes('trà'), `Expected diacritic-insensitive keyword match, got: ${kwText}`);
    assert.ok(kwText.includes('Từ khóa chưa thấy:'), `Expected missing keywords section, got: ${kwText}`);
    assert.ok(!kwText.includes('%'), 'Must NOT display percentage score');
    assert.equal(await page.locator('[data-tr-rate]').count(), 3, 'Should display 3 self-evaluation buttons');

    // Rate "Đúng ý" -> pill turns green
    await page.click('[data-tr-rate="correct"]');
    const pill0Class = await page.locator('#translate-cue-pills button[data-tr-cue-pill="0"]').getAttribute('class');
    assert.ok(pill0Class.includes('bg-emerald-500'), 'Cue pill 1 should turn green after Đúng ý');

    // Scenario 5: XSS-safe rendering via textContent on cue 2
    await page.click('#translate-cue-pills button[data-tr-cue-pill="1"]');
    await page.click('#btn-tr-submit');
    const refTextCue2 = await page.locator('#translate-ref-text').textContent();
    assert.ok(refTextCue2.includes('<script>alert(1)</script>'), `XSS payload must render as literal plain text, got: ${refTextCue2}`);
    assert.equal(alertTriggered, false, 'XSS alert must NOT execute');
    const scriptCountInRef = await page.locator('#translate-ref-text script').count();
    assert.equal(scriptCountInRef, 0, 'No <script> element may be injected into DOM');

    // Scenario 4: Submit on ai_draft lesson -> warning label, NO automatic keyword matching
    await page.evaluate(() => loadLessonIntoStudio('test-tr-draft-1'));
    await page.fill('#studio-translate-input', 'Chao mung den Bac Kinh');
    await page.click('#btn-tr-submit');
    const draftWarn = await page.locator('#translate-draft-warning').textContent();
    assert.ok(draftWarn.includes('Bản dịch AI chưa duyệt — chỉ dùng để tham khảo'), `Expected draft warning, got: ${draftWarn}`);
    assert.ok(await page.locator('#translate-keywords-box').evaluate(el => el.classList.contains('hidden')), 'Keyword matching must be disabled for ai_draft');

    console.log('PASS: All 5 Translation Practice Mode E2E scenarios passed!');
  } finally {
    await browser.close();
    staticSrv.server.close();
  }
}

main().catch((err) => {
  console.error('FAIL:', err);
  process.exit(1);
});

