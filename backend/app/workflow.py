"""The LangGraph StateGraph and the service that runs, pauses, resumes and recovers it."""
import logging
import threading
import uuid

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, RetryPolicy

from . import agents as A, db, llm, tools
from .schemas import WorkflowState

log = logging.getLogger("wfi.workflow")
TERMINAL = ("COMPLETED", "REJECTED", "FAILED", "REQUIRES_INTERVENTION")
RETRY = RetryPolicy(max_attempts=3, initial_interval=.5, retry_on=(psycopg.OperationalError, psycopg.errors.SerializationFailure, psycopg.errors.DeadlockDetected))


def after_monitor(s: WorkflowState):
    return ["skills", "productivity"] if s.issue else "close"


def after_risk(s: WorkflowState) -> str:
    if not all(s.valid.get(k) for k in s.plan_ids) and s.plan_round < A.MAX_PLAN_ROUNDS:
        return "optimise"
    return "request_approval" if any(s.valid.values()) else "intervene"


def after_decision(s: WorkflowState) -> str:
    if s.decision == "modify":
        return "optimise" if s.approval_round < A.MAX_APPROVALS else "intervene"
    return "execute" if s.decision == "approve" else "close"


def after_verify(s: WorkflowState) -> str:
    return "learn" if s.verified else "execute" if s.execution_attempt < A.MAX_EXECUTIONS else "intervene"


def build(checkpointer=None):
    g = StateGraph(WorkflowState)
    for name, fn in {"monitor": A.monitor, "skills": A.skills, "productivity": A.productivity, "forecasting": A.forecasting, "optimise": A.optimise, "risk_check": A.risk,
                     "request_approval": A.request_approval, "await_approval": A.await_approval, "execute": A.execute, "verify": A.verify, "learn": A.learn, "intervene": A.intervene, "close": A.close}.items():
        g.add_node(name, fn, retry_policy=RETRY)
    g.add_edge(START, "monitor")
    g.add_conditional_edges("monitor", after_monitor, ["skills", "productivity", "close"])
    g.add_edge(["skills", "productivity"], "forecasting")          # waits for both parallel agents
    g.add_edge("forecasting", "optimise")
    g.add_edge("optimise", "risk_check")
    g.add_conditional_edges("risk_check", after_risk, ["optimise", "request_approval", "intervene"])
    g.add_edge("request_approval", "await_approval")
    g.add_conditional_edges("await_approval", after_decision, ["optimise", "execute", "close", "intervene"])
    g.add_edge("execute", "verify")
    g.add_conditional_edges("verify", after_verify, ["learn", "execute", "intervene"])
    for n in ("learn", "intervene", "close"):
        g.add_edge(n, END)
    return g.compile(checkpointer=checkpointer)


class Conflict(RuntimeError):
    pass


