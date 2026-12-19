import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient

from credentials import Vault
from invoice_matcher import money, fmt, allocate, parse_request, preview, subset
from main import create_app
from trm_browser import classify, invoice_evidence

BASE=dict(supplier="TEST",reference="Example Pmt",date="2026-12-19",currency="GBP",bankDebit="100.00",charges="0",bankDescription="Test payment",paymentPaste="FOLDER\tTOTAL COST\nTL123456\t100.00")
def snapshot(amounts=(4000,6000,8000),signature="verified-rows"):
    return dict(supplier="TEST",branch="",signature=signature,rows=[dict(id=str(i),folder="123456",amount=a,service="Transport") for i,a in enumerate(amounts)])

class EngineTests(unittest.TestCase):
    def test_pennies(self):
        self.assertEqual(money("SAR 3,610.00"),361000)
        self.assertEqual(money("£ 100.01"),10001)
        self.assertEqual(money("-0.76",True),-76)
        self.assertEqual(fmt(-76),"-0.76")
        for value in ("1.234","NaN","1,00","-10"):
            with self.assertRaises(ValueError): money(value)
    def test_gbp(self):
        p=parse_request(BASE)
        self.assertEqual(p["folders"],[dict(folder="123456",source=10000,target=10000)])
        self.assertEqual(p["bankTotal"],10000)
    def test_gbp_charges(self):
        p=parse_request(dict(BASE,charges="2.00",chargesDescription="Fee"))
        self.assertEqual((p["target"],p["bankTotal"]),(10000,10200))
        with self.assertRaises(ValueError): parse_request(dict(BASE,bankDebit="99.00"))
    def test_sar(self):
        p=parse_request(dict(BASE,currency="SAR",bankDebit="758.00",charges="2.00",chargesDescription="Bank fee",paymentPaste="FOLDER\tTOTAL COST\nTL123467\tSAR 480.00\nTL123938\tSAR 570.00\nTL123496\tSAR 710.00\nTL120031\tSAR 800.00\nTL123467\tSAR 480.00\nTL123938\tSAR 570.00",reviewRepeatedRows=True))
        self.assertEqual((p["sourceTotal"],p["target"]),(361000,76000))
        self.assertEqual(sum(f["target"] for f in p["folders"]),76000)
        self.assertEqual(len(p["folders"]),4)
    def test_rounded_allocation(self):
        self.assertEqual(allocate([1,1,1],100),[34,33,33])
    def test_exact_combinations(self):
        p=preview(parse_request(BASE),snapshot())
        self.assertTrue(p["exact"])
        self.assertEqual(p["ids"],["0","1"])
    def test_refunds(self):
        vals=[3696,6522,1522,-43,-76,-18]
        r,opts=subset([dict(id=str(i),amount=x) for i,x in enumerate(vals)],11603)
        self.assertEqual(r,"matched")
        self.assertEqual(len(opts[0]),6)
    def test_ambiguity(self):
        self.assertFalse(preview(parse_request(BASE),snapshot((10000,4000,6000)))["exact"])
    def test_unmatched(self):
        self.assertEqual(preview(parse_request(BASE),snapshot((9999,)))["folders"][0]["status"],"unmatched")
    def test_complexity_bound(self):
        self.assertEqual(subset([dict(id=str(i),amount=100) for i in range(121)],100)[0],"complex")
    def test_repeat_review(self):
        raw="FOLDER\tTOTAL COST\n123456\t50\n123456\t50"
        with self.assertRaises(ValueError): parse_request(dict(BASE,paymentPaste=raw))
        self.assertEqual(parse_request(dict(BASE,paymentPaste=raw,reviewRepeatedRows=True))["target"],10000)
    def test_mixed_rejected(self):
        with self.assertRaises(ValueError): parse_request(dict(BASE,paymentPaste="FOLDER\tTOTAL COST\n123456\tGBP 50\n123457\tSAR 50"))
    def test_multiple_chunks_rejected(self):
        with self.assertRaises(ValueError): parse_request(dict(BASE,paymentPaste=BASE["paymentPaste"]+"\n"+BASE["paymentPaste"]))
    def test_supplier_and_duplicate_closing(self):
        r=parse_request(BASE)
        with self.assertRaises(ValueError): preview(r,dict(snapshot(),supplier="OTHER"))
        s=snapshot()
        s["rows"].append(s["rows"][0])
        with self.assertRaises(ValueError): preview(r,s)
    def test_split_currency_cell(self):
        p=parse_request(dict(BASE,currency="SAR",bankDebit="100.00",paymentPaste="Example Payment\t\t\nFOLDER\tTOTAL COST\t\tGBP\nTL123456\tSAR\t480.00\t101.05"))
        self.assertEqual(p["sourceTotal"],48000)
    def test_url_verify(self):
        self.assertEqual(classify("https://travelresourcemanager.com/purchase-order?supplier_id=382"),"purchase")
        self.assertEqual(classify("https://travelresourcemanager.com/login"),"login")
        self.assertEqual(classify("https://travelresourcemanager.com.evil.example/purchase-order"),"other")
        self.assertEqual(classify("https://travelresourcemanager.com:999/purchase-order"),"other")
    def test_invoice_confirmation(self):
        self.assertEqual(invoice_evidence("previous","Trade invoice created successfully\nInvoice Number: TI-123"),"TI-123")
        self.assertIsNone(invoice_evidence("same","same"))

