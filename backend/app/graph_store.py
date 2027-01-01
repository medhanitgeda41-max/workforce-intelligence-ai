"""Evidence knowledge graph.

PostgreSQL holds an outbox (graph_nodes / graph_edges); Neo4j holds the graph itself.
Writes land in the outbox inside normal transactions, then `sync()` pushes them to
Neo4j with idempotent MERGE. When Neo4j is not configured or is down, reads fall back
to the outbox and every response says so in `backend`.
"""
import logging
import threading

from . import db
from .config import settings

log = logging.getLogger("wfi.graph")

LABELS = {"Employee", "Skill", "Department", "Team", "Shift", "Task", "Project", "WorkloadRecord", "ProductivityRecord",
          "StaffingRequirement", "Forecast", "Risk", "Recommendation", "Approval", "Execution", "Verification",
          "Evidence", "LearningOutcome", "SourceRecord"}
EDGES = {"EMPLOYEE_HAS_SKILL", "EMPLOYEE_BELONGS_TO", "EMPLOYEE_ASSIGNED_TO", "TASK_REQUIRES_SKILL", "SHIFT_REQUIRES_STAFF",
         "EMPLOYEE_WORKED_SHIFT", "TEAM_OWNS_TASK", "TEAM_PART_OF", "TASK_IN_PROJECT", "RECORD_SUPPORTS_FINDING",
         "EVIDENCE_SUPPORTS_RISK", "EVIDENCE_SUPPORTS_FORECAST", "FORECAST_INDICATES_RISK", "RECOMMENDATION_ADDRESSES_RISK",
         "PLAN_REQUIRES_APPROVAL", "APPROVAL_AUTHORISES_EXECUTION", "EXECUTION_PRODUCES_VERIFICATION",
         "VERIFICATION_CONFIRMS_OUTCOME", "OUTCOME_INFORMS_LEARNING"}

# Labels and relationship types cannot be query parameters in Cypher, so they are
# only ever taken from the two whitelists above. Everything else is parameterised.
CY_NODE = "UNWIND $rows AS r MERGE (n:{label} {{project_id: $pid, uid: r.uid}}) SET n += r.props"
CY_EDGE = ("UNWIND $rows AS r MATCH (a:{a} {{project_id: $pid, uid: r.src}}) MATCH (b:{b} {{project_id: $pid, uid: r.dst}}) "
           "MERGE (a)-[:{type}]->(b)")
CY_DELETE = "MATCH (n {project_id: $pid}) WITH n LIMIT 5000 DETACH DELETE n RETURN count(*) AS n"
CY_NEAR_OUT = ("MATCH (a {project_id: $pid})-[r]->(b {project_id: $pid}) WHERE a.uid IN $uids "
               "RETURN a.uid AS src, type(r) AS type, b.uid AS dst LIMIT $lim")
CY_NEAR_IN = ("MATCH (a {project_id: $pid})-[r]->(b {project_id: $pid}) WHERE b.uid IN $uids "
              "RETURN a.uid AS src, type(r) AS type, b.uid AS dst LIMIT $lim")
CY_NODES = "MATCH (n {project_id: $pid}) WHERE n.uid IN $uids RETURN n.uid AS uid, labels(n)[0] AS label, properties(n) AS props"
CY_COUNT = "MATCH (n {project_id: $pid}) RETURN labels(n)[0] AS label, count(*) AS n"


class Neo4jBackend:
    def __init__(self, driver, database):
        self.driver, self.database = driver, database

    def run(self, cypher, **params):
        records, _, _ = self.driver.execute_query(cypher, parameters_=params, database_=self.database)
        return [dict(r) for r in records]

    def prepare(self):
        for label in sorted(LABELS):
            self.run(f"CREATE CONSTRAINT {label.lower()}_uid IF NOT EXISTS FOR (n:{label}) REQUIRE (n.project_id, n.uid) IS UNIQUE")


