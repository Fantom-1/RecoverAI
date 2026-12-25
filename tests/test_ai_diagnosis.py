import json
import unittest
from unittest.mock import patch

from benchmarks.evaluation_cases import build_trace
from recoverai.ai_diagnosis import AssistedDiagnosis
from recoverai.ai_providers import Provider, configured, request_spec, invoke, ProviderFailure
from recoverai.diagnosis import diagnose


KEY="synthetic-secret-key"
VALID=json.dumps({"priorities":[{"id":"deadline","evidence":["e1"]}]})
ENV={"RECOVERAI_AI_DIAGNOSIS":"1","OPENAI_API_KEY":KEY,
     "GEMINI_API_KEY":KEY,"ANTHROPIC_API_KEY":KEY}


def response(name,value=VALID):
    if name=="openai":
        return {"status":"completed","output":[{"type":"message","content":[{"type":"output_text","text":value}]}],
                "usage":{"input_tokens":20,"output_tokens":10}}
    if name=="google":
        return {"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":value}]}}],
                "usageMetadata":{"promptTokenCount":20,"candidatesTokenCount":10,"totalTokenCount":30}}
    return {"stop_reason":"end_turn","content":[{"type":"text","text":value}],
            "usage":{"input_tokens":20,"output_tokens":10}}


