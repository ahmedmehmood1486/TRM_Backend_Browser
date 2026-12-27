import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from closing_live import matches_save,matches_close,verify_new_record,NetworkGuard,process_live,RECORDS,FIND_SERVICE,SELECT_DIALOG
from closing_live import posted_pairs,valid_url

URL="https://travelresourcemanager.com/119108/manage-booking"
AJAX="https://travelresourcemanager.com/ajax.php"
class Req:
    def __init__(self,pairs,url=URL):
        self.url=url;self.method="POST";self.headers={"content-type":"application/x-www-form-urlencoded"}
        self.post_data_buffer=urlencode(pairs).encode();self.frame=type("Frame",(),{"url":URL})()
class TestMutationGuard(unittest.TestCase):
    def test_save_exact_body(self):
        fields=[("o[description][]","REF001"),("o[amount][]","52.45"),("folderData","")]
        s={"action":URL,"forms":[fields,fields[:-1]]}
        self.assertTrue(matches_save(Req(fields),"119108",s))
        self.assertFalse(matches_save(Req(fields+[("extra","wrong")]),"119108",s))
        self.assertFalse(matches_save(Req(fields,AJAX),"119108",s))
        self.assertFalse(matches_save(Req(fields,URL.replace("119108","119109")),"119108",s))
    def test_close_only_authorized_row(self):
        selected={"checkbox_name":"others[123]","checkbox_value":"1","date_value":"2026-12-27","other_checkbox_names":["others[456]","visa[123]"]}
        pairs=[("h","close"),("closing_date","2026-12-27"),("others[123]","1"),("folder","119108")]
        self.assertTrue(matches_close(Req(pairs,AJAX),"119108",selected))
        self.assertFalse(matches_close(Req(pairs+[("others[456]","1")],AJAX),"119108",selected))
        self.assertFalse(matches_close(Req(pairs+[("visa[123]","1")],AJAX),"119108",selected))
        self.assertFalse(matches_close(Req(pairs+[("closing_date","2026-12-26")],AJAX),"119108",selected))
        self.assertFalse(matches_close(Req(pairs+[("unknown","x")],AJAX),"119108",selected))
    def test_record_exact_evidence(self):
        p={"buying":"52.45","selling":"52.45","commission":"0.00","closing_date":"2026-12-27"}
        r=dict(record_number="REC-123",date="Sun Dec 27, 2026",buying="52.45",selling="52.45",commission="0.00")
        self.assertEqual(verify_new_record([], [r],p),"REC-123")
        self.assertIsNone(verify_new_record([], [dict(r,buying="52.46")],p))
        self.assertIsNone(verify_new_record([], [dict(r,date="2026-12-26")],p))
        self.assertIsNone(verify_new_record([], [r,dict(r,record_number="REC-124")],p))
        self.assertIsNone(verify_new_record([r], [],p))
    def test_reject_wrong_host(self):
        self.assertFalse(valid_url("https://travelresourcemanager.com.evil.example/119108/manage-booking","119108"))
        self.assertFalse(valid_url("https://travelresourcemanager.com/119109/manage-booking","119108"))
    def test_multipart(self):
        r=Req([]);r.headers["content-type"]="multipart/form-data; boundary=abc"
        r.post_data_buffer=b'--abc\r\nContent-Disposition: form-data; name="field"\r\n\r\nvalue\r\n--abc--\r\n'
        self.assertEqual(posted_pairs(r),[("field","value")])
class Response:
    status=200;headers={}
    async def dispose(self):pass
class Route:
    def __init__(self,r):self.request=r;self.fetched=0;self.aborted=False
    async def fetch(self,**kw):self.fetched+=1;return Response()
    async def fulfill(self,**kw):pass
    async def abort(self):self.aborted=True
class TestSinglePost(unittest.IsolatedAsyncioTestCase):
    async def test_one_post(self):
        g=NetworkGuard("119108");fields=[("o[description][]","REF001")]
        g.arm("save",{"action":URL,"forms":[fields]})
        a=Route(Req(fields));await g.route(a)
        self.assertEqual(a.fetched,1);self.assertTrue(g.accepted)
        b=Route(Req(fields));await g.route(b)
        self.assertEqual(b.fetched,0);self.assertTrue(b.aborted)
    async def test_offline(self):
        g=NetworkGuard("119108");g.phase="offline";a=Route(Req([("x","1")]))
        await g.route(a);self.assertTrue(a.aborted);self.assertEqual(a.fetched,0)

