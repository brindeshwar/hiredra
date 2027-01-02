-- 0013_ratings: the user's star ratings, and the score numbers learned from them (decision #94). Only ratings teach
-- the numbers; applying or passing a job does not. Each rating is a row, and a job rated again keeps its latest. A rating
-- belongs to the fields of the roles picked when it was given (``field_key``): after a switch of field the old ones
-- stay here, unused.
CREATE TABLE ratings (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id     bigint NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    stars      smallint NOT NULL CHECK (stars BETWEEN 1 AND 5),
    source     text NOT NULL CHECK (source IN ('imported', 'first_form', 'form')),  -- imported: Apply 5, Maybe 3, Pass 1
    field_key  text NOT NULL,                  -- "agent_llm+backend"; "start" with no role picked
    rated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ratings_field_job ON ratings (field_key, job_id, id);

-- Each time the numbers are learned (every 10 new ratings): the four numbers the learning may move, and the four star
-- lines (1|2, 2|3, 3|4, 4|5; -Infinity or Infinity where a level has no ratings yet at the ends). The latest row for
-- the current field_key is the one in use; with none, the numbers in config/weights.yml are.
CREATE TABLE score_learning (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    field_key     text NOT NULL,
    ratings       integer NOT NULL,            -- rating rows for field_key when learned: the next learning is 10 later
    w_domain      double precision NOT NULL,
    w_gap         double precision NOT NULL,
    cover_bar     double precision NOT NULL,
    nice_to_have  double precision NOT NULL,   -- good_to_have_factor
    line_1_2      double precision NOT NULL,
    line_2_3      double precision NOT NULL,
    line_3_4      double precision NOT NULL,
    line_4_5      double precision NOT NULL,
    agreement     double precision,            -- share of rated pairs the numbers put in the right order
    learned_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX score_learning_field ON score_learning (field_key, id);
