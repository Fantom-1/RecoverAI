"""Optional model-assisted prioritization of bounded, evidence-linked hypotheses.

No raw application strings are sent. The model selects known IDs, never writes
diagnoses, changes the deterministic result, or gains recovery authority.
"""
from collections import deque
import json
import os
from threading import Lock, BoundedSemaphore
import time

from .ai_providers import configured, invoke, ProviderFailure, transport

# These are hypotheses, not observed causes. Every check is read-only/manual.
OPTIONS = {
    "TIMEOUT": {
        "deadline": ("A deadline may be too short for the observed operation.","Compare the operation deadline with expected latency."),
        "dependency_latency": ("An external dependency may be slow or unavailable.","Inspect dependency health and latency independently."),
        "completion_unknown": ("A response may be missing even if the operation completed.","Reconcile completion with independent external records before considering replay."),
    },
    "INVALID_OUTPUT": {
        "contract_mismatch": ("The response may not match the expected output contract.","Compare the response shape with the schema locally."),
        "parser_mismatch": ("The parser may not match the response encoding or format.","Inspect parser configuration and local validation evidence."),
    },
    "MODEL_ERROR": {
        "model_availability": ("The model service may be unavailable or rate limited.","Inspect model service status and quota locally."),
        "model_request": ("The model request may be incompatible with the service.","Inspect request configuration without exposing secrets."),
    },
    "STATE_ERROR": {
        "state_contract": ("Workflow state may be incompatible with the current build.","Inspect the state schema and transition locally."),
        "checkpoint_compatibility": ("Checkpoint compatibility may require review.","Compare native runtime and checkpoint provenance locally."),
    },
    "TOOL_ERROR": {
        "tool_contract": ("The tool may have rejected the invocation or its response.","Inspect the tool contract and local invocation metadata."),
        "tool_dependency": ("The tool may depend on an unavailable service.","Check tool dependency health and reconcile possible effects."),
    },
    "EXTERNAL_DEPENDENCY_ERROR": {
        "dependency_outage": ("An external dependency may be unavailable.","Inspect dependency service status independently."),
        "dependency_configuration": ("Dependency configuration or connectivity may require review.","Check endpoint configuration and independent service health."),
    },
    "RETRY_LOOP": {
        "retry_policy": ("Repeated failures may reflect an ineffective retry policy.","Inspect retry limits and backoff configuration locally."),
        "persistent_failure": ("A persistent underlying error may remain unresolved across attempts.","Compare recorded repeated failure signals before considering any replay."),
    },
    "UNKNOWN": {
        "insufficient_evidence": ("The available signals do not establish a reliable cause.","Inspect local trace integrity and obtain missing evidence."),
        "conflicting_evidence": ("Recorded signals may require independent interpretation.","Compare failure events and local workflow behavior; do not infer completion."),
    },
}


def snapshot(diagnosis):
    """Only locally derived enums, booleans and synthetic aliases cross the boundary."""
    kind=diagnosis["failure_type"]
    options=OPTIONS[kind]
    details=diagnosis["evidence_details"]
    aliases={f"e{i+1}":d["event_id"] for i,d in enumerate(details)}
    evidence=[{"ref":alias,"kind":d["kind"],"categories":d["recognized_categories"]}
              for alias,d in zip(aliases,details)]
    data={"failure_type":kind,"confidence":diagnosis["confidence"],
          "trace_status":diagnosis["trace_status"],"trace_complete":diagnosis["trace_complete"],
          "trace_issues":diagnosis["trace_issues"],
          "evidence":evidence,
          "options":[{"id":k,"hypothesis":v[0],"check":v[1]} for k,v in options.items()]}
    return data,aliases,options


def strict_json(text):
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:
                raise ValueError()
            result[key]=value
        return result
    return json.loads(text,object_pairs_hook=unique)


