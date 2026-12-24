"""Rebuild a conservative execution view from immutable events."""


def project_trace(events):
    attempts = {}
    reasons = set()
    terminal = []
    checkpoints = []
    started = False
    runtime = set()
    for expected, e in enumerate(events):
        kind = e["kind"]
        if terminal:
            reasons.add("event_after_terminal")
        runtime.add((e["framework"], e["framework_version"], e["workflow_version"]))
        if e["sequence"] != expected or kind == "trace.gap":
            reasons.add("event_gap")
        if kind == "run.started":
            if started or expected != 0:
                reasons.add("invalid_lifecycle")
            started = True
        elif kind.startswith("run."):
            terminal.append(kind.split(".")[1])
        elif kind.startswith("node."):
            state = kind.split(".")[1]
            node = attempts.setdefault(e["attempt_id"], {
                "attempt_id": e["attempt_id"], "node_id": e["node_id"],
                "node_name": e["node_name"], "status": "unknown", "events": [], "depends_on": []})
            if node["node_id"] != e["node_id"] or node["node_name"] != e["node_name"]:
                reasons.add("attempt_conflict")
            old = node["status"]
            if not (old == "unknown" and state in ("started", "skipped") or
                    old == "started" and state in ("completed", "failed")):
                reasons.add("attempt_conflict")
            node["status"] = state
            node["events"].append(e["event_id"])
            node["depends_on"] = sorted(set(node["depends_on"]) | set(e.get("depends_on", [])))
        elif kind == "checkpoint.saved":
            checkpoints.append({"event_id": e["event_id"], "checkpoint_ref": e["checkpoint_ref"],
                                "thread_ref": e["thread_ref"]})
    if any(framework=="opentelemetry" for framework,_,_ in runtime):
        reasons.add("otel_observation_only")
    if not started or len(terminal) > 1 or len(runtime) > 1:
        reasons.add("invalid_lifecycle")
    if terminal and any(n["status"] == "started" for n in attempts.values()):
        reasons.add("unfinished_attempt")
    if terminal == ["completed"] and any(n["status"] == "failed" for n in attempts.values()):
        # A recovered retry can have a completed run, but it is not evidence for replay.
        reasons.add("failed_attempt_in_completed_run")
    edges = []
    for node in attempts.values():
        for source in node["depends_on"]:
            if source not in attempts or source == node["attempt_id"]:
                reasons.add("invalid_dependency")
            else:
                edges.append({"source": source, "target": node["attempt_id"]})
    # Kahn's algorithm flags cycles without recursive traversal.
    incoming = {k: 0 for k in attempts}
    outgoing = {k: [] for k in attempts}
    for edge in edges:
        incoming[edge["target"]] += 1
        outgoing[edge["source"]].append(edge["target"])
    ready = [k for k, count in incoming.items() if not count]
    count = 0
    while ready:
        count += 1
        for target in outgoing[ready.pop()]:
            incoming[target] -= 1
            if not incoming[target]:
                ready.append(target)
    if count != len(attempts):
        reasons.add("dependency_cycle")
    return {"status": terminal[-1] if len(terminal) == 1 else "unknown" if terminal else "running",
            "complete": not reasons and bool(terminal), "issues": sorted(reasons),
            "nodes": list(attempts.values()), "edges": edges, "checkpoints": checkpoints,
            "recoverable": False, "recovery_reason": "Native worker validation required"}
