-- 0012_applications: what happened after the owner applied (decision #85), entered by hand in version 1. Each update is a
-- row, in the order the owner entered it; the application's state is worked out from them by code
-- (hiredra/applications.py), which also keeps jobs.outcome up to date for the learning data (docs/scoring.md §7).
CREATE TABLE application_updates (
    id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id   bigint NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    kind     text NOT NULL CHECK (kind IN ('replied', 'interview', 'passed', 'offer', 'hired',
                                           'rejected', 'no_answer', 'withdrew', 'note')),
    detail   text,                              -- what a round is ("system design, 45 min"), or the note
    on_day   date NOT NULL,                     -- the day it happened, as the owner gives it
    at       timestamptz NOT NULL DEFAULT now() -- when it was entered
);
CREATE INDEX application_updates_job ON application_updates (job_id, id);

-- People the owner added by hand: a recruiter who wrote, the hiring manager.
CREATE TABLE application_contacts (
    id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id   bigint NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    name     text NOT NULL,
    about    text,                              -- "recruiter, wrote on 15 Dec"
    link     text,
    at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX application_contacts_job ON application_contacts (job_id);
