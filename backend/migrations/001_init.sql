-- Workforce Intelligence AI: operational schema.
-- Everything lives in the private schema "wfi", which Supabase does not expose
-- through its public REST API by default. All rows are SYNTHETIC demo data.

-- ---------- Organisation ----------
CREATE TABLE departments (
  id            int PRIMARY KEY,
  code          text NOT NULL UNIQUE,
  name          text NOT NULL,
  weekly_budget numeric(12,2) NOT NULL CHECK (weekly_budget > 0)
);
CREATE TABLE teams (
  id            int PRIMARY KEY,
  code          text NOT NULL UNIQUE,
  name          text NOT NULL,
  department_id int NOT NULL REFERENCES departments(id)
);
CREATE TABLE projects (
  id            int PRIMARY KEY,
  code          text NOT NULL UNIQUE,
  name          text NOT NULL,
  department_id int NOT NULL REFERENCES departments(id)
);
CREATE TABLE skills (
  id       int PRIMARY KEY,
  code     text NOT NULL UNIQUE,
  name     text NOT NULL,
  specialist boolean NOT NULL DEFAULT false
);
CREATE TABLE employees (
  id             int PRIMARY KEY,
  code           text NOT NULL UNIQUE,
  display_name   text NOT NULL,
  team_id        int NOT NULL REFERENCES teams(id),
  job_role       text NOT NULL,
  hourly_rate    numeric(8,2) NOT NULL CHECK (hourly_rate > 0),
  contract_hours int NOT NULL DEFAULT 40,
  experience_years int NOT NULL DEFAULT 1,
  open_to_extra  boolean NOT NULL DEFAULT false,
  active         boolean NOT NULL DEFAULT true
);
CREATE INDEX ON employees(team_id);
CREATE TABLE employee_skills (
  employee_id int NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
  skill_id    int NOT NULL REFERENCES skills(id),
  level       int NOT NULL CHECK (level BETWEEN 1 AND 5),
  certified   boolean NOT NULL DEFAULT false,
  PRIMARY KEY (employee_id, skill_id)
);
CREATE INDEX ON employee_skills(skill_id);
-- What someone needs before they may cover a shift for a team that is not theirs.
CREATE TABLE team_requirements (
  team_id   int NOT NULL REFERENCES teams(id),
  skill_id  int NOT NULL REFERENCES skills(id),
  min_level int NOT NULL DEFAULT 2,
  PRIMARY KEY (team_id, skill_id)
);

-- ---------- Scheduling ----------
CREATE TABLE shifts (
  id         int PRIMARY KEY,
  team_id    int NOT NULL REFERENCES teams(id),
  work_date  date NOT NULL,
  shift_type text NOT NULL CHECK (shift_type IN ('Morning','Afternoon','Night')),
  start_hour int NOT NULL,
  hours      int NOT NULL DEFAULT 8,
  demand_share numeric(4,3) NOT NULL,
  UNIQUE (team_id, work_date, shift_type)
);
CREATE INDEX ON shifts(work_date);
CREATE TABLE availability (
  employee_id int NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
  weekday     int NOT NULL CHECK (weekday BETWEEN 0 AND 6),
  available   boolean NOT NULL,
  PRIMARY KEY (employee_id, weekday)
);
CREATE TABLE shift_assignments (
  id          bigserial PRIMARY KEY,
  employee_id int NOT NULL REFERENCES employees(id),
  work_date   date NOT NULL,
  shift_id    int NOT NULL REFERENCES shifts(id),
  source      text NOT NULL DEFAULT 'roster' CHECK (source IN ('roster','plan')),
  is_extra    boolean NOT NULL DEFAULT false,
  plan_id     text,
  updated_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (employee_id, work_date)              -- the database itself forbids double booking
);
CREATE INDEX ON shift_assignments(shift_id);
CREATE INDEX ON shift_assignments(work_date);
CREATE TABLE staffing_requirements (
  id             bigserial PRIMARY KEY,
  shift_id       int NOT NULL REFERENCES shifts(id),
  required_staff numeric(6,2) NOT NULL CHECK (required_staff >= 0),
  basis          text NOT NULL,
  run_id         text NOT NULL DEFAULT '',
  UNIQUE (shift_id, run_id)
);

