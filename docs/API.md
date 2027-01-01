# API

Interactive documentation is at `/docs` on the backend. Send `Authorization: Bearer <token>` on everything except health and sign-in.

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | `/health` | none | The process is up |
| GET | `/health/ready` | none | PostgreSQL, evidence graph and language model status |
| GET | `/auth/options` | none | Which sign-in options are on |
| POST | `/auth/sign-in` | none | `{"role": "manager", "code": ""}` returns a token valid for 8 hours |
| GET | `/overview` `/workforce` `/shifts` `/departments` `/skills` `/workload` `/forecast` | viewer | Dashboard data |
| GET | `/runs`, `/runs/{id}` | viewer | Runs with transitions, agents, tool calls, plans, verification, learning |
| POST | `/runs` | manager | `{"fault_drill": false}` starts the agents; 409 if a run is active |
| POST | `/runs/{id}/resume` | manager | Continue a stopped run from its checkpoint |
| GET | `/plans/{id}` | viewer | A plan with every change |
| GET | `/approvals` | viewer | Approval requests and decisions |
| POST | `/approvals/{id}/decision` | manager | `approve` (with `plan_id`), `reject`, or `modify` (with `limits`) |
| GET | `/evidence`, `/evidence/{id}` | viewer | Evidence and the records behind it |
| GET | `/graph?run_id=` or `?uid=` | viewer | Reasoning chain, or one node's neighbours |
| GET | `/executions` | viewer | Applied changes |
| GET | `/audit` | manager | Last 100 audit entries |
| GET | `/settings` | viewer | Rules, assumptions, agents and connections |
| PUT | `/settings/rules/{key}` | admin | `{"value": 48}` within the allowed range |
| GET | `/demo` | viewer | Demo state |
| POST | `/demo/crisis`, `/demo/reset` | manager | Create the crisis, or return to the calm week |

`limits` accepts `max_changes`, `max_extra_cost`, `allow_extra_shifts` and `exclude_employees`.

Errors are `{"detail": "..."}`: 401 not signed in, 403 role too low, 409 conflicts with the current state, 422 invalid input, 429 too many requests.

## Upload a company

| Method and path | Role | Purpose |
|---|---|---|
| `GET /company/template.xlsx`, `GET /company/sample.xlsx` | any | Blank template, or a fictional hotel with messy headings |
| `POST /company/preview` | manager | Recognise sheets, columns and names in a base64 .xlsx. Stores nothing |
| `POST /company/load` | manager | Replace the loaded organisation, with the person's corrections in `choices` |

`POST /demo/reset` brings back the built-in Dubai Operations Group.

Uploads accept one file (`file`) or up to ten Excel and CSV files (`files: [{name, file}]`), each base64.

## Attendance photo

| Method and path | Role | Purpose |
|---|---|---|
| `GET /attendance` | any | Teams and saved sheets. Viewers never see names |
| `POST /attendance/read` | manager | Read a JPG, PNG or WebP photo, compare its date and department. Stores nothing |
| `POST /attendance/save` | manager | After a person has checked it: store the attendance and register new people |
