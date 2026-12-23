import unittest
from datetime import date
from decimal import Decimal
from trm_closing_rules import (
    NeedsReview, ServiceRow, choose_target, convert_to_base, folder_base_currency,
    plan_commission, plan_supplier_payment, section_for,
)


class ClosingRulesTests(unittest.TestCase):
    def test_already_closed(self):
        p = plan_supplier_payment("50", "50")
        self.assertEqual(p.action, "already_closed")
        self.assertEqual(p.remarks_after_verified_post, "Already Closed")

    def test_under_closed(self):
        p = plan_supplier_payment("50", "30", "100")
        self.assertEqual((p.buying, p.selling, p.commission), (20, 20, 0))
        self.assertFalse(p.requires_approval)

    def test_over_closed(self):
        p = plan_supplier_payment("50", "60")
        self.assertEqual((p.buying, p.selling, p.commission), (-10, -10, 0))
        self.assertFalse(p.requires_approval)

    def test_loss(self):
        p = plan_supplier_payment("50", "0", "30")
        self.assertEqual((p.buying, p.selling, p.commission), (50, 30, -20))
        self.assertTrue(p.requires_approval)

    def test_credit_request(self):
        p = plan_supplier_payment("-50", "0")
        self.assertEqual(p.buying, -50)
        self.assertFalse(p.requires_approval)

    def test_zero_available(self):
        p = plan_supplier_payment("50", "0", "0")
        self.assertEqual((p.selling, p.commission), (0, -50))

    def test_negative_available_review(self):
        with self.assertRaises(NeedsReview):
            plan_supplier_payment("50", "0", "-10")

    def test_missing_balance_review(self):
        with self.assertRaises(NeedsReview):
            plan_supplier_payment("50", "30")

    def test_currency(self):
        self.assertEqual(folder_base_currency("TL"), "GBP")
        self.assertEqual(folder_base_currency("BT"), "GBP")
        self.assertEqual(folder_base_currency("CA"), "CAD")
        self.assertEqual(folder_base_currency("ML"), "USD")
        self.assertEqual(convert_to_base("375", "SAR", "TL", "4.60"), Decimal("81.52"))
        self.assertEqual(convert_to_base("-375", "SAR", "TL", "4.60"), Decimal("-81.52"))
        self.assertEqual(convert_to_base("50", "CAD", "CA"), Decimal("50.00"))

    def test_missing_rate_and_unknown_prefix(self):
        with self.assertRaises(NeedsReview):
            convert_to_base("375", "SAR", "TL")
        with self.assertRaises(NeedsReview):
            folder_base_currency("XYZ")

    def test_first_unlocked_populated(self):
        rows = [
            ServiceRow("a", "Transport", True, True),
            ServiceRow("b", "Transport", False, False),
            ServiceRow("c", "Transport", False, True),
            ServiceRow("d", "Transport", False, True),
        ]
        target = choose_target("Transfers", "INV 1448", "AL TAIF", rows)
        self.assertEqual(target.row_key, "c")
        self.assertEqual(target.reference_field, "Status")
        self.assertEqual(target.reference_value, "INV 1448")

    def test_routing_and_fallback(self):
        self.assertEqual(section_for("Aviate Tickets"), "Air Tickets")
        self.assertEqual(section_for("VISAs"), "VISA")
        t = choose_target("Hotel", "ABC", "Supplier A", [])
        self.assertEqual((t.section, t.row_key, t.reference_value),
                         ("Others", None, "ABC / Supplier A"))
        with self.assertRaises(NeedsReview):
            section_for("unknown")

    def test_commission(self):
        p = plan_commission("Cancellation", "913.84", "2026-12", date(2026,12,23))
        self.assertEqual(p.supplier, "INHOUSE")
        self.assertEqual((p.rate, p.payable, p.vat), (0, 0, 0))
        self.assertEqual(p.commission, Decimal("913.84"))
        self.assertFalse(p.requires_approval)
        n = plan_commission("Loss Adjustment", "-25", "2026-12", date(2026,12,23))
        self.assertTrue(n.requires_approval)

    def test_month_validation(self):
        with self.assertRaises(NeedsReview):
            plan_commission("Cancellation", "10", "2026-12", date(2027,1,1))


if __name__ == "__main__":
    unittest.main()