-- ---------- Work ----------
CREATE TABLE tasks (
  id           int PRIMARY KEY,
  code         text NOT NULL UNIQUE,
  title        text NOT NULL,
  team_id      int NOT NULL REFERENCES teams(id),
  project_id   int REFERENCES projects(id),
  priority     text NOT NULL CHECK (priority IN ('Low','Medium','High','Urgent')),
  difficulty   int NOT NULL CHECK (difficulty BETWEEN 1 AND 5),
  est_hours    numeric(6,2) NOT NULL CHECK (est_hours > 0),
  status       text NOT NULL CHECK (status IN ('open','in_progress','done')),
  assignee_id  int REFERENCES employees(id),
  created_on   date NOT NULL,
  due_on       date NOT NULL,
  completed_on date,
  source       text NOT NULL DEFAULT 'history',
  plan_id      text
);
CREATE INDEX ON tasks(team_id, status);
CREATE INDEX ON tasks(assignee_id);
CREATE TABLE task_requirements (
  task_id   int NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  skill_id  int NOT NULL REFERENCES skills(id),
  min_level int NOT NULL,
  certification_required boolean NOT NULL DEFAULT false,
  PRIMARY KEY (task_id, skill_id)
);
CREATE TABLE workload_records (
  id              bigserial PRIMARY KEY,
  team_id         int NOT NULL REFERENCES teams(id),
  work_date       date NOT NULL,
  demand_hours    numeric(8,2) NOT NULL,
  capacity_hours  numeric(8,2) NOT NULL,
  completed_hours numeric(8,2) NOT NULL,
  backlog_hours   numeric(8,2) NOT NULL,
  overtime_hours  numeric(8,2) NOT NULL DEFAULT 0,
  source          text NOT NULL CHECK (source IN ('history','crisis_simulation','simulated_outcome')),
  run_id          text NOT NULL DEFAULT '',
  UNIQUE (team_id, work_date, run_id)
);
CREATE INDEX ON workload_records(work_date);
CREATE TABLE productivity_records (
  id              bigserial PRIMARY KEY,
  team_id         int NOT NULL REFERENCES teams(id),
  week_start      date NOT NULL,
  tasks_done      int NOT NULL,
  hours_worked    numeric(10,2) NOT NULL,
  avg_difficulty  numeric(4,2) NOT NULL,
  on_time_pct     numeric(5,2) NOT NULL,
  rework_pct      numeric(5,2) NOT NULL,
  UNIQUE (team_id, week_start)
);
CREATE TABLE overtime_records (
  id          bigserial PRIMARY KEY,
  employee_id int NOT NULL REFERENCES employees(id),
  work_date   date NOT NULL,
  hours       numeric(4,2) NOT NULL CHECK (hours > 0),
  source      text NOT NULL DEFAULT 'history'
);
CREATE INDEX ON overtime_records(work_date);
CREATE INDEX ON overtime_records(employee_id);
CREATE TABLE absence_records (
  id          bigserial PRIMARY KEY,
  employee_id int NOT NULL REFERENCES employees(id),
  start_date  date NOT NULL,
  end_date    date NOT NULL,
  kind        text NOT NULL CHECK (kind IN ('Planned leave','Unplanned absence')),
  source      text NOT NULL DEFAULT 'history',
  CHECK (end_date >= start_date)
);

