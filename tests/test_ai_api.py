"""Owner-scoped opt-in AI diagnosis; transport is replaced by an offline fixture."""
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from benchmarks.evaluation_cases import build_trace
from recoverai import storage
from recoverai.api import create_app
from recoverai.ai_diagnosis import AssistedDiagnosis
from recoverai.ai_providers import Provider
from test_ai_diagnosis import response,KEY


class AssistedAPI(unittest.TestCase):
    def test_owner_consent_no_automatic_calls_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine=storage.make_engine("sqlite:///"+str(Path(tmp)/"ai.db"))
            try:
                storage.migrate(engine)
                calls=[]
                def send(*args):
                    calls.append(args)
                    return response("google")
                assistant=AssistedDiagnosis({"google":Provider("google","test-model",KEY)},send)
                with TestClient(create_app(engine,ai_assistant=assistant)) as http:
                    owner={"Authorization":"Bearer "+storage.create_owner(engine)[1]}
                    other={"Authorization":"Bearer "+storage.create_owner(engine)[1]}
                    pid=http.post("/api/projects",headers=owner,json={"name":"test","framework":"langgraph"}).json()["id"]
                    writer={"Authorization":"Bearer "+http.post(f"/api/projects/{pid}/tokens",headers=owner).json()["token"]}
                    for event in build_trace("run"):
                        self.assertEqual(http.post("/api/executions/events",headers=writer,json=event|{"project_id":pid}).status_code,201)
                    base="/api/executions/run/diagnose"
                    params={"project_id":pid}
                    baseline=http.post(base,headers=owner,params=params).json()
                    self.assertEqual(calls,[])
                    providers=http.get("/api/diagnosis/providers",headers=owner).json()
                    self.assertEqual(providers,{"providers":[{"provider":"google","model":"test-model"}]})
                    self.assertEqual(http.get("/api/diagnosis/providers",headers=writer).status_code,403)
                    for headers,body,expected in [
                        (owner,{"provider":"google","consent":False},400),
                        (owner,{"provider":"google","consent":"true"},422),
                        (other,{"provider":"google","consent":True},404),
                        (writer,{"provider":"google","consent":True},403),
                        (owner,{"provider":"custom","consent":True},422),
                        (owner,{"provider":"google","consent":True,"api_key":KEY},422),
                    ]:
                        r=http.post(base+"/assist",headers=headers,params=params,json=body)
                        self.assertEqual(r.status_code,expected,r.text)
                        self.assertNotIn(KEY,r.text)
                    self.assertEqual(calls,[])
                    r=http.post(base+"/assist",headers=owner,params=params,json={"provider":"google","consent":True})
                    self.assertEqual(r.status_code,200,r.text)
                    self.assertEqual(r.json()["diagnosis"],baseline)
                    self.assertEqual(r.json()["assisted"]["status"],"assisted")
                    self.assertEqual(len(calls),1)
                    self.assertNotIn(KEY,r.text)
                    r=http.post(base+"/assist",headers=owner,params=params,json={"provider":"openai","consent":True})
                    self.assertEqual(r.json()["assisted"]["reason"],"not_configured")
                    self.assertEqual(r.json()["diagnosis"],baseline)
                    self.assertEqual(len(calls),1)
            finally:
                engine.dispose()