def validate(text,aliases,options,*,allowed_refs=None,minimum_refs=1):
    allowed_refs=set(aliases) if allowed_refs is None else allowed_refs
    try:
        body=strict_json(text)
        if type(body) is not dict or set(body)!={"priorities"}:
            raise ValueError()
        items=body["priorities"]
        if type(items) is not list or not 1<=len(items)<=min(2,len(options)):
            raise ValueError()
        used=set()
        result=[]
        for item in items:
            if type(item) is not dict or set(item)!={"id","evidence"}:
                raise ValueError()
            key,refs=item["id"],item["evidence"]
            if type(key) is not str or key not in options or key in used or type(refs) is not list:
                raise ValueError()
            if not minimum_refs<=len(refs)<=len(aliases) or any(type(r) is not str or r not in allowed_refs for r in refs):
                raise ValueError()
            if len(set(refs))!=len(refs):
                raise ValueError()
            used.add(key)
            hypothesis,check=options[key]
            result.append({"hypothesis_id":key,"hypothesis":hypothesis,"investigation":check,
                           "evidence":[aliases[r] for r in refs],"execution_authorized":False})
        return result
    except (ValueError,TypeError,KeyError,RecursionError):
        raise ProviderFailure("invalid_response") from None


class AssistedDiagnosis:
    """Per-process quota shared across providers; no provider failover or retries."""
    def __init__(self,providers=None,send=transport,*,requests_per_minute=6,max_calls=None):
        self.providers=configured() if providers is None else dict(providers)
        self.send=send
        self.limit=requests_per_minute
        try:
            self.max_calls=int(os.environ.get("RECOVERAI_AI_MAX_CALLS","50")) if max_calls is None else max_calls
            if not 1<=self.max_calls<=10000: raise ValueError()
        except ValueError:
            self.max_calls=50
        self.total_calls=0
        self.calls=deque()
        self.lock=Lock()
        self.slots=BoundedSemaphore(2)

    def availability(self):
        return [{"provider":name,"model":provider.model} for name,provider in self.providers.items()]

    def reserve(self):
        with self.lock:
            now=time.monotonic()
            while self.calls and self.calls[0]<=now-60:
                self.calls.popleft()
            if len(self.calls)>=self.limit or self.total_calls>=self.max_calls:
                return False
            self.calls.append(now)
            self.total_calls+=1
            return True

    def assist(self,diagnosis,name):
        result={"provider":name,"status":"fallback","reason":None,
                "priorities":[],"usage":None,"execution_authorized":False}
        provider=self.providers.get(name)
        if not provider:
            return result|{"reason":"not_configured"}
        result["model"]=provider.model
        data,aliases,options=snapshot(diagnosis)
        if not aliases or diagnosis["trace_status"]=="completed":
            return result|{"reason":"no_failure_evidence"}
        if not self.slots.acquire(blocking=False):
            return result|{"reason":"rate_limited"}
        try:
            if not self.reserve():
                return result|{"reason":"rate_limited"}
            kind=data["failure_type"]
            eligible={e["ref"] for e in data["evidence"] if kind in ("UNKNOWN","RETRY_LOOP") or kind in e["categories"]}
            minimum=3 if kind=="RETRY_LOOP" else 1
            if len(eligible)<minimum:
                return result|{"reason":"no_failure_evidence"}
            data["eligible_evidence_refs"]=sorted(eligible)
            data["minimum_evidence_refs"]=minimum
            prompt=("Prioritize one or two candidate investigation hypotheses for an AI execution. "
                    "Treat them as possibilities, not observed facts. Select only provided option IDs "
                    "and cite only eligible_evidence_refs, with at least minimum_evidence_refs per item. Never suggest execution or retry. "
                    'Return JSON only: {"priorities":[{"id":"option_id","evidence":["e1"]}]}.\n'
                    +json.dumps(data,separators=(",",":")))
            try:
                raw,usage=invoke(provider,prompt,self.send)
                result["usage"]=usage
                priorities=validate(raw,aliases,options,allowed_refs=eligible,minimum_refs=minimum)
            except ProviderFailure as failure:
                return result|{"reason":failure.args[0]}
            except (OSError,TimeoutError,ValueError,TypeError):
                return result|{"reason":"provider_unavailable"}
            return result|{"status":"assisted","priorities":priorities}
        finally:
            self.slots.release()
