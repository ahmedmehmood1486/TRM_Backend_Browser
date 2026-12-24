import unittest
from closing_scan import credit_history_details, result_for

def history(rows):
    return dict(status="history_parsed", heading_found=True, table_found=True,
                table_count=1, visible_records=len(rows), structural_issues=0,
                rows=rows)
def refund(buying, supplier=True, reference=True, locked=True):
    return dict(buying=buying,supplier_match=supplier,reference_match=reference,locked=locked)

class CreditHistoryTests(unittest.TestCase):
    def test_other_supplier_no_matching_refund(self):
        d, ok=credit_history_details({"credit_history":history([refund("100.87",False,False)])})
        self.assertTrue(ok)
        self.assertEqual(d["observed_matched_credit_buying"],"0.00")
    def test_exact_refund(self):
        d, ok=credit_history_details({"credit_history":history([refund("30.00")])})
        self.assertTrue(ok)
        self.assertEqual(d["observed_matched_credit_buying"],"30.00")
    def test_unlinked_hotel_refund(self):
        d, ok=credit_history_details({"credit_history":history([refund("100.87",True,False)])})
        self.assertFalse(ok)
        self.assertEqual(d["status"],"same_supplier_reference_unresolved")
        self.assertEqual(d["observed_unresolved_credit_buying"],"100.87")
    def test_negative_or_unlocked(self):
        for rec in (refund("-30"),refund("30",locked=False),refund("x")):
            self.assertFalse(credit_history_details({"credit_history":history([rec])})[1])
    def test_missing_history(self):
        self.assertFalse(credit_history_details({})[1])
    def test_net(self):
        row=dict(id="r",source_amount="100",source_currency="GBP")
        raw=dict(verified=True,prefix="TL",booked_by="TEST",available_balance="70",
                 credit_history=history([refund("30")]),
                 sections={"tickets":{"locked":1,"unlocked":0,"matched_locked":["100"],
                                      "matched_unlocked":0,"ambiguous":False}})
        d=result_for(row,raw)["details"]
        self.assertTrue(d["historical_credit_notes_verified"])
        self.assertEqual(d["verified_net_buying"],"70.00")
        raw["sections"]["tickets"]["matched_locked"]=["100","-30"]
        self.assertIsNone(result_for(row,raw)["details"]["verified_net_buying"])
        raw["sections"]["tickets"]["matched_locked"]=["100"]
        self.assertIsNone(result_for(row,raw,True)["details"]["verified_net_buying"])

class AbsentHistoryTests(unittest.TestCase):
    def evidence(self):
        return {"status":"history_absence_confirmed","heading_found":False,
                "table_found":False,"table_count":0,"visible_records":0,
                "structural_issues":0,"rows":[],"absence_evidence":{
                    "page_complete":True,"closing_information_count":1,
                    "history_tables_any_visibility":0,"history_headings_any_visibility":0,
                    "loading_indicator_visible":False}}
    def test_absence_confirmed(self):
        d, verified = credit_history_details({"credit_history":self.evidence()})
        self.assertTrue(verified)
        self.assertEqual(d["status"],"history_verified")
        self.assertEqual(d["verification_basis"],"section_absent_on_complete_booking")
        self.assertEqual(d["observed_matched_credit_buying"],"0.00")
    def test_incomplete_absence_rejected(self):
        for field,value in [("page_complete",False),("closing_information_count",0),
                            ("history_tables_any_visibility",1),
                            ("history_headings_any_visibility",1),("loading_indicator_visible",True)]:
            h=self.evidence()
            h["absence_evidence"][field]=value
            self.assertFalse(credit_history_details({"credit_history":h})[1])
    def test_no_blanket_assumption(self):
        self.assertFalse(credit_history_details({"credit_history":{"status":"section_not_found"}})[1])
    def test_absence_net(self):
        row=dict(id="r",source_amount="54.60",source_currency="GBP")
        raw=dict(verified=True,prefix="TL",booked_by="TEST",available_balance="75",
                 credit_history=self.evidence(),
                 sections={"hotel":{"locked":1,"unlocked":0,"matched_locked":[],
                                    "matched_unlocked":0,"ambiguous":False}})
        d=result_for(row,raw)["details"]
        self.assertEqual(d["verified_net_buying"],"0.00")
        self.assertTrue(d["historical_credit_notes_verified"])
