-- 0014_score_lines: the star lines a user moves by hand (decision #94, Manual on the Score numbers page). Ratings and
-- learned numbers belong to the Main fields (#95, "agent_llm"; two Main fields are joined, "agent_llm+backend"), so a
-- change of the Main fields is the switch of field. The latest row for the current field_key is in effect: manual
-- false is Auto (the learned lines); manual true uses this row's lines, and learning goes on beside them.
CREATE TABLE score_lines (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    field_key  text NOT NULL,
    manual     boolean NOT NULL,
    line_1_2   double precision,
    line_2_3   double precision,
    line_3_4   double precision,
    line_4_5   double precision,
    saved_at   timestamptz NOT NULL DEFAULT now(),
    CHECK (NOT manual OR (line_1_2 IS NOT NULL AND line_2_3 IS NOT NULL AND line_3_4 IS NOT NULL AND line_4_5 IS NOT NULL)),
    CHECK (line_1_2 <= line_2_3 AND line_2_3 <= line_3_4 AND line_3_4 <= line_4_5)
);
CREATE INDEX score_lines_field ON score_lines (field_key, id);
