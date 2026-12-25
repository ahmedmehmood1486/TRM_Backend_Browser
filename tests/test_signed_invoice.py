import unittest
from invoice_matcher import parse_sheet, parse_request, preview, allocate
from worker import parse_spms

BASE = dict(version=1,source="SPMS",paymentId="12345678-1234-1234-1234-123456789012",
            company="TEST",vendor="TEST",supplier="TEST",reference="Signed payment test",
            currency="GBP",date="2026-12-26",branch="",requestedAmount=9500,
            bankDebit=9500,charges=0,bankDescription="Test payment",chargesDescription="",
            stripTL=True,lines=[dict(folder="123456",amount=10000),dict(folder="123456",amount=-500)])
def snapshot(values):
    return dict(supplier="TEST",branch="",signature="test",rows=[
        dict(id=str(i),folder=f,amount=a,service="Test") for i,(f,a) in enumerate(values)])

class SignedInvoiceTests(unittest.TestCase):
    def test_sign_csv(self):
        lines,cur,_=parse_sheet("FOLDER\tTOTAL COST\n123456\t£100.00\n123456\t-£5.00")
        self.assertEqual([r["amount"] for r in lines],[10000,-500])
        self.assertEqual(cur,"GBP")
    def test_sign_with_parentheses(self):
        lines,_,_=parse_sheet("FOLDER\tTOTAL COST\n123456\t(£5.00)")
        self.assertEqual(lines[0]["amount"],-500)
    def test_same_folder_net(self):
        plan=parse_spms(BASE)
        self.assertEqual(plan["folders"][0]["target"],9500)
        self.assertEqual(plan["folders"][0]["negativeTarget"],-500)
        self.assertTrue(preview(plan,snapshot([("123456",10000),("123456",-500)]))["exact"])
    def test_no_net_only_substitution(self):
        plan=parse_spms(BASE)
        self.assertFalse(preview(plan,snapshot([("123456",9500)]))["exact"])
    def test_other_folder_credit(self):
        plan=parse_spms(dict(BASE,lines=[dict(folder="123456",amount=10000),dict(folder="123457",amount=-500)]))
        self.assertEqual([f["target"] for f in plan["folders"]],[10000,-500])
        self.assertTrue(preview(plan,snapshot([("123456",10000),("123457",-500)]))["exact"])
    def test_zero_net_folder(self):
        plan=parse_spms(dict(BASE,lines=[dict(folder="123456",amount=500),dict(folder="123456",amount=-500),dict(folder="123457",amount=9500)]))
        self.assertEqual([f["target"] for f in plan["folders"]],[0,9500])
        self.assertTrue(preview(plan,snapshot([("123456",500),("123456",-500),("123457",9500)]))["exact"])
    def test_duplicate_credit_ambiguous(self):
        plan=parse_spms(BASE)
        self.assertFalse(preview(plan,snapshot([("123456",10000),("123456",-500),("123456",-500)]))["exact"])
    def test_fx_signed(self):
        plan=parse_spms(dict(BASE,currency="SAR",requestedAmount=9500,bankDebit=1900))
        self.assertEqual(plan["folders"][0]["positiveTarget"],2000)
        self.assertEqual(plan["folders"][0]["negativeTarget"],-100)
        self.assertEqual(plan["target"],1900)
    def test_rounding(self):
        self.assertEqual(allocate([101,-2,100],99),[50,-1,50])
        self.assertEqual(sum(allocate([101,-2,100],99)),99)
    def test_negative_net_rejected(self):
        with self.assertRaises(ValueError):
            parse_spms(dict(BASE,requestedAmount=-500,lines=[dict(folder="123456",amount=-500)]))
    def test_zero_row_rejected(self):
        with self.assertRaises(ValueError):
            parse_spms(dict(BASE,lines=[dict(folder="123456",amount=9500),dict(folder="123457",amount=0)]))
    def test_requested_net_must_equal(self):
        with self.assertRaises(ValueError):
            parse_spms(dict(BASE,requestedAmount=10000))
    def test_negative_fee_rejected(self):
        with self.assertRaises(ValueError):
            parse_spms(dict(BASE,charges=-500))

if __name__=="__main__": unittest.main()
