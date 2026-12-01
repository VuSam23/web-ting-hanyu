-- HanFlow / Tingflow Community Video Library Schema (Supabase / PostgreSQL)
-- Enforces DB-level size & format guards, immutable versioned inserts (no UPDATE),
-- 5-part segment key (video_id, start_sec, end_sec, lang, version),
-- and deterministic cache-first priority ordering.

CREATE TABLE IF NOT EXISTS public.community_videos (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  video_id text NOT NULL,
  start_sec integer NOT NULL DEFAULT 0,
  end_sec integer NOT NULL DEFAULT 0,
  lang text NOT NULL DEFAULT 'zh',
  version integer NOT NULL DEFAULT 1,
  status text NOT NULL DEFAULT 'ai_draft',
  hidden boolean NOT NULL DEFAULT false,
  title text NOT NULL,
  thumbnail_url text NOT NULL DEFAULT '',
  duration_sec numeric NOT NULL DEFAULT 0,
  hsk_level text NOT NULL DEFAULT 'HSK 3',
  category text NOT NULL DEFAULT 'Khác',
  plays_count integer NOT NULL DEFAULT 1,
  cues jsonb NOT NULL DEFAULT '[]'::jsonb,
  tingflow_lesson jsonb,
  created_at bigint NOT NULL DEFAULT (extract(epoch FROM now()) * 1000)::bigint,

  CONSTRAINT chk_video_id_format CHECK (video_id ~ '^[a-zA-Z0-9_-]{11}$'),
  CONSTRAINT chk_segment_range CHECK (start_sec >= 0 AND end_sec >= start_sec),
  CONSTRAINT chk_title_length CHECK (char_length(title) BETWEEN 1 AND 200),
  CONSTRAINT chk_cues_size_limit CHECK (octet_length(cues::text) <= 150000),
  CONSTRAINT chk_version_positive CHECK (version >= 1),
  CONSTRAINT chk_status_valid CHECK (status IN ('reviewed', 'ai_draft')),
  CONSTRAINT chk_duration_non_negative CHECK (duration_sec >= 0),
  CONSTRAINT chk_plays_positive CHECK (plays_count >= 1),
  CONSTRAINT uq_community_videos_vid_seg_lang_ver UNIQUE (video_id, start_sec, end_sec, lang, version)
);

CREATE INDEX IF NOT EXISTS idx_community_videos_cache_lookup
  ON public.community_videos (video_id, start_sec, end_sec, lang, hidden, status, version DESC, created_at DESC);

-- Auto-assign MAX(version) + 1 on INSERT when (video_id, start_sec, end_sec, lang) already exists
-- Prevents 23505 unique-key conflicts when UPDATE is forbidden by RLS.
CREATE OR REPLACE FUNCTION public.assign_next_community_video_version()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
BEGIN
  NEW.lang := COALESCE(NULLIF(btrim(NEW.lang), ''), 'zh');
  NEW.start_sec := GREATEST(0, COALESCE(NEW.start_sec, 0));
  NEW.end_sec := GREATEST(NEW.start_sec, COALESCE(NEW.end_sec, 0));
  PERFORM pg_advisory_xact_lock(
    hashtext(NEW.video_id || ':' || NEW.start_sec::text || ':' || NEW.end_sec::text || ':' || NEW.lang)
  );
  SELECT COALESCE(MAX(cv.version), 0) + 1
    INTO NEW.version
    FROM public.community_videos AS cv
   WHERE cv.video_id = NEW.video_id
     AND cv.start_sec = NEW.start_sec
     AND cv.end_sec = NEW.end_sec
     AND cv.lang = NEW.lang;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_community_videos_next_version ON public.community_videos;
CREATE TRIGGER trg_community_videos_next_version
  BEFORE INSERT ON public.community_videos
  FOR EACH ROW
  EXECUTE FUNCTION public.assign_next_community_video_version();

