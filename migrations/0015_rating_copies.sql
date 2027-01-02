-- 0015_rating_copies: a rating can carry its job with it (decision #94, the score file). A score file saved on one
-- computer and loaded on another brings ratings whose jobs that computer may never have fetched: each such rating
-- keeps the job's key, title, company and stored score features, so the numbers can be learned from it all the same.
-- A rating of a job that is here keeps pointing at it (job_id), as before.
ALTER TABLE ratings ALTER COLUMN job_id DROP NOT NULL;
ALTER TABLE ratings ADD COLUMN job_key text;
ALTER TABLE ratings ADD COLUMN title text;
ALTER TABLE ratings ADD COLUMN company text;
ALTER TABLE ratings ADD COLUMN features jsonb;
ALTER TABLE ratings ADD CONSTRAINT ratings_job CHECK (job_id IS NOT NULL OR (job_key IS NOT NULL AND features IS NOT NULL));
