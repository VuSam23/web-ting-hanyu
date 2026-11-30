import { gradePinyinSyllables, parsePinyinSyllables } from './pinyinGrader.js';

const HANZI_ONLY_RE = /[\u4e00-\u9fff]/;
const PUNCT_AND_SPACE_RE = /[\s\u3000.,!?;:'"“”‘’。，！？；：、（）()【】\[\]—…·]+/g;
const LATIN_RE = /[a-zA-Z]/;

/**
 * Extracts only Hanzi characters from a sentence (ignoring punctuation and spaces).
 */
export function extractTargetHanziChars(sentenceHanzi) {
  return Array.from(String(sentenceHanzi || '')).filter((ch) => HANZI_ONLY_RE.test(ch));
}

/**
 * Strips punctuation and whitespace from user dictation input.
 */
export function cleanDictationInput(input) {
  return String(input || '').replace(PUNCT_AND_SPACE_RE, '');
}

/**
 * Computes Longest Common Subsequence (LCS) matched index pairs [targetIdx, userIdx].
 */
export function computeLcsPairs(targetChars, userChars) {
  const n = targetChars.length;
  const m = userChars.length;
  const dp = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0));

  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      if (targetChars[i] === userChars[j]) {
        dp[i][j] = 1 + dp[i + 1][j + 1];
      } else {
        dp[i][j] = Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }
  }

  const pairs = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (targetChars[i] === userChars[j]) {
      pairs.push([i, j]);
      i += 1;
      j += 1;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      i += 1;
    } else {
      j += 1;
    }
  }
  return pairs;
}

/**
 * Grades Hanzi dictation using LCS alignment so omitted/extra chars do not shift
 * subsequent correct characters into false errors.
 * Never exposes unrevealed target characters in returned display values.
 */
export function gradeHanziDictation({
  targetChars = [],
  userInput = '',
  revealedIndices = [],
  hintUsed = false
} = {}) {
  const N = targetChars.length;
  const clean = cleanDictationInput(userInput);
  const revealedSet = new Set(revealedIndices);

  if (LATIN_RE.test(clean)) {
    const slots = targetChars.map((_, idx) => {
      const isRev = revealedSet.has(idx);
      return {
        index: idx,
        status: isRev ? 'revealed' : 'empty',
        display: isRev ? targetChars[idx] : '*'
      };
    });
    return {
      mode: 'hanzi',
      latinWarning: true,
      total: N,
      correctCount: 0,
      accuracy: 0,
      nextIndex: 0,
      extraChars: [],
      hintUsed: Boolean(hintUsed),
      countedForProgress: false,
      slots
    };
  }

  const userChars = Array.from(clean);
  const pairs = computeLcsPairs(targetChars, userChars);
  const matchedTargetSet = new Set(pairs.map(([t]) => t));
  const wrongByTarget = new Map();
  const extraChars = [];

  // Assign unmatched user chars within each gap between matched LCS anchors
  const sentinels = [...pairs, [N, userChars.length]];
  let prevT = -1;
  let prevU = -1;
  for (const [tIdx, uIdx] of sentinels) {
    const tGap = [];
    for (let t = prevT + 1; t < tIdx; t++) {
      if (!matchedTargetSet.has(t)) tGap.push(t);
    }
    const uGap = [];
    for (let u = prevU + 1; u < uIdx; u++) {
      uGap.push(userChars[u]);
    }
    const pairCount = Math.min(tGap.length, uGap.length);
    for (let k = 0; k < pairCount; k++) {
      wrongByTarget.set(tGap[k], uGap[k]);
    }
    for (let k = pairCount; k < uGap.length; k++) {
      extraChars.push(uGap[k]);
    }
    prevT = tIdx;
    prevU = uIdx;
  }

  let correctCount = 0;
  let firstUnfilled = -1;

  const slots = targetChars.map((expectedChar, idx) => {
    if (matchedTargetSet.has(idx)) {
      correctCount += 1;
      return { index: idx, status: 'correct', display: expectedChar };
    }
    if (revealedSet.has(idx)) {
      return { index: idx, status: 'revealed', display: expectedChar };
    }
    if (wrongByTarget.has(idx)) {
      return { index: idx, status: 'wrong', display: wrongByTarget.get(idx) };
    }
    if (firstUnfilled === -1) firstUnfilled = idx;
    return { index: idx, status: 'empty', display: '*' };
  });

  const accuracy = N > 0 ? Math.round((correctCount / N) * 100) : 100;

  return {
    mode: 'hanzi',
    latinWarning: false,
    total: N,
    correctCount,
    accuracy,
    nextIndex: firstUnfilled,
    extraChars,
    hintUsed: Boolean(hintUsed),
    countedForProgress: !hintUsed && accuracy === 100 && extraChars.length === 0,
    slots
  };
}

/**
 * Grades Pinyin dictation syllable-by-syllable (3 levels: exact / tone_mismatch / wrong).
 */
export function gradePinyinDictation({
  expectedPinyin = '',
  userInput = '',
  hintUsed = false
} = {}) {
  const res = gradePinyinSyllables(expectedPinyin, userInput);
  const accuracy = res.total > 0 ? Math.round((res.exactCount / res.total) * 100) : 0;
  return {
    mode: 'pinyin',
    latinWarning: false,
    total: res.total,
    correctCount: res.exactCount,
    hasToneMismatch: res.hasToneMismatch,
    accuracy,
    hintUsed: Boolean(hintUsed),
    countedForProgress: !hintUsed && res.isExact,
    syllables: res.syllables
  };
}

export function getAlignedCharPinyins(sentenceHanzi, sentencePinyin) {
  const chars = extractTargetHanziChars(sentenceHanzi);
  const syls = parsePinyinSyllables(sentencePinyin);
  return chars.map((_, idx) => syls[idx]?.raw || '');
}
