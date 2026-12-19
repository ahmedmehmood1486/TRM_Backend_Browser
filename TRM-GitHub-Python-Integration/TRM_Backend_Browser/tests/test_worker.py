import unittest
from copy import deepcopy
from invoice_matcher import allocate,money,preview,subset
from worker import parse_spms,process,result_preview
from trm_browser import classify,invoice_evidence

PAYLOAD=dict(version=1,source="SPMS",paymentId="12345678-1234-1234-1234-123456789012",company="TEST",vendor="TEST",supplier="TEST",reference="Example payment",currency="GBP",date="2026-12-19",branch="",requestedAmount=10000,bankDebit=10000,charges=0,bankDescription="Test payment",chargesDescription="",stripTL=True,lines=[dict(folder="TL123456",amount=10000)])
def snap(values=(4000,6000,8000),signature="fresh-table"):
    return dict(supplier="TEST",branch="",signature=signature,rows=[dict(folder="123456",amount=v,id=str(i),service="Transport") for i,v in enumerate(values)])
def job(phase="scan",approved=None):
    return dict(id="test",lease_id="lease",phase=phase,request=deepcopy(PAYLOAD),preview=approved)

class QueueMock:
    def __init__(self,events):
        self.events=events
        self.result=None
    async def begin(self,j):
        self.events.append("intent")
        return dict(ok=True)
    async def finish(self,j,status,message,data=None,invoice=None):
        self.events.append(status)
        self.result=(status,data,invoice)
class BrowserMock:
    def __init__(self,events,snapshot=None,outcome=None):
        self.events=events
        self.snapshot=snapshot or snap()
        self.outcome=outcome or dict(status="created",invoice="TI-123")
        self.prepared=None
    async def scan(self,r,mode):
        self.events.append("scan")
        return self.snapshot
    async def prepare(self,r,p):
        self.events.append("prepare")
        self.prepared=dict(total=p["total"],reference=r["reference"],date=r["date"])
        return self.prepared
    async def verify(self):
        self.events.append("verify")
        return self.prepared
    async def create(self):
        self.events.append("create")
        return self.outcome

class MatchingTests(unittest.TestCase):
    def test_minor_units(self):
        r=parse_spms(PAYLOAD)
        self.assertEqual(r["sourceTotal"],10000)
        self.assertEqual(r["folders"][0]["folder"],"123456")
    def test_gbp_charges(self):
        r=parse_spms(dict(PAYLOAD,charges=200,chargesDescription="Fee"))
        self.assertEqual((r["bankTotal"],r["target"]),(10200,10000))
    def test_foreign_with_charges(self):
        r=parse_spms(dict(PAYLOAD,currency="SAR",requestedAmount=361000,bankDebit=75800,charges=200,chargesDescription="Fee",lines=[dict(folder="123",amount=48000),dict(folder="124",amount=313000)]))
        self.assertEqual((r["sourceTotal"],r["target"]),(361000,76000))
        self.assertEqual(sum(f["target"] for f in r["folders"]),76000)
    def test_idr(self):
        r=parse_spms(dict(PAYLOAD,currency="IDR",requestedAmount=100000,lines=[dict(folder="123",amount=100000)]))
        self.assertEqual(r["target"],10000)
    def test_source_mismatch(self):
        with self.assertRaises(ValueError): parse_spms(dict(PAYLOAD,requestedAmount=9999))
    def test_invalid_minor(self):
        for v in (10000.0,-1,True):
            with self.assertRaises(ValueError): parse_spms(dict(PAYLOAD,bankDebit=v))
    def test_rounding(self):
        self.assertEqual(allocate([1,1,1],100),[34,33,33])
    def test_exact(self):
        p=preview(parse_spms(PAYLOAD),snap())
        self.assertTrue(p["exact"])
        self.assertEqual(p["ids"],["0","1"])
    def test_refund(self):
        self.assertEqual(subset([dict(id="a",amount=10500),dict(id="b",amount=-500)],10000)[0],"matched")
    def test_ambiguity(self):
        self.assertFalse(preview(parse_spms(PAYLOAD),snap((10000,4000,6000)))["exact"])
    def test_complex(self):
        self.assertEqual(subset([dict(id=str(i),amount=1) for i in range(121)],1)[0],"complex")
    def test_mismatched_supplier(self):
        with self.assertRaises(ValueError): preview(parse_spms(PAYLOAD),dict(snap(),supplier="OTHER"))
    def test_duplicate_ids(self):
        s=snap()
        s["rows"].append(s["rows"][0])
        with self.assertRaises(ValueError): preview(parse_spms(PAYLOAD),s)
    def test_trm_url(self):
        self.assertEqual(classify("https://travelresourcemanager.com/purchase-order"),"purchase")
        self.assertEqual(classify("https://travelresourcemanager.com.evil.example/purchase-order"),"other")
        self.assertEqual(classify("http://travelresourcemanager.com/purchase-order"),"other")
    def test_invoice_evidence(self):
        self.assertEqual(invoice_evidence("before","Trade invoice created successfully\nInvoice Number: TI-123"),"TI-123")
        self.assertIsNone(invoice_evidence("same","same"))

class WorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_scan_only(self):
        e=[];q=QueueMock(e);b=BrowserMock(e)
        self.assertEqual(await process(q,job(),b,False,{}),"awaiting_approval")
        self.assertEqual(e,["scan","awaiting_approval"])
        self.assertTrue(q.result[1]["exact"])
    async def test_ambiguous(self):
        e=[];q=QueueMock(e)
        self.assertEqual(await process(q,job(),BrowserMock(e,snap((10000,4000,6000))),False,{}),"needs_review")
        self.assertNotIn("create",e)
    async def test_post_disabled(self):
        e=[];q=QueueMock(e)
        p=result_preview(preview(parse_spms(PAYLOAD),snap()))
        self.assertEqual(await process(q,job("post",p),BrowserMock(e),False,{}),"needs_review")
        self.assertNotIn("intent",e)
    async def test_changed_preview(self):
        e=[];q=QueueMock(e)
        p=result_preview(preview(parse_spms(PAYLOAD),snap()))
        self.assertEqual(await process(q,job("post",p),BrowserMock(e,snap(signature="changed")),True,{}),"needs_review")
        self.assertNotIn("create",e)
    async def test_verified_post(self):
        e=[];q=QueueMock(e)
        p=result_preview(preview(parse_spms(PAYLOAD),snap()))
        self.assertEqual(await process(q,job("post",p),BrowserMock(e),True,{}),"created")
        self.assertEqual(e,["scan","prepare","verify","intent","create","created"])
        self.assertEqual(q.result[2],"TI-123")
    async def test_unknown_no_retry(self):
        e=[];q=QueueMock(e)
        p=result_preview(preview(parse_spms(PAYLOAD),snap()))
        self.assertEqual(await process(q,job("post",p),BrowserMock(e,outcome=dict(status="unknown")),True,{}),"unknown")
        self.assertEqual(e.count("create"),1)
    async def test_prepare_mismatch(self):
        class Bad(BrowserMock):
            async def prepare(self,r,p): return dict(total=9999,reference=r["reference"],date=r["date"])
        e=[];q=QueueMock(e)
        p=result_preview(preview(parse_spms(PAYLOAD),snap()))
        self.assertEqual(await process(q,job("post",p),Bad(e),True,{}),"needs_review")
        self.assertNotIn("intent",e)

if __name__=="__main__": unittest.main()