-- ---------- Workflow ----------
CREATE TABLE workflow_runs (
  id            text PRIMARY KEY,
  status        text NOT NULL,
  trigger       text NOT NULL,
  created_by    text NOT NULL,
  fault_drill   boolean NOT NULL DEFAULT false,
  reasoning_mode text NOT NULL,
  headline      text,
  error         text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE run_transitions (
  id      bigserial PRIMARY KEY,
  run_id  text NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
  status  text NOT NULL,
  note    text,
  at      timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ON run_transitions(run_id);
CREATE TABLE agent_runs (
  id          bigserial PRIMARY KEY,
  run_id      text NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
  agent       text NOT NULL,
  attempt     int NOT NULL DEFAULT 1,
  status      text NOT NULL CHECK (status IN ('running','waiting','completed','failed','interrupted')),
  input       jsonb NOT NULL DEFAULT '{}',
  output      jsonb,
  confidence  numeric(4,3),
  uncertainty text,
  next_step   text,
  error       text,
  started_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
  finished_at timestamptz,
  duration_ms int
);
CREATE INDEX ON agent_runs(run_id);
CREATE TABLE tool_calls (
  id           bigserial PRIMARY KEY,
  run_id       text REFERENCES workflow_runs(id) ON DELETE CASCADE,
  agent_run_id bigint REFERENCES agent_runs(id) ON DELETE CASCADE,
  agent        text NOT NULL,
  tool         text NOT NULL,
  input        jsonb NOT NULL,
  ok           boolean NOT NULL,
  rows_read    int NOT NULL DEFAULT 0,
  summary      text,
  error        text,
  duration_ms  int NOT NULL,
  at           timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ON tool_calls(run_id);
CREATE TABLE evidence_records (
  id                text PRIMARY KEY,
  run_id            text NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
  agent             text NOT NULL,
  data_type         text NOT NULL,
  source_table      text NOT NULL,
  source_record_ids jsonb NOT NULL,
  source_description text NOT NULL,
  entities          jsonb NOT NULL DEFAULT '{}',
  observation       text NOT NULL,
  calculation       text NOT NULL,
  value             jsonb NOT NULL,
  reliability       text NOT NULL CHECK (reliability IN ('high','medium','low')),
  created_at        timestamptz NOT NULL DEFAULT clock_timestamp(),
  CHECK (jsonb_array_length(source_record_ids) > 0)   -- no evidence without a source record
);
CREATE INDEX ON evidence_records(run_id);
CREATE TABLE workforce_alerts (
  id          bigserial PRIMARY KEY,
  run_id      text REFERENCES workflow_runs(id) ON DELETE CASCADE,
  team_id     int REFERENCES teams(id),
  kind        text NOT NULL,
  severity    text NOT NULL CHECK (severity IN ('low','medium','high','critical')),
  message     text NOT NULL,
  evidence_ids jsonb NOT NULL DEFAULT '[]',
  status      text NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved')),
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE demand_forecasts (
  id          bigserial PRIMARY KEY,
  run_id      text NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
  team_id     int NOT NULL REFERENCES teams(id),
  work_date   date NOT NULL,
  demand      numeric(8,2) NOT NULL,
  low         numeric(8,2) NOT NULL,
  high        numeric(8,2) NOT NULL,
  method      text NOT NULL,
  wape        numeric(6,4) NOT NULL,
  UNIQUE (run_id, team_id, work_date)
);
CREATE TABLE workforce_plans (
  id           text PRIMARY KEY,
  run_id       text NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
  kind         text NOT NULL CHECK (kind IN ('minimal_change','cost_optimised','balanced')),
  name         text NOT NULL,
  version      int NOT NULL,
  status       text NOT NULL CHECK (status IN
               ('proposed','valid','rejected_by_risk','superseded','approved','declined','executed')),
  metrics      jsonb NOT NULL,
  assumptions  jsonb NOT NULL DEFAULT '[]',
  score        numeric(6,2),
  recommended  boolean NOT NULL DEFAULT false,
  content_hash text NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
  UNIQUE (run_id, kind, version)
);
CREATE TABLE plan_assignments (
  id            bigserial PRIMARY KEY,
  plan_id       text NOT NULL REFERENCES workforce_plans(id) ON DELETE CASCADE,
  seq           int NOT NULL,
  action        text NOT NULL CHECK (action IN ('reassign_shift','change_shift','extra_shift','assign_task')),
  employee_id   int NOT NULL REFERENCES employees(id),
  work_date     date,
  from_shift_id int REFERENCES shifts(id),
  to_shift_id   int REFERENCES shifts(id),
  task_id       int REFERENCES tasks(id),
  reason        text NOT NULL,
  UNIQUE (plan_id, seq)
);
CREATE TABLE risk_assessments (
  id               bigserial PRIMARY KEY,
  plan_id          text NOT NULL UNIQUE REFERENCES workforce_plans(id) ON DELETE CASCADE,
  run_id           text NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
  passed           boolean NOT NULL,
  checks           jsonb NOT NULL,
  required_changes jsonb NOT NULL DEFAULT '[]',
  created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE approval_requests (
  id          text PRIMARY KEY,
  run_id      text NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
  round       int NOT NULL,
  status      text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','modification_requested','cancelled')),
  recommended_plan_id text NOT NULL REFERENCES workforce_plans(id) ON DELETE CASCADE,
  brief       jsonb NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (run_id, round)
);
CREATE TABLE approval_decisions (
  id          text PRIMARY KEY,
  request_id  text NOT NULL UNIQUE REFERENCES approval_requests(id) ON DELETE CASCADE, -- one decision per request
  plan_id     text REFERENCES workforce_plans(id) ON DELETE CASCADE,
  decision    text NOT NULL CHECK (decision IN ('approve','reject','modify')),
  decided_by  text NOT NULL,
  decided_role text NOT NULL CHECK (decided_role IN ('manager','admin')),
  note        text,
  constraints jsonb NOT NULL DEFAULT '{}',
  plan_hash   text,
  created_at  timestamptz NOT NULL DEFAULT now(),
  CHECK (decision <> 'approve' OR (plan_id IS NOT NULL AND plan_hash IS NOT NULL))
);
CREATE TABLE execution_records (
  id                 bigserial PRIMARY KEY,
  run_id             text NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
  plan_id            text NOT NULL REFERENCES workforce_plans(id) ON DELETE CASCADE,
  plan_assignment_id bigint NOT NULL UNIQUE REFERENCES plan_assignments(id) ON DELETE CASCADE, -- idempotency
  decision_id        text NOT NULL REFERENCES approval_decisions(id),
  attempt            int NOT NULL,
  status             text NOT NULL CHECK (status IN ('applied','failed')),
  before_state       jsonb NOT NULL,
  after_state        jsonb NOT NULL,
  message            text NOT NULL,
  executed_at        timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE verification_records (
  id          bigserial PRIMARY KEY,
  run_id      text NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
  plan_id     text NOT NULL REFERENCES workforce_plans(id) ON DELETE CASCADE,
  attempt     int NOT NULL,
  passed      boolean NOT NULL,
  checked     int NOT NULL,
  mismatches  jsonb NOT NULL,
  recalculated jsonb NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (run_id, plan_id, attempt)
);
CREATE TABLE learning_outcomes (
  id          bigserial PRIMARY KEY,
  run_id      text NOT NULL UNIQUE REFERENCES workflow_runs(id) ON DELETE CASCADE,
  plan_id     text NOT NULL REFERENCES workforce_plans(id) ON DELETE CASCADE,
  predicted   jsonb NOT NULL,
  measured    jsonb NOT NULL,
  no_change   jsonb NOT NULL,
  errors      jsonb NOT NULL,
  success     boolean NOT NULL,
  material_difference boolean NOT NULL,
  lessons     jsonb NOT NULL,
  assumption_changes jsonb NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);

-- ---------- Configuration and governance ----------
CREATE TABLE operating_rules (
  key   text PRIMARY KEY,
  label text NOT NULL,
  value numeric NOT NULL,
  unit  text NOT NULL,
  min_value numeric NOT NULL,
  max_value numeric NOT NULL,
  CHECK (value BETWEEN min_value AND max_value)
);
CREATE TABLE planning_assumptions (
  key        text PRIMARY KEY,
  label      text NOT NULL,
  value      numeric NOT NULL,
  version    int NOT NULL DEFAULT 1,
  updated_by text NOT NULL DEFAULT 'seed',
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE audit_logs (
  id     bigserial PRIMARY KEY,
  at     timestamptz NOT NULL DEFAULT clock_timestamp(),
  actor  text NOT NULL,
  action text NOT NULL,
  target text,
  detail jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX ON audit_logs(at DESC);
CREATE TABLE demo_state (
  id              int PRIMARY KEY CHECK (id = 1),
  anchor_date     date NOT NULL,            -- first day of the simulated planning week
  crisis_injected boolean NOT NULL DEFAULT false,
  seeded_at       timestamptz NOT NULL DEFAULT now()
);

-- ---------- Evidence graph outbox ----------
-- Every graph write lands here first, then is pushed to Neo4j. If Neo4j is
-- unreachable nothing is lost: rows stay unsynced and are retried.
CREATE TABLE graph_nodes (
  project_id text NOT NULL,
  uid        text NOT NULL,
  label      text NOT NULL,
  props      jsonb NOT NULL DEFAULT '{}',
  synced     boolean NOT NULL DEFAULT false,
  PRIMARY KEY (project_id, uid)
);
CREATE TABLE graph_edges (
  project_id text NOT NULL,
  src        text NOT NULL,
  type       text NOT NULL,
  dst        text NOT NULL,
  synced     boolean NOT NULL DEFAULT false,
  PRIMARY KEY (project_id, src, type, dst),
  FOREIGN KEY (project_id, src) REFERENCES graph_nodes(project_id, uid) ON DELETE CASCADE,
  FOREIGN KEY (project_id, dst) REFERENCES graph_nodes(project_id, uid) ON DELETE CASCADE
);
CREATE INDEX ON graph_edges(project_id, dst);
CREATE INDEX ON graph_nodes(synced) WHERE NOT synced;
CREATE INDEX ON graph_edges(synced) WHERE NOT synced;
