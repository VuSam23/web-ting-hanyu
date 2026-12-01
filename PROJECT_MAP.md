# HanFlow 中文 (ting-chinese) — PROJECT_MAP.md (<= 120 dòng)

## index.html (Single-file SPA, ~6100L)
- **Navbar & Views:** `#nav-home`, `#nav-video`, `#nav-focus`, `#nav-exam`, `#nav-grammar`, `#mobile-menu`, `switchView(view)`
- **View 1 (`#view-home`):** Hero + Interactive Demo (`demoCues`, `switchDemoTab`, `checkDemoDictation`)
- **View 2 (`#view-video` — Studio):**
  - Header & Library: `#studio-lesson-pills` (`renderLessonPills`, `deduplicateCustomLessons`, `getAllLessons`), `#lib-scope-tabs` (`setVideoLibraryScope`), `#video-search-input` (`onVideoLibrarySearch`), `#video-sort-select` (`onVideoLibrarySort`), `#video-category-chips` (`setVideoLibraryCategory`), `#video-grid` (`renderVideoLibrary`), Community Cache-First (`fetchCommunityVideos`, `checkCommunityVideo`, `publishCommunityVideo`, `checkAndOpenCommunityHit`)
  - Left Player: `#yt-player-container`, `#bilibili-player-iframe`, `#local-video-player`, `#fallback-player-overlay`, `#studio-video-mask` (full-frame Audio-Only cover), `#btn-video-mask` (`toggleVideoMask`), `#btn-autoplay-toggle` (`togglePracticeAutoplay`), `#btn-speed-cycle` (0.75x/1x/1.25x), `#btn-player-gear` (`#player-gear-popover` sub-offset & auto-pause), `#studio-cue-pills` (`renderCuePills()`), `#studio-bottom-bar` (fixed thumb bar)
  - Tab 1 (`#panel-studio-sub`): `#toggle-tone-colors`, `#btn-studio-settings` (`#studio-hsk-standard` inside `#studio-settings-popover`), `#studio-subtitles-list`, `renderStudioSubtitles()`, `highlightAndScrollCue()`, `segmentChineseWords()`
  - Tab 2 (`#panel-studio-dictation`): `#dictation-slots-grid` (underlined `*` rounded cells), `#dc-tool-speak/hint/pinyin/vi` (>=44px), `#studio-dictation-input` (>=16px, IME guarded), `#btn-dictation-mode`, `renderDictationSlots()`, `checkStudioDictation()`, `hintOneWordDictation()`, `revealDictationSlot()`
  - Tab 3 (`#panel-studio-shadowing`): `#shadow-target-*`, `toggleShadowRecording()`
  - Tab 4 (`#panel-studio-translate`): Todomo-style `SIMPLIFIED CHINESE` card, circular `#translate-cue-pills`, `#studio-translate-input` (IME guarded + auto-focus), bottom icon toolbar (`Nghe lại`, `T`, `Làm lại`), Single-Cue Auto-Stop (`syncPlaybackTick`, `jumpToCue`), `submitStudioTranslation()`, `rateTranslateCue()`, `extractVietnameseKeywords()` (`reviewed` vs `ai_draft`), Zero-DOM-leak in `renderStudioSubtitles()`
- **View 3 (`#view-focus`):** Pomodoro & Ambient audio mixer
- **View 4 (`#view-exam`):** HSK 1–6 mock exam simulator
- **View 5 (`#view-grammar`):** `GRAMMAR_HSK_1_3` (27 points), `#grammar-level-tabs`, `#grammar-search-input`, `#grammar-cards-grid`, `renderGrammarCards()`, `toggleGrammarRecall()`, `speakGrammarSample()`

## js/core/, data/ & styles/ (Shared with Tingflow)
- `js/core/dictationSlots.js` (185L): `extractTargetHanziChars`, `gradeHanziDictation`, `gradePinyinDictation`
- `js/core/pinyinGrader.js` (144L): `parseSingleSyllable`, `parsePinyinSyllables`, `gradePinyinSyllables`
- `data/grammar-hsk-1-3.json` (421L): 27 HSK 1–3 grammar points
- `data/hsk2-vocab-1-3.json` (4223L): HSK 1–3 vocabulary list
- `styles/dictation.css` (189L) & `styles/grammar.css` (203L): HanFlow-themed dictation slots & grammar cards

## backend/
- `backend/main.py`: FastAPI server (`/api/translate`, `/api/videos`, health, YT extraction, `no_zh_caption` guard, `check_hanzi_density` raw JP/KR >5% + cue-ratio >=30%, `_detect_chinese_audio_via_samples` + Whisper post-check, IP rate limit)
- `backend/rate_limit.py`: Shared IP hourly (10/h) & daily (25/d) rate limiter + global `MAX_DAILY_AI_BATCHES` (300/d) ceiling
- `backend/community_store.py`: Community video store (`GET /api/videos`, `POST /api/videos`, 5-part `(video_id, start_sec, end_sec, lang, version)` key, size guards)
- `supabase/schema.sql`: PostgreSQL schema (`CHECK` size/ID/segment guards, 5-part `UNIQUE`, `MAX(version)+1` trigger/RPC, RLS append-only)
- `backend/translate.py`: Gemini/backend translation (`POST /api/translate` with 25-cue batching, 2-cue `context_only` overlap, 1.5s `asyncio.sleep` cooldown, retry)
- `backend/requirements.txt`, `backend/Dockerfile`, `backend/start-backend.bat`

## qa/
- `qa/test-player-sync.mjs`: Playwright E2E suite (YT controls=0, subtitle sync, offset, tones, Tingflow JSON export)
- `qa/test-community-videos.mjs`: Playwright E2E suite (Community Video Library: Create Video A -> Save -> Paste Video A URL -> Instant Cache-First Open without AI)
- `qa/test-translation-mode.mjs`: Playwright E2E suite (Luyện dịch Trung → Việt: Zero-DOM-leak, IME guard, keyword hints vs `ai_draft` warning, XSS-safe `textContent`)
- `qa/test-repeat-detection.mjs`: Playwright E2E suite (0-token repeat clusters, fuzzy Levenshtein, speaker/gap guards, Step 2 banner, Dictation skip)
- `qa/test-cue-split-review.mjs`: Playwright E2E suite (Invariant Check, `word_timestamps` split vs `needs_split`, short cue `看喷泉？`, ASR review & Step 2 cursor split/merge)
- `qa/validator.js`: Lesson schema validator
- `qa/MANUAL_CHECKLIST.md`: Manual QA checklist
