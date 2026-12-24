"""Application-side worker protocol. Never loads code from recovery requests."""
from dataclasses import asdict
import json
import ipaddress
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def collector_opener(url):
    """Do not send loopback collector credentials through a system proxy or follow redirects."""
    host=urlsplit(url).hostname
    try:
        local=ipaddress.ip_address(host).is_loopback
    except ValueError:
        local=host=="localhost"
    return build_opener(NoRedirect(),ProxyHandler({})) if local else build_opener(NoRedirect())


class RecoveryClient:
    def __init__(self, base, recovery_id, token):
        self.url = base.rstrip("/") + "/api/recoveries/" + recovery_id
        self.token = token
        self.opener = collector_opener(self.url)

    def post(self, action, body):
        req = Request(self.url + "/" + action, data=json.dumps(body).encode(), method="POST",
                      headers={"Authorization":"Bearer "+self.token,"Content-Type":"application/json"})
        with self.opener.open(req,timeout=5) as response:
            return json.load(response)


def propose(client, inspect, lock):
    """Inspect the native checkpoint while holding the application's thread lock."""
    with lock():
        evidence=inspect()
        return client.post("evidence",asdict(evidence))


def recover(client, inspect, resume, verify, lock, *, resume_traced=None):
    """Run only developer-registered callbacks, after an atomic server claim.

    The caller must coordinate ALL invocations on the same native thread with lock().
    No retry of a lost claim response or a dispatched recovery is performed.
    """
    with lock():
        evidence=inspect()
        if evidence.route()!="review":
            # Submit the changed evidence so the approved proposal is made stale.
            return client.post("claim",asdict(evidence))
        claim=client.post("claim",asdict(evidence))
        if claim.get("state")!="dispatched":
            return claim
        nonce=claim["claim"]
        terminal=verified=False
        try:
            result=resume_traced(claim) if resume_traced else resume()
            terminal,verified=verify(result)
            terminal=terminal is True
            verified=verified is True
        except Exception:
            client.post("report",{"claim":nonce,"terminal":False,"verified":False})
            raise
        return client.post("report",{"claim":nonce,"terminal":terminal,"verified":verified})
