import unittest
from datetime import date
from trm_closing_rules import NeedsReview, plan_credit_note, validate_credit_note_draft

D = date(2026, 12, 23)


def args(sign="positive"):
    return dict(folder="125029", original_row_key="row1", original_section="Others",
                original_row_locked=True, supplier_invoice="ABC", supplier="SUPPLIER A",
                signed_credit="-250", closing_date=D, form_amount_sign=sign)


def draft(plan):
    return dict(path="/125029/create-creditnote", selected_sections=["Others"],
                retained_service_rows=1, original_row_key="row1", supplier_invoice="ABC",
                supplier="SUPPLIER A", buying=plan.form_buying, selling=plan.form_selling,
                commission="0", total_buying=plan.form_buying, total_selling=plan.form_selling,
                total_commission="0", closing_date=D,
                passenger_records_unchanged=True)


class CreditNoteTests(unittest.TestCase):
    def test_positive_form(self):
        plan = plan_credit_note(**args())
        self.assertEqual(plan.signed_credit, -250)
        self.assertEqual(plan.form_buying, 250)
        self.assertFalse(plan.requires_approval)
        self.assertTrue(validate_credit_note_draft(plan, **draft(plan)))

    def test_negative_form(self):
        with self.assertRaises(NeedsReview):
            plan_credit_note(**args("negative"))

    def test_sign_required(self):
        with self.assertRaises(NeedsReview):
            plan_credit_note(**args("unknown"))

    def test_original_lock_required(self):
        values = args()
        values["original_row_locked"] = False
        with self.assertRaises(NeedsReview):
            plan_credit_note(**values)

    def test_refuse_normal_booking_and_extra_rows(self):
        plan = plan_credit_note(**args())
        for key, value in [
            ("path", "/125029/manage-booking"),
            ("selected_sections", ["Others", "Hotels"]),
            ("retained_service_rows", 2),
            ("original_row_key", "row2"),
            ("supplier_invoice", "DIFFERENT"),
            ("supplier", "WRONG"),
            ("passenger_records_unchanged", False),
            ("total_buying", "251"),
            ("commission", "1"),
        ]:
            with self.subTest(key=key):
                values = draft(plan)
                values[key] = value
                with self.assertRaises(NeedsReview):
                    validate_credit_note_draft(plan, **values)


if __name__ == "__main__":
    unittest.main()
