"""Single-process resource limits for the local API (not a distributed firewall)."""
import math
import os
import threading
import time

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse


class RateLimit:
    def __init__(self,limit=None,window=60):
        self.limit=int(os.environ.get("RECOVERAI_REQUESTS_PER_MINUTE","1200")) if limit is None else limit
        if not 1<=self.limit<=60000 or window<=0:
            raise ValueError("Invalid API rate limit")
        self.window=window
        self.start=time.monotonic()
        self.peers={}
        self.total=0
        self.lock=threading.Lock()

    def allow(self,peer):
        with self.lock:
            now=time.monotonic()
            if now-self.start>=self.window:
                self.start=now
                self.peers.clear()
                self.total=0
            count=self.peers.get(peer,0)
            if (count>=self.limit or self.total>=5*self.limit or
                (peer not in self.peers and len(self.peers)>=4096)):
                return max(1,math.ceil(self.window-(now-self.start)))
            self.peers[peer]=count+1
            self.total+=1
            return None


class APIGuard:
    def __init__(self,app,limiter):
        self.app=app
        self.limiter=limiter

    async def __call__(self,scope,receive,send):
        if scope["type"]!="http":
            return await self.app(scope,receive,send)
        path=scope["path"].rstrip("/")
        protected=path.startswith("/api/") or path=="/v1/traces"

        async def safe_send(message):
            if message["type"]=="http.response.start":
                headers=MutableHeaders(scope=message)
                headers["Cache-Control"]="no-store"
                headers["X-Content-Type-Options"]="nosniff"
                headers["Referrer-Policy"]="no-referrer"
                headers["X-Frame-Options"]="DENY"
            await send(message)

        async def reject(status,detail,headers=None):
            await JSONResponse({"detail":detail},status_code=status,headers=headers)(scope,receive,safe_send)

        if len(scope.get("query_string",b""))>4096 or len(path)>2048:
            return await reject(414,"request target too large")
        # No application route serves large downloadable content requiring ranges.
        # Avoid exposing the pinned Starlette FileResponse range parser to arbitrary requests.
        if any(k==b"range" for k,_ in scope["headers"]):
            return await reject(416,"range requests are not supported")
        if not protected:
            return await self.app(scope,receive,send)

        # The ASGI server's peer, not a caller-supplied forwarded header.
        peer=(scope.get("client") or ("unknown",0))[0]
        retry=self.limiter.allow(peer)
        if retry is not None:
            return await reject(429,"request rate exceeded",{"Retry-After":str(retry)})
        cap=1024*1024 if path=="/v1/traces" else 65536
        lengths=[v for k,v in scope["headers"] if k==b"content-length"]
        if lengths:
            if len(lengths)!=1 or not lengths[0].isdigit() or len(lengths[0])>12:
                return await reject(400,"invalid content length")
            if int(lengths[0])>cap:
                return await reject(413,"request body too large")
        # Streaming ingestion already performs its own bounded reads. For all other
        # JSON endpoints, enforce actual bytes before framework parsing, even chunked.
        if path not in ("/v1/traces","/api/executions/events") and scope["method"] in ("POST","PUT","PATCH","DELETE"):
            raw=bytearray()
            while True:
                message=await receive()
                if message["type"]=="http.disconnect":
                    return
                chunk=message.get("body",b"")
                if len(raw)+len(chunk)>cap:
                    return await reject(413,"request body too large")
                raw.extend(chunk)
                if not message.get("more_body",False):
                    break
            first=True
            async def replay():
                nonlocal first
                if first:
                    first=False
                    return {"type":"http.request","body":bytes(raw),"more_body":False}
                return await receive()
            return await self.app(scope,replay,safe_send)
        return await self.app(scope,receive,safe_send)
