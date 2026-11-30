/**
 * Strict Pinyin syllable & tone grader.
 * Separates base syllable from tone (1-4, neutral = 0) and distinguishes:
 * - 'exact': base syllable + tone match
 * - 'tone_mismatch': base syllable matches, tone differs
 * - 'wrong': base syllable differs or missing
 */

const TONE_CHAR_MAP = {
  'ā': ['a', 1], 'á': ['a', 2], 'ǎ': ['a', 3], 'à': ['a', 4],
  'ē': ['e', 1], 'é': ['e', 2], 'ě': ['e', 3], 'è': ['e', 4],
  'ī': ['i', 1], 'í': ['i', 2], 'ǐ': ['i', 3], 'ì': ['i', 4],
  'ō': ['o', 1], 'ó': ['o', 2], 'ǒ': ['o', 3], 'ò': ['o', 4],
  'ū': ['u', 1], 'ú': ['u', 2], 'ǔ': ['u', 3], 'ù': ['u', 4],
  'ǖ': ['ü', 1], 'ǘ': ['ü', 2], 'ǚ': ['ü', 3], 'ǜ': ['ü', 4],
  'ń': ['n', 2], 'ň': ['n', 3], 'ǹ': ['n', 4]
};

const STRIP_PUNCT_RE = /[.,!?;:"“”‘’。，！？；：、（）()【】\[\]]+/g;

/**
 * Normalizes a single Pinyin syllable into { raw, base, tone }.
 * Supports tone marks (nǐ), numeric tones (ni3, ma0, ma5 -> 0), and v <-> ü (lv4 -> lü,4).
 */
export function parseSingleSyllable(token) {
  const raw = String(token || '').trim().toLowerCase();
  if (!raw) return null;

  let tone = 0;
  let core = raw;

  const numMatch = core.match(/^([a-züvāáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜńňǹ]+)([0-5])$/);
  if (numMatch) {
    core = numMatch[1];
    const num = Number(numMatch[2]);
    tone = num === 5 ? 0 : num;
  }

  let base = '';
  for (const ch of core) {
    if (TONE_CHAR_MAP[ch]) {
      const [plain, detectedTone] = TONE_CHAR_MAP[ch];
      base += plain;
      if (tone === 0) tone = detectedTone;
    } else if (ch === 'v') {
      base += 'ü';
    } else {
      base += ch;
    }
  }

  if (!base) return null;
  return { raw, base, tone };
}

/**
 * Splits Pinyin input into syllable tokens.
 * Respects apostrophe boundaries (e.g., "xi'an" -> ["xi", "an"], "xian" -> ["xian"])
 * and numeric tone boundaries (e.g., "ni3hao3" -> ["ni3", "hao3"]).
 */
export function parsePinyinSyllables(input) {
  if (typeof input !== 'string') return [];
  const cleaned = input
    .trim()
    .replace(STRIP_PUNCT_RE, ' ')
    .replace(/['’]+/g, ' ')
    .replace(/([0-5])(?=[a-züvāáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜ])/gi, '$1 ');

  return cleaned
    .split(/\s+/)
    .map(parseSingleSyllable)
    .filter(Boolean);
}

/**
 * Grades user Pinyin against expected Pinyin syllable-by-syllable.
 */
export function gradePinyinSyllables(expectedPinyin, userPinyin) {
  const expected = parsePinyinSyllables(expectedPinyin);
  const actual = parsePinyinSyllables(userPinyin);

  if (expected.length === 0) {
    return {
      isExact: false,
      hasToneMismatch: false,
      exactCount: 0,
      total: 0,
      syllables: []
    };
  }

  const len = Math.max(expected.length, actual.length);
  const syllables = [];

  for (let i = 0; i < len; i++) {
    const exp = expected[i] || null;
    const usr = actual[i] || null;

    if (!exp || !usr) {
      syllables.push({
        index: i,
        expected: exp?.raw || '',
        actual: usr?.raw || '',
        status: 'wrong'
      });
      continue;
    }

    if (usr.base !== exp.base) {
      syllables.push({
        index: i,
        expected: exp.raw,
        actual: usr.raw,
        status: 'wrong'
      });
    } else if (usr.tone !== exp.tone) {
      syllables.push({
        index: i,
        expected: exp.raw,
        actual: usr.raw,
        status: 'tone_mismatch'
      });
    } else {
      syllables.push({
        index: i,
        expected: exp.raw,
        actual: usr.raw,
        status: 'exact'
      });
    }
  }

  const exactCount = syllables.filter((s) => s.status === 'exact').length;
  const hasToneMismatch = syllables.some((s) => s.status === 'tone_mismatch');
  const isExact = actual.length === expected.length && exactCount === expected.length;

  return {
    isExact,
    hasToneMismatch,
    exactCount,
    total: expected.length,
    syllables
  };
}