-- Safe RPC for publishing a new versioned community video segment (returns inserted row)
CREATE OR REPLACE FUNCTION public.publish_community_video(
  p_video_id text,
  p_title text,
  p_cues jsonb,
  p_start_sec integer DEFAULT 0,
  p_end_sec integer DEFAULT 0,
  p_lang text DEFAULT 'zh',
  p_status text DEFAULT 'ai_draft',
  p_thumbnail_url text DEFAULT '',
  p_duration_sec numeric DEFAULT 0,
  p_hsk_level text DEFAULT 'HSK 3',
  p_category text DEFAULT 'Khác',
  p_tingflow_lesson jsonb DEFAULT NULL
)
RETURNS public.community_videos
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
DECLARE
  v_row public.community_videos;
  v_start integer := GREATEST(0, COALESCE(p_start_sec, 0));
  v_dur numeric := GREATEST(0, COALESCE(p_duration_sec, 0));
  v_end integer := GREATEST(v_start, COALESCE(NULLIF(p_end_sec, 0), ROUND(v_dur)::integer));
BEGIN
  INSERT INTO public.community_videos (
    video_id, start_sec, end_sec, lang, status, hidden, title, thumbnail_url,
    duration_sec, hsk_level, category, plays_count, cues, tingflow_lesson
  )
  VALUES (
    p_video_id,
    v_start,
    v_end,
    COALESCE(NULLIF(btrim(p_lang), ''), 'zh'),
    CASE WHEN p_status = 'reviewed' THEN 'reviewed' ELSE 'ai_draft' END,
    false,
    p_title,
    COALESCE(NULLIF(btrim(p_thumbnail_url), ''), 'https://i.ytimg.com/vi/' || p_video_id || '/hqdefault.jpg'),
    v_dur,
    COALESCE(NULLIF(btrim(p_hsk_level), ''), 'HSK 3'),
    COALESCE(NULLIF(btrim(p_category), ''), 'Khác'),
    1,
    p_cues,
    p_tingflow_lesson
  )
  RETURNING * INTO v_row;

  RETURN v_row;
END;
$$;

-- Safe RPC to increment plays_count on the highest-priority visible version without exposing UPDATE to RLS
CREATE OR REPLACE FUNCTION public.increment_community_video_plays(
  p_video_id text,
  p_start_sec integer DEFAULT 0,
  p_end_sec integer DEFAULT 0,
  p_lang text DEFAULT 'zh'
)
RETURNS public.community_videos
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
DECLARE
  v_target_id uuid;
  v_row public.community_videos;
BEGIN
  SELECT cv.id
    INTO v_target_id
    FROM public.community_videos AS cv
   WHERE cv.video_id = p_video_id
     AND cv.start_sec = GREATEST(0, COALESCE(p_start_sec, 0))
     AND (COALESCE(p_end_sec, 0) = 0 OR cv.end_sec = p_end_sec)
     AND cv.lang = COALESCE(NULLIF(btrim(p_lang), ''), 'zh')
     AND cv.hidden = false
   ORDER BY (CASE WHEN cv.status = 'reviewed' THEN 0 ELSE 1 END) ASC,
            cv.version DESC,
            cv.created_at DESC
   LIMIT 1;

  IF v_target_id IS NULL THEN
    RETURN NULL;
  END IF;

  UPDATE public.community_videos
     SET plays_count = plays_count + 1
   WHERE id = v_target_id
  RETURNING * INTO v_row;

  RETURN v_row;
END;
$$;

-- Cache-First view: hidden = false, 'reviewed' before 'ai_draft', highest version first per segment
CREATE OR REPLACE VIEW public.community_videos_cache AS
SELECT DISTINCT ON (video_id, start_sec, end_sec, lang) *
FROM public.community_videos
WHERE hidden = false
ORDER BY video_id, start_sec, end_sec, lang,
         (CASE WHEN status = 'reviewed' THEN 0 ELSE 1 END) ASC,
         version DESC,
         created_at DESC;

-- RLS: allow public SELECT (visible rows) and INSERT (append-only); forbid direct UPDATE/DELETE
ALTER TABLE public.community_videos ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "community_videos_select_visible" ON public.community_videos;
CREATE POLICY "community_videos_select_visible"
  ON public.community_videos
  FOR SELECT
  USING (hidden = false);

DROP POLICY IF EXISTS "community_videos_insert_append_only" ON public.community_videos;
CREATE POLICY "community_videos_insert_append_only"
  ON public.community_videos
  FOR INSERT
  WITH CHECK (
    hidden = false
    AND video_id ~ '^[a-zA-Z0-9_-]{11}$'
    AND start_sec >= 0
    AND end_sec >= start_sec
    AND char_length(title) BETWEEN 1 AND 200
    AND octet_length(cues::text) <= 150000
  );
