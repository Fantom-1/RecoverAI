import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from recoverai.policy import Evidence, Journal
from recoverai.runtime import native_runtime, check_sqlite_runtime


class State(TypedDict):
    value: int


def build(ledger, saver):
    def tick(name):
        with ledger:
            ledger.execute("INSERT INTO calls VALUES(?)", (name,))
        return ledger.execute("SELECT COUNT(*) FROM calls WHERE name=?", (name,)).fetchone()[0]

    def first(state):
        tick("A")
        return {"value": 10}

    def lookup(state):
        if tick("B") == 1:
            raise TimeoutError("injected read timeout")
        return {"value": state["value"] * 2}

    def last(state):
        tick("C")
        return {"value": state["value"] + 1}

    graph = StateGraph(State)
    for name, fn in [("A", first), ("B", lookup), ("C", last)]:
        graph.add_node(name, fn)
    for before, after in [(START, "A"), ("A", "B"), ("B", "C"), ("C", END)]:
        graph.add_edge(before, after)
    return graph.compile(checkpointer=saver)


def evidence(snapshot):
    config = snapshot.config["configurable"]
    valid = snapshot.next == ("B",) and len(snapshot.tasks) == 1
    if valid:
        task = snapshot.tasks[0]
        valid = task.name == "B" and not task.interrupts and "TimeoutError" in str(task.error)
    return Evidence(config["thread_id"], config.get("checkpoint_id", ""), "abc-v1",
                    snapshot.next, ("read", "read"), "TIMEOUT", bool(valid), native_runtime())


def run(folder, action):
    folder.mkdir(parents=True, exist_ok=True)
    check_sqlite_runtime(folder, create=action == "start")
    config = {"configurable": {"thread_id": "demo"}}
    with closing(sqlite3.connect(folder / "lock.db")) as lock, \
         closing(sqlite3.connect(folder / "calls.db")) as ledger, \
         closing(Journal(folder / "journal.db")) as journal, \
         SqliteSaver.from_conn_string(str(folder / "graph.db")) as saver:
        lock.execute("BEGIN IMMEDIATE")
        ledger.execute("CREATE TABLE IF NOT EXISTS calls(name TEXT)")
        graph = build(ledger, saver)
        def counts():
            return dict(ledger.execute("SELECT name,COUNT(*) FROM calls GROUP BY name"))
        if action == "start":
            if counts() or journal.state("demo") != "absent":
                raise SystemExit("Use a fresh directory for a new run.")
            try:
                graph.invoke({"value": 0}, config, durability="sync")
            except TimeoutError:
                ev = evidence(graph.get_state(config))
                return dict(route=journal.propose(ev), counts=counts(), checkpoint=ev.checkpoint)
            raise RuntimeError("expected injected timeout")
        if journal.state("demo") != "review":
            return dict(route="blocked", state=journal.state("demo"), counts=counts())
        current = evidence(graph.get_state(config))
        if current.route() != "review":
            return dict(route="blocked", counts=counts())
        print("Preserve A. Retry B and execute C. Both are test reads.", flush=True)
        approved = input("Type APPROVE to continue, anything else rejects.\n") == "APPROVE"
        route = journal.claim(evidence(graph.get_state(config)), approved)
        if route != "dispatched":
            return dict(route=route, counts=counts())
        try:
            result = graph.invoke(None, config, durability="sync")
            final = graph.get_state(config)
            valid = result["value"] == 21 and counts() == {"A": 1, "B": 2, "C": 1}
            status = journal.finish("demo", terminal=not final.next, verified=valid)
            return dict(route=status, counts=counts(), value=result["value"])
        except Exception:
            journal.finish("demo", terminal=False, verified=False)
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["start", "resume"])
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.directory, args.action)))
