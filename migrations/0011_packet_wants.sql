-- 0011_packet_wants: the jobs waiting for a résumé and letter because the owner opened them, or because they are next
-- after the one opened (decision #84). Whichever packet process runs takes these first; a job leaves the list when a
-- process takes it.
CREATE TABLE packet_wants (
    job_id    bigint PRIMARY KEY REFERENCES jobs (id) ON DELETE CASCADE,
    ahead     boolean NOT NULL DEFAULT false,  -- true: made ahead of the owner, not opened
    asked_at  timestamptz NOT NULL DEFAULT now()
);