from closing_live import DATE,SUBMIT,TRIGGER
PLAN={"base_currency":"GBP","buying":"52.45","selling":"52.45","commission":"0.00","loss_approval_required":False}
APPROVED=dict(PLAN,target="52.45",net_existing="0.00",available_balance="100.00",salesperson="TEST",closing_date="2026-12-27")
JOB={"id":"job","lease_id":"lease","supplier":"BING","plan":APPROVED,"row":{"folder":"119108","supplier_invoice":"REAL-001"}}
RAW={"booked_by":"TEST","sections":{"others":{"matched_unlocked":1}}}
class Queue:
    def __init__(self):self.events=[]
    async def call(self,name,**kw):
        if name.endswith("_stage"):
            self.events.append(kw["p_stage"])
            return {"ok":True,"status":kw["p_stage"]}
        if name.endswith("_finish"):
            self.events.append(kw["p_status"])
            return {"job_id":kw["p_job_id"],"status":kw["p_status"]}
        raise AssertionError(name)
class Context:
    service_workers=[]
    def __init__(self,fail=""):self.page=Page(self,fail);self.offline=False
    async def new_page(self):return self.page
    async def set_offline(self,v):self.offline=v
    async def close(self):self.page.closed=True
class Browser:
    def __init__(self,fail=""):self.context=Context(fail)
class Locator:
    def __init__(self,p,s):self.p=p;self.s=s
    async def count(self):return 0 if self.s in (DATE,SUBMIT) else 1
    async def is_enabled(self):return True
    async def wait_for(self,**kw):pass
    async def click(self,**kw):
        p=self.p
        if self.s.startswith("button#submitHandle"):
            assert not p.ctx.offline and p.guard.phase=="save"
            if p.fail!="save":p.guard.accepted=True;p.guard.response_status=200
        elif self.s==SUBMIT:
            assert not p.ctx.offline and p.guard.phase=="close"
            if p.fail!="close":p.guard.accepted=True;p.guard.response_status=200;p.closed_record=True
        elif self.s==TRIGGER+":visible":
            assert p.ctx.offline
        else:raise AssertionError(self.s)
class Page:
    def __init__(self,ctx,fail):
        self.ctx=ctx;self.context=ctx;self.closed=False;self.closed_record=False;self.fail=fail
    async def route(self,_,fn):self.guard=fn.__self__
    def locator(self,s):return Locator(self,s)
    async def evaluate(self,s,req=None):
        if s==RECORDS:return [dict(record_number="REC-123",date="2026-12-27",buying="52.45",selling="52.45",commission="0.00")] if self.closed_record else []
        if s==FIND_SERVICE:return dict(PLAN,key="123")
        if s==SELECT_DIALOG:return dict(PLAN,checkbox_name="others[123]",checkbox_value="1",other_checkbox_names=[],date_value="2026-12-27")
        raise AssertionError("Unexpected evaluate")
    async def close(self,**_):self.closed=True
    def is_closed(self):return self.closed
async def nosleep(_):pass
class TestLiveFlow(unittest.IsolatedAsyncioTestCase):
    async def run_case(self,fail="",drift=False):
        q=Queue();b=Browser(fail)
        r={"details":{"target_in_base":"52.45","verified_net_buying":"0.00","available_balance_observed":"100.00"}}
        after={"details":dict(r["details"],verified_net_buying="52.45")}
        with patch("closing_live.asyncio.sleep",nosleep),patch("closing_live.fresh",return_value=RAW),patch("closing_live.others_preview_plan",return_value=(None if drift else PLAN)),patch("closing_live.result_for",side_effect=[r,r,after]),patch("closing_live.populate_draft",return_value={"action":URL,"forms":[]}):
            status=await process_live(q,JOB,b)
        self.assertTrue(b.context.page.closed)
        return status,q.events
    async def test_success(self):
        self.assertEqual(await self.run_case(),("created",["saving","saved","closing","created"]))
    async def test_save_uncertain(self):
        self.assertEqual(await self.run_case("save"),("unknown",["saving","unknown"]))
    async def test_close_uncertain(self):
        self.assertEqual(await self.run_case("close"),("unknown",["saving","saved","closing","unknown"]))
    async def test_drift_no_mutation(self):
        self.assertEqual(await self.run_case(drift=True),("needs_review",["needs_review"]))

if __name__=="__main__":unittest.main()