class VaultTests(unittest.TestCase):
    def test_save_update_delete(self):
        with tempfile.TemporaryDirectory() as d:
            v=Vault(d)
            self.assertFalse(v.saved())
            v.save(dict(username="sample-user",password="sample-password",passphrase="sample passphrase",confirmPassphrase="sample passphrase"))
            self.assertNotIn("sample-password",v.path.read_text())
            self.assertEqual(v.unlock("sample passphrase")["password"],"sample-password")
            with self.assertRaises(ValueError): v.unlock("incorrect phrase")
            v.save(dict(password="updated-password",passphrase="sample passphrase",newPassphrase="second passphrase",confirmPassphrase="second passphrase"))
            self.assertEqual(v.unlock("second passphrase")["password"],"updated-password")
            v.delete()
            self.assertFalse(v.saved())

class MockBrowser:
    def __init__(self):
        self.data=snapshot()
        self.result=None
        self.creates=0
    async def status(self):
        return dict(browserRunning=False,trmState="browser_closed",connected=False)
    async def scan(self,r,mode):
        return self.data
    async def prepare(self,r,p):
        self.result=dict(total=p["total"],reference=r["reference"],date=r["date"],count=len(p["ids"]))
        return self.result
    async def verify(self):
        return self.result
    async def create(self):
        self.creates+=1
        return dict(status="created",invoice="TEST-123")
    async def close(self): pass

class APITests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.browser=MockBrowser()
        self.token="test-token"
    def tearDown(self):
        self.tmp.cleanup()
    def client(self,posting=False):
        return TestClient(create_app(self.tmp.name,self.browser,self.token,posting_enabled=posting),base_url="http://127.0.0.1:8787",headers={"Authorization":"Bearer "+self.token})
    def test_dashboard_and_auth(self):
        with self.client() as c:
            r=c.get("/")
            self.assertEqual(r.status_code,200)
            self.assertIn("test-token",r.text)
            self.assertEqual(c.get("/app.js").status_code,200)
            self.assertEqual(c.get("/api/status",headers={"Authorization":""}).status_code,401)
            self.assertEqual(c.get("/api/status",headers={"Origin":"https://elsewhere.example"}).status_code,403)
            self.assertEqual(c.get("/api/status",headers={"Host":"elsewhere.example"}).status_code,403)
    def test_offline_example(self):
        with self.client() as c:
            p=c.post("/api/offline-example",json={}).json()
            self.assertTrue(p["exact"])
            self.assertEqual(p["total"],10000)
            self.assertEqual([r["amount"] for r in p["folders"][0]["closings"]],[4000,6000])
    def test_validate_scan_prepare(self):
        with self.client() as c:
            self.assertEqual(c.post("/api/validate",json=BASE).json()["target"],10000)
            p=c.post("/api/scan",json=BASE).json()
            self.assertTrue(p["exact"])
            self.assertTrue(c.post("/api/prepare",json={"previewId":p["previewId"]}).json()["prepared"])
            self.assertEqual(c.post("/api/create",json={}).status_code,403)
            self.assertEqual(self.browser.creates,0)
    def test_changed_snapshot_blocks(self):
        with self.client() as c:
            p=c.post("/api/scan",json=BASE).json()
            self.browser.data=snapshot(signature="changed")
            self.assertEqual(c.post("/api/prepare",json={"previewId":p["previewId"]}).status_code,409)
    def test_ambiguous_blocks_preparation(self):
        with self.client() as c:
            self.browser.data=snapshot((4000,6000,10000))
            p=c.post("/api/scan",json=BASE).json()
            self.assertFalse(p["exact"])
            self.assertEqual(c.post("/api/prepare",json={"previewId":p["previewId"]}).status_code,400)
    def test_simulated_post_duplicate_attempt_blocked(self):
        with self.client(True) as c:
            p=c.post("/api/scan",json=BASE).json()
            pid=p["previewId"]
            c.post("/api/prepare",json={"previewId":pid})
            self.assertEqual(c.post("/api/create",json=dict(previewId=pid,confirmReference="wrong",confirmTotal="100.00")).status_code,400)
            result=c.post("/api/create",json=dict(previewId=pid,confirmReference=BASE["reference"],confirmTotal="100.00")).json()
            self.assertEqual(result["status"],"created")
            p=c.post("/api/scan",json=BASE).json()
            c.post("/api/prepare",json={"previewId":p["previewId"]})
            retried=c.post("/api/create",json=dict(previewId=p["previewId"],confirmReference=BASE["reference"],confirmTotal="100.00"))
            self.assertEqual(retried.status_code,409)
            self.assertEqual(self.browser.creates,1)

if __name__=="__main__":
    unittest.main()
