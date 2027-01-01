-- The app no longer has a built-in company: it starts empty and works on uploaded data only.
ALTER TABLE demo_state DROP CONSTRAINT IF EXISTS demo_state_mode_check;
ALTER TABLE demo_state ADD CONSTRAINT demo_state_mode_check CHECK (mode IN ('demo','setup','uploaded'));   -- setup: people are known, shifts or daily work are not
ALTER TABLE learning_outcomes ALTER COLUMN measured DROP NOT NULL, ALTER COLUMN errors DROP NOT NULL, ALTER COLUMN success DROP NOT NULL, ALTER COLUMN material_difference DROP NOT NULL;
-- What was uploaded so far, as clean rows, so a company can add its files one at a time.
CREATE TABLE company_parts (
  kind       text PRIMARY KEY,
  fields     jsonb NOT NULL,
  rows       jsonb NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);
-- Each forecast is compared with the real week once a later upload contains it.
CREATE TABLE forecast_checks (
  id             bigserial PRIMARY KEY,
  week_start     date NOT NULL,
  team           text NOT NULL,
  forecast_hours numeric NOT NULL,
  actual_hours   numeric NOT NULL,
  error_pct      numeric NOT NULL,                              -- sum of daily misses / real work
  created_at     timestamptz NOT NULL DEFAULT now(),
  UNIQUE (week_start, team)
);
ALTER TABLE company_parts ENABLE ROW LEVEL SECURITY;
ALTER TABLE forecast_checks ENABLE ROW LEVEL SECURITY;