class AssistedDiagnosisTests(unittest.TestCase):
    def setUp(self):
        self.baseline=diagnose(list(build_trace("PRIVATE-PROJECT")))
        self.providers=configured(ENV)

    def test_opt_in_and_config(self):
        self.assertEqual(configured({"OPENAI_API_KEY":KEY}),{})
        self.assertEqual(set(self.providers),{"google","openai","anthropic"})
        self.assertNotIn(KEY,repr(self.providers))
        self.assertEqual(configured(ENV|{"RECOVERAI_OPENAI_MODEL":"https://bad"}) .keys(),{"google","anthropic"})
        self.assertIn("google",configured({"RECOVERAI_AI_DIAGNOSIS":"1","GOOGLE_API_KEY":KEY}))

    def test_all_three_native_requests(self):
        for name,p in self.providers.items():
            with self.subTest(name=name):
                calls=[]
                def send(url,headers,body):
                    calls.append((url,headers,body))
                    return response(name)
                service=AssistedDiagnosis({name:p},send)
                result=service.assist(self.baseline,name)
                self.assertEqual(result["status"],"assisted")
                self.assertEqual(len(calls),1)
                url,headers,body=calls[0]
                origin={"openai":"https://api.openai.com/v1/responses",
                        "google":"https://generativelanguage.googleapis.com/v1beta/models/",
                        "anthropic":"https://api.anthropic.com/v1/messages"}[name]
                self.assertTrue(url.startswith(origin))
                self.assertNotIn(KEY,url)
                self.assertIn(KEY,str(headers))
                self.assertNotIn(KEY,json.dumps(body))
                self.assertNotIn("PRIVATE-PROJECT",json.dumps(body))
                self.assertNotIn("lookup",json.dumps(body))
                self.assertNotIn("lg-runtime-v1",json.dumps(body))
                self.assertEqual(result["priorities"][0]["evidence"],self.baseline["evidence"])
                self.assertFalse(result["execution_authorized"])
                self.assertFalse(result["priorities"][0]["execution_authorized"])
                self.assertEqual(result["usage"]["input_tokens"],20)
                self.assertNotIn(KEY,json.dumps(result))

    def test_reject_untrusted_response(self):
        values=[
            "not-json",
            '{"priorities":[{"id":"deadline","evidence":["invented"]}]}',
            '{"priorities":[{"id":"retry_now","evidence":["e1"]}]}',
            '{"priorities":[{"id":"deadline","evidence":["e1"],"execution_authorized":true}]}',
            '{"priorities":[{"id":"deadline","evidence":["e1","e1"]}]}',
            '{"priorities":[{"id":"deadline","id":"dependency_latency","evidence":["e1"]}]}',
            '{"priorities":[{"id":"deadline","evidence":[]}]}',
            '{"priorities":[{"id":"deadline","evidence":["e1"]}],"extra":"private"}',
            '{"priorities":[{"id":"deadline","evidence":["e1"]},{"id":"deadline","evidence":["e1"]}]}',
        ]
        for name,p in self.providers.items():
            for raw in values:
                with self.subTest(name=name,raw=raw):
                    service=AssistedDiagnosis({name:p},lambda *_:response(name,raw))
                    result=service.assist(self.baseline,name)
                    self.assertEqual(result["reason"],"invalid_response")
                    self.assertEqual(result["priorities"],[])
                    self.assertFalse(result["execution_authorized"])

    def test_network_failure_and_rate_limit_never_fail_over(self):
        calls=[]
        def send(url,*args):
            calls.append(url)
            raise ProviderFailure("provider_unavailable")
        service=AssistedDiagnosis(self.providers,send,requests_per_minute=1)
        self.assertEqual(service.assist(self.baseline,"google")["reason"],"provider_unavailable")
        self.assertEqual(service.assist(self.baseline,"openai")["reason"],"rate_limited")
        self.assertEqual(len(calls),1)
        self.assertIn("googleapis.com",calls[0])
        self.assertEqual(AssistedDiagnosis({},send).assist(self.baseline,"anthropic")["reason"],"not_configured")

    def test_no_failure_and_incomplete_response(self):
        calls=[]
        service=AssistedDiagnosis(self.providers,lambda *args:calls.append(args))
        for baseline in (diagnose([]),diagnose(list(build_trace("done",failures=(None,),terminal="completed")))):
            self.assertEqual(service.assist(baseline,"openai")["reason"],"no_failure_evidence")
        self.assertEqual(calls,[])
        for name,p in self.providers.items():
            service=AssistedDiagnosis({name:p},lambda *_:{"error":"private raw response"})
            self.assertEqual(service.assist(self.baseline,name)["reason"],"invalid_response")

    def test_transport_fixed_and_non_redirecting(self):
        from recoverai.ai_providers import transport,NoRedirect
        from urllib.error import HTTPError
        from unittest.mock import Mock
        opener=Mock()
        opener.open.side_effect=HTTPError("https://api.openai.com/v1/responses",302,"redirect",{},None)
        with patch("recoverai.ai_providers.build_opener",return_value=opener) as build:
            with self.assertRaises(ProviderFailure):
                transport("https://api.openai.com/v1/responses",{}, {})
            self.assertEqual(opener.open.call_count,1)
            self.assertTrue(any(isinstance(a,NoRedirect) for a in build.call_args.args))

    def test_retry_evidence_and_global_budget(self):
        baseline=diagnose(list(build_trace("repeat",failures=(("TIMEOUT","TimeoutError"),)*3)))
        service=AssistedDiagnosis(self.providers,lambda *_:response("google",
            '{"priorities":[{"id":"retry_policy","evidence":["e1"]}]}'),max_calls=1)
        self.assertEqual(service.assist(baseline,"google")["reason"],"invalid_response")
        self.assertEqual(service.assist(self.baseline,"openai")["reason"],"rate_limited")
        service=AssistedDiagnosis(self.providers,lambda *_:response("google",
            '{"priorities":[{"id":"retry_policy","evidence":["e1","e2","e3"]}]}'))
        result=service.assist(baseline,"google")
        self.assertEqual(result["status"],"assisted")
        self.assertEqual(result["priorities"][0]["evidence"],baseline["evidence"])

    def test_known_category_requires_matching_evidence(self):
        baseline=diagnose(list(build_trace("unknown-node",failures=(("UNKNOWN","UnhandledError"),))))
        service=AssistedDiagnosis(self.providers,lambda *_:response("google",VALID))
        self.assertEqual(service.assist(baseline,"google")["reason"],"invalid_response")
        service=AssistedDiagnosis(self.providers,lambda *_:response("google",
            '{"priorities":[{"id":"deadline","evidence":["e2"]}]}'))
        self.assertEqual(service.assist(baseline,"google")["status"],"assisted")