class GraphStore:
    def __init__(self, backend=None):
        self.pid = settings().graph_project_id
        self.backend = backend
        self.error: str | None = None
        self._lock = threading.RLock()
        self._gate, self._dirty, self._busy, self._wipe = threading.Lock(), False, False, False
        self.background = backend is None         # a live Neo4j is fed by a thread, so no request waits for it
        self._prepared = backend is not None
        if backend is None and settings().neo4j_uri:
            from neo4j import GraphDatabase
            driver = GraphDatabase.driver(settings().neo4j_uri, auth=(settings().neo4j_username, settings().neo4j_password),
                                          connection_timeout=10, max_transaction_retry_time=10)
            self.backend = Neo4jBackend(driver, settings().neo4j_database)

    # ---- writes ----
    def write(self, nodes: list[tuple[str, str, dict]], edges: list[tuple[str, str, str]], conn=None):
        """nodes: (uid, label, props); edges: (src, type, dst). Both ends must already exist."""
        bad = {n[1] for n in nodes} - LABELS | {e[1] for e in edges} - EDGES
        if bad:
            raise ValueError(f"unknown graph label or relationship: {bad}")

        def go(c):
            cur = c.cursor()
            if nodes:
                cur.executemany("INSERT INTO graph_nodes(project_id,uid,label,props) VALUES (%s,%s,%s,%s) ON CONFLICT (project_id,uid) "
                                "DO UPDATE SET props=graph_nodes.props||EXCLUDED.props, synced=false",
                                [(self.pid, u, l, db.J({k: v for k, v in p.items() if v is not None})) for u, l, p in nodes])
            if edges:
                cur.executemany("INSERT INTO graph_edges(project_id,src,type,dst) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                                [(self.pid, s, t, d) for s, t, d in edges])
        if conn is not None:
            go(conn)
        else:
            with db.tx() as c:
                go(c)
            self._push()

    def _push(self):
        """Send new rows to Neo4j, in the background when it is a live server."""
        if not self.backend:
            return
        if not self.background:
            self.sync()
            return
        with self._gate:
            self._dirty = True
            if not self._busy:
                self._busy = True
                threading.Thread(target=self._work, name="neo4j-sync", daemon=True).start()

    def _work(self):
        while True:
            with self._gate:
                if not self._dirty:
                    self._busy = False
                    return
                self._dirty = False
            try:
                self.sync()
            except Exception:
                log.exception("Neo4j sync stopped")

    def sync(self) -> dict:
        """Push unsynced rows to Neo4j. Safe to repeat: every write is a MERGE."""
        if not self.backend:
            return {"synced": False, "reason": "Neo4j is not configured"}
        with self._lock:
            try:
                if self._wipe:
                    self._clear_remote()
                    self._wipe = False
                if not self._prepared:
                    self.backend.prepare()
                    self._prepared = True
                total = 0
                for g in db.q("SELECT label, count(*) n FROM graph_nodes WHERE project_id=%s AND NOT synced GROUP BY 1", (self.pid,)):
                    while rows := db.q("SELECT uid, props FROM graph_nodes WHERE project_id=%s AND label=%s AND NOT synced ORDER BY uid LIMIT 500",
                                       (self.pid, g["label"])):
                        self.backend.run(CY_NODE.format(label=g["label"]), pid=self.pid, rows=[
                            {"uid": r["uid"], "props": {k: v for k, v in r["props"].items() if isinstance(v, (str, int, float, bool))}} for r in rows])
                        db.q("UPDATE graph_nodes SET synced=true WHERE project_id=%s AND uid=ANY(%s)", (self.pid, [r["uid"] for r in rows]))
                        total += len(rows)
                kinds = db.q("SELECT DISTINCT e.type, a.label a, b.label b FROM graph_edges e JOIN graph_nodes a ON (a.project_id,a.uid)=(e.project_id,e.src) "
                             "JOIN graph_nodes b ON (b.project_id,b.uid)=(e.project_id,e.dst) WHERE e.project_id=%s AND NOT e.synced", (self.pid,))
                for k in kinds:
                    while rows := db.q("SELECT e.src, e.dst FROM graph_edges e JOIN graph_nodes a ON (a.project_id,a.uid)=(e.project_id,e.src) "
                                       "JOIN graph_nodes b ON (b.project_id,b.uid)=(e.project_id,e.dst) WHERE e.project_id=%s AND e.type=%s "
                                       "AND a.label=%s AND b.label=%s AND NOT e.synced LIMIT 500", (self.pid, k["type"], k["a"], k["b"])):
                        self.backend.run(CY_EDGE.format(**k), pid=self.pid, rows=rows)
                        with db.tx() as c:
                            c.cursor().executemany("UPDATE graph_edges SET synced=true WHERE project_id=%s AND src=%s AND type=%s AND dst=%s",
                                                   [(self.pid, r["src"], k["type"], r["dst"]) for r in rows])
                        total += len(rows)
                self.error = None
                return {"synced": True, "rows": total}
            except Exception as e:                      # Neo4j outage must not stop the workflow
                self.error = type(e).__name__
                log.warning("Neo4j sync postponed: %s", self.error)
                return {"synced": False, "reason": self.error}

    def rebuild_base(self):
        """Mirror the operational records that evidence can point to."""
        p = self.pid
        with db.tx() as c:
            nodes = lambda label, sql: c.execute(
                f"INSERT INTO graph_nodes(project_id,uid,label,props) SELECT %s, uid, '{label}', props FROM ({sql}) x "
                "ON CONFLICT (project_id,uid) DO UPDATE SET props=EXCLUDED.props, synced=false", (p,))
            edges = lambda typ, sql: c.execute(
                f"INSERT INTO graph_edges(project_id,src,type,dst) SELECT %s, src, '{typ}', dst FROM ({sql}) x ON CONFLICT DO NOTHING", (p,))
            nodes("Department", "SELECT 'department:'||id uid, jsonb_build_object('name',name) props FROM departments")
            nodes("Team", "SELECT 'team:'||id uid, jsonb_build_object('name',name) props FROM teams")
            nodes("Skill", "SELECT 'skill:'||id uid, jsonb_build_object('name',name,'specialist',specialist) props FROM skills")
            nodes("Project", "SELECT 'project:'||id uid, jsonb_build_object('name',name) props FROM projects")
            # Privacy: the graph stores anonymous employee codes only, never names or pay.
            nodes("Employee", "SELECT 'employee:'||id uid, jsonb_build_object('name',code,'role',job_role) props FROM employees")
            nodes("Task", "SELECT 'task:'||id uid, jsonb_build_object('name',code,'priority',priority,'status',status) props FROM tasks WHERE status<>'done'")
            nodes("Shift", "SELECT 'shift:'||s.id uid, jsonb_build_object('name',t.code||' '||s.work_date||' '||shift_type) props FROM shifts s "
                           "JOIN teams t ON t.id=s.team_id WHERE work_date>=(SELECT anchor_date FROM demo_state)")
            nodes("StaffingRequirement", "SELECT 'requirement:'||r.id uid, jsonb_build_object('name',required_staff||' staff needed','required',required_staff) props "
                                         "FROM staffing_requirements r WHERE run_id=''")
            nodes("WorkloadRecord", "SELECT 'workload_records:'||w.id uid, jsonb_build_object('name',t.code||' '||work_date,'demand_hours',demand_hours,"
                                    "'backlog_hours',backlog_hours,'source',source) props FROM workload_records w JOIN teams t ON t.id=w.team_id "
                                    "WHERE work_date>=(SELECT anchor_date-14 FROM demo_state)")
            nodes("ProductivityRecord", "SELECT 'productivity_records:'||r.id uid, jsonb_build_object('name',t.code||' week of '||week_start,'on_time_pct',on_time_pct) props "
                                        "FROM productivity_records r JOIN teams t ON t.id=r.team_id WHERE week_start>=(SELECT anchor_date-28 FROM demo_state)")
            edges("TEAM_PART_OF", "SELECT 'team:'||id src,'department:'||department_id dst FROM teams")
            edges("EMPLOYEE_BELONGS_TO", "SELECT 'employee:'||id src,'team:'||team_id dst FROM employees")
            edges("EMPLOYEE_HAS_SKILL", "SELECT 'employee:'||employee_id src,'skill:'||skill_id dst FROM employee_skills")
            edges("TEAM_OWNS_TASK", "SELECT 'team:'||team_id src,'task:'||id dst FROM tasks WHERE status<>'done'")
            edges("TASK_IN_PROJECT", "SELECT 'task:'||id src,'project:'||project_id dst FROM tasks WHERE status<>'done' AND project_id IS NOT NULL")
            edges("TASK_REQUIRES_SKILL", "SELECT 'task:'||task_id src,'skill:'||skill_id dst FROM task_requirements r JOIN tasks t ON t.id=r.task_id WHERE t.status<>'done'")
            edges("SHIFT_REQUIRES_STAFF", "SELECT 'shift:'||shift_id src,'requirement:'||id dst FROM staffing_requirements WHERE run_id=''")
            c.execute("DELETE FROM graph_edges WHERE project_id=%s AND type='EMPLOYEE_ASSIGNED_TO'", (p,))
            edges("EMPLOYEE_ASSIGNED_TO", "SELECT 'employee:'||employee_id src,'shift:'||shift_id dst FROM shift_assignments "
                                          "WHERE work_date>=(SELECT anchor_date FROM demo_state)")
        self._wipe = True
        self._push()

    def _clear_remote(self):
        """Remove only this demo project's nodes from Neo4j, then mark the outbox for a full resend."""
        if not self.backend:
            return
        try:
            while (r := self.backend.run(CY_DELETE, pid=self.pid)) and r[0]["n"]:
                pass
        except Exception as e:
            self.error = type(e).__name__
        db.q("UPDATE graph_nodes SET synced=false WHERE project_id=%s", (self.pid,))
        db.q("UPDATE graph_edges SET synced=false WHERE project_id=%s", (self.pid,))

    # ---- reads ----
    def neighbourhood(self, uids: list[str], depth: int = 1, limit: int = 160) -> dict:
        """Nodes and edges within `depth` steps, always restricted to this project."""
        if self.background:
            self.sync()                                     # show what was just written
        use_neo = bool(self.backend) and not self.error
        try:
            return self._walk(uids, depth, limit, use_neo)
        except Exception as e:
            if not use_neo:
                raise
            self.error = type(e).__name__
            return self._walk(uids, depth, limit, False)

    def _walk(self, uids, depth, limit, neo):
        seen, frontier, edges = set(uids), list(uids), {}
        for _ in range(max(1, min(depth, 6))):
            if not frontier or len(edges) >= limit:
                break
            if neo:
                rows = (self.backend.run(CY_NEAR_OUT, pid=self.pid, uids=frontier, lim=limit)
                        + self.backend.run(CY_NEAR_IN, pid=self.pid, uids=frontier, lim=limit))
            else:
                rows = db.q("SELECT src,type,dst FROM graph_edges WHERE project_id=%s AND (src=ANY(%s) OR dst=ANY(%s)) ORDER BY type,src,dst LIMIT %s",
                            (self.pid, frontier, frontier, limit))
            nxt = set()
            for r in rows:
                if len(edges) >= limit:
                    break
                edges[r["src"], r["type"], r["dst"]] = 1
                nxt |= {r["src"], r["dst"]} - seen
            seen |= nxt
            frontier = list(nxt)
        ids = list(seen)
        if neo:
            nodes = self.backend.run(CY_NODES, pid=self.pid, uids=ids)
        else:
            nodes = db.q("SELECT uid,label,props FROM graph_nodes WHERE project_id=%s AND uid=ANY(%s)", (self.pid, ids))
        return {"backend": self.name(neo), "nodes": [{"uid": n["uid"], "label": n["label"], "props": {
                    k: v for k, v in n["props"].items() if k not in ("uid", "project_id")}} for n in nodes],
                "edges": [{"src": s, "type": t, "dst": d} for s, t, d in edges]}

    @staticmethod
    def name(neo: bool) -> str:
        return "Neo4j" if neo else "PostgreSQL copy (Neo4j not connected)"

    def status(self) -> dict:
        s = {"configured": bool(self.backend), "connected": False, "error": self.error,
             "pending_sync": db.one("SELECT (SELECT count(*) FROM graph_nodes WHERE NOT synced)+(SELECT count(*) FROM graph_edges WHERE NOT synced) n")["n"],
             "outbox_nodes": db.one("SELECT count(*) n FROM graph_nodes")["n"], "outbox_edges": db.one("SELECT count(*) n FROM graph_edges")["n"]}
        if self.backend:
            try:
                s["neo4j_nodes"] = sum(r["n"] for r in self.backend.run(CY_COUNT, pid=self.pid))
                s["connected"], self.error, s["error"] = True, None, None
            except Exception as e:
                s["error"] = self.error = type(e).__name__
        s["backend"] = self.name(s["connected"])
        return s


_store: GraphStore | None = None


def graph() -> GraphStore:
    global _store
    if _store is None:
        _store = GraphStore()
    return _store


def use(store: GraphStore | None):
    global _store
    _store = store
