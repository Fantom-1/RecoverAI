"""Fixed-origin, opt-in provider transport. No SDK telemetry or automatic retries."""
from dataclasses import dataclass, field
import json
import os
import re
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler
from urllib.error import HTTPError, URLError

PROVIDERS = {
    "openai": ("OPENAI_API_KEY", "gpt-6.1-terra"),
    "google": ("GEMINI_API_KEY", "gemini-3.8-flash"),
    "anthropic": ("ANTHROPIC_API_KEY", "claude-haiku-5-5"),
}
MAX_RESPONSE = 128 * 1024
MAX_OUTPUT = 1024


@dataclass(frozen=True)
class Provider:
    name: str
    model: str
    key: str = field(repr=False)

    def __post_init__(self):
        if (self.name not in PROVIDERS or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", self.model)
                or not isinstance(self.key,str) or not 1<=len(self.key)<=4096
                or any(ord(c)<33 or ord(c)>126 for c in self.key)):
            raise ValueError("Invalid AI diagnosis provider configuration")


def configured(env=None):
    env=os.environ if env is None else env
    if env.get("RECOVERAI_AI_DIAGNOSIS")!="1":
        return {}
    result={}
    for name,(key_name,default) in PROVIDERS.items():
        key=env.get(key_name) or (env.get("GOOGLE_API_KEY") if name=="google" else None)
        if key:
            try:
                result[name]=Provider(name,env.get("RECOVERAI_"+name.upper()+"_MODEL") or default,key)
            except ValueError:
                # One bad configuration must not break local diagnosis.
                continue
    return result


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


class ProviderFailure(Exception):
    """Only fixed internal error categories cross the application boundary."""


def request_spec(provider,prompt):
    headers={"Content-Type":"application/json","Accept":"application/json"}
    if provider.name=="openai":
        headers["Authorization"]="Bearer "+provider.key
        return ("https://api.openai.com/v1/responses",headers,
                {"model":provider.model,"input":prompt,"store":False,
                 "max_output_tokens":MAX_OUTPUT,"text":{"format":{"type":"json_object"}}})
    if provider.name=="google":
        headers["x-goog-api-key"]=provider.key
        return ("https://generativelanguage.googleapis.com/v1beta/models/"+provider.model+":generateContent",headers,
                {"contents":[{"role":"user","parts":[{"text":prompt}]}],
                 "generationConfig":{"maxOutputTokens":MAX_OUTPUT,"responseMimeType":"application/json"}})
    if provider.name=="anthropic":
        headers.update({"x-api-key":provider.key,"anthropic-version":"2026-10-21"})
        return ("https://api.anthropic.com/v1/messages",headers,
                {"model":provider.model,"max_tokens":MAX_OUTPUT,
                 "messages":[{"role":"user","content":prompt}]})
    raise ProviderFailure("invalid_provider")


def transport(url,headers,body):
    """TLS verification on; no redirects or implicit proxy; one bounded request."""
    try:
        req=Request(url,data=json.dumps(body).encode("utf-8"),headers=headers,method="POST")
        with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=12) as response:
            raw=response.read(MAX_RESPONSE+1)
            if len(raw)>MAX_RESPONSE:
                raise ProviderFailure("invalid_response")
            return json.loads(raw)
    except HTTPError as exc:
        # Never read/log provider error bodies; they can echo sensitive inputs.
        exc.close()
        raise ProviderFailure("provider_unavailable") from None
    except (URLError,OSError,ValueError,RecursionError):
        raise ProviderFailure("provider_unavailable") from None


def usage_count(value):
    return value if type(value) is int and 0<=value<=10000000 else None


def invoke(provider,prompt,send=transport):
    url,headers,body=request_spec(provider,prompt)
    response=send(url,headers,body)
    try:
        if provider.name=="openai":
            if response["status"]!="completed":
                raise ValueError()
            parts=[p["text"] for item in response["output"] if item["type"]=="message"
                   for p in item["content"] if p["type"]=="output_text"]
            usage=response.get("usage") or {}
            counts={"input_tokens":usage_count(usage.get("input_tokens")),
                    "output_tokens":usage_count(usage.get("output_tokens"))}
        elif provider.name=="google":
            candidate=response["candidates"][0]
            if candidate["finishReason"]!="STOP":
                raise ValueError()
            parts=[p["text"] for p in candidate["content"]["parts"] if not p.get("thought") and "text" in p]
            usage=response.get("usageMetadata") or {}
            counts={"input_tokens":usage_count(usage.get("promptTokenCount")),
                    "output_tokens":usage_count(usage.get("candidatesTokenCount")),
                    "total_tokens":usage_count(usage.get("totalTokenCount"))}
        else:
            if response["stop_reason"]!="end_turn":
                raise ValueError()
            parts=[p["text"] for p in response["content"] if p["type"]=="text"]
            usage=response.get("usage") or {}
            counts={"input_tokens":usage_count(usage.get("input_tokens")),
                    "output_tokens":usage_count(usage.get("output_tokens"))}
        if len(parts)!=1 or not isinstance(parts[0],str) or len(parts[0])>4096:
            raise ValueError()
        return parts[0],counts
    except (AttributeError,KeyError,IndexError,TypeError,ValueError):
        raise ProviderFailure("invalid_response") from None