class Runner:
    def __init__(self):
        self.saver = PostgresSaver(db.pool(), serde=JsonPlusSerializer(allowed_msgpack_modules=[("app.schemas", "AgentReport"), ("app.schemas", "Finding")]))
        self.saver.setup()
        self.graph = build(self.saver)
        self.threads: dict[str, threading.Thread] = {}
        self._lock = threading.Lock()

    def start(self, actor: str, fault_drill=False, background=True) -> str:
        with db.tx() as c:
            c.execute("SELECT pg_advisory_xact_lock(724002)")
            busy = c.execute("SELECT id,status FROM workflow_runs WHERE status<>ALL(%s) LIMIT 1", (list(TERMINAL),)).fetchone()
            if busy:
                raise Conflict(f"{busy['id']} is {'waiting for a decision' if busy['status'] == 'WAITING_FOR_APPROVAL' else 'still running'}. Finish it first.")
            if not c.execute("SELECT 1 FROM demo_state").fetchone():
                raise Conflict("The demo dataset is empty. Reset the demo first.")
            rid = f"RUN-{uuid.uuid4().hex[:8].upper()}"
            c.execute("INSERT INTO workflow_runs(id,status,trigger,created_by,fault_drill,reasoning_mode) VALUES (%s,'MONITORING','Started from the dashboard',%s,%s,%s)", (rid, actor, fault_drill, llm.mode()))
            c.execute("INSERT INTO run_transitions(run_id,status) VALUES (%s,'MONITORING')", (rid,))
            db.audit(actor, "run.started", rid, {"fault_drill": fault_drill}, c)
        self._go(rid, WorkflowState(run_id=rid), background)
        return rid

    def decide(self, background=True, **decision) -> dict:
        """Record the decision first (durable), then wake the paused graph."""
        r = tools.call("Human Approval", "record_manager_decision", decision)
        if not r.ok:
            raise Conflict(r.error)
        self._go(r.data["run_id"], Command(resume=r.data["decision_id"]), background)
        return r.data

    def _go(self, run_id, payload, background):
        def work():
            try:
                self.graph.invoke(payload, {"configurable": {"thread_id": run_id}, "recursion_limit": 60})
            except Exception as e:
                log.exception("run %s stopped", run_id)
                try:
                    A.set_status(run_id, "FAILED", type(e).__name__)
                    db.q("UPDATE workflow_runs SET error=%s WHERE id=%s", (f"{type(e).__name__}: {str(e)[:300]}", run_id))
                except Exception:
                    log.exception("could not store the failure of %s", run_id)
                if not background:
                    raise
        if not background:
            return work()
        with self._lock:
            old = self.threads.get(run_id)
            t = threading.Thread(target=lambda: (old.join() if old else None, work()), name=run_id, daemon=True)
            self.threads = {k: v for k, v in self.threads.items() if v.is_alive()} | {run_id: t}
            t.start()

    def resume(self, run_id: str, actor: str, background=True):
        """Continue a stopped run from its last PostgreSQL checkpoint."""
        run = db.one("SELECT status FROM workflow_runs WHERE id=%s", (run_id,))
        if not run:
            raise Conflict("Run not found")
        if (t := self.threads.get(run_id)) and t.is_alive():
            raise Conflict("This run is already working")
        snap = self.graph.get_state({"configurable": {"thread_id": run_id}})
        if run["status"] in ("COMPLETED", "REJECTED", "REQUIRES_INTERVENTION"):
            raise Conflict("This run has nothing left to resume")
        db.q("UPDATE agent_runs SET status='interrupted',finished_at=clock_timestamp() WHERE run_id=%s AND status='running'", (run_id,))
        db.q("UPDATE workflow_runs SET error=NULL WHERE id=%s", (run_id,))
        db.audit(actor, "run.resumed", run_id, {"from": list(snap.next)})
        payload = None if snap.created_at else WorkflowState(run_id=run_id)
        if snap.next == ("await_approval",):
            d = db.one("SELECT d.id FROM approval_decisions d JOIN approval_requests r ON r.id=d.request_id WHERE r.id=%s", (snap.values["request_id"],))
            if not d:
                A.set_status(run_id, "WAITING_FOR_APPROVAL")
                return
            payload = Command(resume=d["id"])
        self._go(run_id, payload, background)

    def recover(self):
        """After a restart: pick up runs that were cut off, including decided-but-not-resumed ones."""
        rows = db.q("SELECT w.id FROM workflow_runs w WHERE w.status<>ALL(%s) AND (w.status<>'WAITING_FOR_APPROVAL' OR EXISTS (SELECT 1 FROM approval_requests r WHERE r.run_id=w.id AND r.status<>'pending' "
                    "AND r.round=(SELECT max(round) FROM approval_requests x WHERE x.run_id=w.id)))", (list(TERMINAL),))
        for r in rows:
            log.warning("recovering %s from its checkpoint", r["id"])
            self.resume(r["id"], "system:startup")

    def wait(self, run_id, timeout=120):
        if t := self.threads.get(run_id):
            t.join(timeout)
