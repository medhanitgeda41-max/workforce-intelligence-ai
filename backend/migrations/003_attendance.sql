-- Attendance sheets read from a photo. The photo itself is never stored.
CREATE TABLE attendance_sheets (
  id                 bigserial PRIMARY KEY,
  team_id            int NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  work_date          date NOT NULL,
  calendar_date      date NOT NULL,                 -- the date the person chose on the calendar
  date_check         text NOT NULL CHECK (date_check IN ('match','different','missing')),
  department_check   text NOT NULL CHECK (department_check IN ('match','different','missing')),
  created_by         text NOT NULL,
  created_at         timestamptz NOT NULL DEFAULT now(),
  UNIQUE (team_id, work_date)
);
CREATE TABLE attendance_records (
  id          bigserial PRIMARY KEY,
  sheet_id    bigint NOT NULL REFERENCES attendance_sheets(id) ON DELETE CASCADE,
  employee_id int NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
  status      text NOT NULL CHECK (status IN ('present','late','absent','leave')),
  time_in     text,
  time_out    text,
  UNIQUE (sheet_id, employee_id)
);
CREATE INDEX ON attendance_records(employee_id);
ALTER TABLE attendance_sheets ENABLE ROW LEVEL SECURITY;
ALTER TABLE attendance_records ENABLE ROW LEVEL SECURITY;
