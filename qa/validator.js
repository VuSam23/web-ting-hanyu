// Source commit: d12c8ea22373f94710a306cd68c71bd709dde2e4 (d:\Project\chinese-listening-training\js\utils\validator.js)
const VALID_MEDIA_TYPES = new Set(['youtube', 'audio']);
const VALID_PHENOMENA = new Set([
  'tone_sandhi',
  'elision',
  'linking',
  'neutral_tone',
  'weak_stress'
]);

/**
 * Validates a lesson object against lesson-schema.json rules.
 * Returns { valid: boolean, errors: string[] }.
 */
export function validateLesson(lesson) {
  const errors = [];
  if (!lesson || typeof lesson !== 'object') {
    return { valid: false, errors: ['Dữ liệu bài học không phải JSON object hợp lệ.'] };
  }

  if (!String(lesson.id || '').trim()) errors.push('Thiếu mã bài học (id).');
  if (!String(lesson.title || '').trim()) errors.push('Thiếu tên bài học (title).');

  const stage = Number(lesson.stage);
  if (!Number.isInteger(stage) || stage < 1 || stage > 4) {
    errors.push('Giai đoạn (stage) phải là số nguyên từ 1 đến 4.');
  }

  if (!lesson.media || typeof lesson.media !== 'object') {
    errors.push('Thiếu thông tin nguồn media.');
  } else {
    if (!VALID_MEDIA_TYPES.has(lesson.media.type)) {
      errors.push('Loại media phải là "youtube" hoặc "audio".');
    }
    if (!String(lesson.media.src || '').trim()) {
      errors.push('Thiếu đường dẫn nguồn phát (media.src).');
    }
  }

  if (!Array.isArray(lesson.sentences) || lesson.sentences.length === 0) {
    errors.push('Bài học phải có ít nhất 1 câu hội thoại.');
  } else {
    lesson.sentences.forEach((s, i) => {
      const label = `Câu ${i + 1}`;
      if (!String(s?.id || '').trim()) errors.push(`${label}: thiếu id.`);
      if (!String(s?.hanzi || '').trim()) errors.push(`${label}: thiếu chữ Hán.`);
      if (!String(s?.pinyin || '').trim()) errors.push(`${label}: thiếu Pinyin.`);
      if (!String(s?.vietnamese || '').trim()) errors.push(`${label}: thiếu nghĩa tiếng Việt.`);

      const start = Number(s?.start_time);
      const end = Number(s?.end_time);
      if (!Number.isFinite(start) || start < 0) errors.push(`${label}: start_time không hợp lệ.`);
      if (!Number.isFinite(end) || end <= start) errors.push(`${label}: end_time phải lớn hơn start_time.`);

      if (Array.isArray(s?.audio_xray)) {
        s.audio_xray.forEach((x, xi) => {
          if (!VALID_PHENOMENA.has(x?.phenomenon)) {
            errors.push(`${label} (X-Ray ${xi + 1}): mã phenomenon không hợp lệ.`);
          }
        });
      }
    });
  }

  return { valid: errors.length === 0, errors };
}
