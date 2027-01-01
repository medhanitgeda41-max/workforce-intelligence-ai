"""Optional copy of each agent's conclusion in Neo4j. The app works the same without it. No names of people are sent."""
import logging
import os
import threading
from functools import lru_cache

log = logging.getLogger("workforce.evidence")


@lru_cache
def driver():
    from neo4j import GraphDatabase
    logging.getLogger("neo4j").setLevel("ERROR")
    return GraphDatabase.driver(os.environ["NEO4J_URI"], auth=(os.getenv("NEO4J_USERNAME", "neo4j"), os.environ["NEO4J_PASSWORD"]), connection_timeout=8)


def write_evidence(run_id: int, agent: str, conclusion: str):
    if not (os.getenv("NEO4J_URI") and os.getenv("NEO4J_PASSWORD")):
        return

    def work():
        try:
            driver().execute_query("MERGE (r:AgentRun {id:$run}) CREATE (r)-[:HAS_EVIDENCE]->(:AgentEvidence {agent:$agent, conclusion:$text, at:datetime()})",
                                   run=run_id, agent=agent, text=conclusion, database_=os.getenv("NEO4J_DATABASE", "neo4j"))
        except Exception as e:
            log.warning("evidence graph not reachable: %s", type(e).__name__)
    threading.Thread(target=work, daemon=True).start()
