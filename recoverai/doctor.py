"""Read-only SDK connectivity checks; never print credentials or response bodies."""
import json
from http.client import HTTPException
from importlib.metadata import version, PackageNotFoundError
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

from .config import Settings
from .worker import collector_opener


def get(settings,path,*,authenticated=False):
    headers={"Authorization":"Bearer "+settings.token} if authenticated else {}
    request=Request(settings.url+path,headers=headers)
    try:
        with collector_opener(settings.url).open(request,timeout=3) as response:
            if response.status!=200:
                return "unavailable",None
            data=response.read(4097)
            if len(data)>4096:
                return "incompatible",None
            result=json.loads(data)
            if not isinstance(result,dict):
                return "incompatible",None
            return "ok",result
    except HTTPError as exc:
        exc.close()
        if exc.code in (401,403):
            return "credential_rejected",None
        if exc.code==404 or 300<=exc.code<400:
            return "incompatible",None
        return "unavailable",None
    except (URLError,OSError,HTTPException):
        return "unreachable",None
    except (ValueError,UnicodeError,RecursionError):
        return "incompatible",None


def check(framework="python"):
    result={"configuration":"ok","collector":"not_checked","ingestion":"not_checked",
            "first_event_received":None,"framework":framework,"framework_status":"ok"}
    packages={"langchain":"langchain-core","langgraph":"langgraph","openai-agents":"openai-agents","pydantic-ai":"pydantic-ai-slim","crewai":"crewai"}
    if framework in packages:
        try:
            result["framework_version"]=version(packages[framework])
            if framework == "crewai" and result["framework_version"] != "1.15.54":
                result["framework_status"]="unsupported_version"
        except PackageNotFoundError:
            result["framework_status"]="missing"
    try:
        settings=Settings.from_env()
    except ValueError as exc:
        result.update(configuration="invalid",next_step=str(exc))
        return 2,result
    state,body=get(settings,"/health")
    if state=="ok" and body.get("status")!="ok":
        state="incompatible"
    result["collector"]=state
    if state!="ok":
        result["next_step"]="Start RecoverAI and check the configured URL, TLS and database health."
        return 1,result
    state,body=get(settings,"/api/ingestion/status?"+urlencode({"project_id":settings.project}),authenticated=True)
    if state=="ok" and (body.get("status")!="ok" or type(body.get("schema_version")) is not int or
            body["schema_version"]!=1 or type(body.get("first_event_received")) is not bool):
        state="incompatible"
    result["ingestion"]=state
    if state!="ok":
        result["next_step"]=("Check that the token belongs to this project and has not been revoked." if state=="credential_rejected"
            else "Check the collector version and availability.")
        return 1,result
    result["first_event_received"]=body["first_event_received"]
    if result["framework_status"]=="unsupported_version":
        result["next_step"]="Install the pinned CrewAI 1.15.54 extra in an isolated environment."
        return 1,result
    if result["framework_status"]=="missing":
        result["next_step"]="Install the selected framework extra in the application's environment."
        return 1,result
    result["next_step"]=("Connected; inspect executions in the dashboard." if result["first_event_received"]
        else "Connected; run your instrumented application to send the first event.")
    return 0,result


def doctor(framework="python", as_json=False):
    code,result=check(framework)
    if as_json:
        print(json.dumps(result))
    else:
        print("RecoverAI connection check")
        for name in ("configuration","collector","ingestion","framework_status"):
            print(f"  {name}: {result[name]}")
        received=result["first_event_received"]
        print("  first event: "+("not checked" if received is None else "received" if received else "not yet received"))
        print(result["next_step"])
    return code
