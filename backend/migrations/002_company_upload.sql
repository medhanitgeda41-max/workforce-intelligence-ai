-- Lets the app hold either the built-in demo organisation or one uploaded company.
ALTER TABLE departments ALTER COLUMN weekly_budget DROP NOT NULL;      -- a company may not share budgets
ALTER TABLE demo_state ADD COLUMN mode text NOT NULL DEFAULT 'demo' CHECK (mode IN ('demo','uploaded'));
ALTER TABLE demo_state ADD COLUMN org_name text NOT NULL DEFAULT 'Dubai Operations Group';
ALTER TABLE demo_state ADD COLUMN notes jsonb NOT NULL DEFAULT '[]';
-- Column headings a person corrected by hand, so the same heading is recognised next time.
CREATE TABLE import_aliases (
  kind   text NOT NULL,
  alias  text NOT NULL,
  field  text NOT NULL,
  times  int  NOT NULL DEFAULT 1,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (kind, alias)
);
