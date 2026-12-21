-- 0010_whole_run: the run started by the app's one Run button (decision #82) gets a row of its own in runs, beside the
-- search it holds. What is new for the owner is what was scored since the latest such run began.
ALTER TABLE runs DROP CONSTRAINT runs_kind_check;
ALTER TABLE runs ADD CONSTRAINT runs_kind_check CHECK (kind IN ('crawl', 'scoring', 'backfill', 'whole'));
