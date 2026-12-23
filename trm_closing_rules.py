"""Read-only calculation rules for SPMS TRM Closings.

No browser, database, network or financial posting actions are performed.
The adapter must supply verified, non-reused locked amounts and folder balance.
All amounts use the folder's base currency once converted.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import date
import re

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
BASE_CURRENCIES = {"TL": "GBP", "BT": "GBP", "CA": "CAD", "ML": "USD"}
APPROVERS = (
    "Mohsin Nawab", "Mohammad Imran", "Rehan Anwar", "Sadia Noor",
    "Faisal Gillani", "Haroon Ali", "Imran Chris", "Faisal Sheikh",
    "Hilmand Khan",
)
PAYMENT_SECTIONS = {
    "tickets": "Air Tickets",
    "aviate": "Air Tickets",
    "aviate ticket": "Air Tickets",
    "aviate tickets": "Air Tickets",
    "hotel": "Hotels",
    "transfers": "Transport",
    "transport": "Transport",
    "visa": "VISA",
    "visas": "VISA",
}
REFERENCE_FIELDS = {
    "Air Tickets": "Ticket No", "Hotels": "Status", "Transport": "Status",
    "VISA": "PAX*", "Others": "Description",
}


class NeedsReview(ValueError):
    """Missing or ambiguous data; do not post a closing."""


def decimal_value(value):
    if isinstance(value, bool) or value is None or isinstance(value, float):
        raise NeedsReview("Use an exact decimal amount, not a float or blank.")
    raw = str(value).strip()
    if not re.fullmatch(r"[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", raw):
        raise NeedsReview(f"Invalid numeric value: {raw!r}")
    try:
        result = Decimal(raw.replace(",", ""))
    except InvalidOperation as exc:
        raise NeedsReview("Invalid decimal") from exc
    if not result.is_finite():
        raise NeedsReview("Invalid decimal")
    return result


def money(value):
    result = decimal_value(value)
    if result != result.quantize(CENT):
        raise NeedsReview("Money must have at most two decimal places.")
    return result.quantize(CENT)


def normalized(value):
    return " ".join(str(value or "").split()).casefold()


def folder_base_currency(vendor_prefix):
    try:
        return BASE_CURRENCIES[str(vendor_prefix).strip().upper()]
    except KeyError as exc:
        raise NeedsReview("Unknown folder company/base currency.") from exc


def convert_to_base(amount, source_currency, vendor_prefix, rate=None):
    """Rate convention: 1 unit of folder base currency = rate units of source currency."""
    amount = money(amount)
    base = folder_base_currency(vendor_prefix)
    source = str(source_currency or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", source):
        raise NeedsReview("A source currency code is required.")
    if source == base:
        return amount
    if rate is None:
        raise NeedsReview(f"Enter the exchange rate: 1 {base} = ? {source}.")
    rate = decimal_value(rate)
    if rate <= 0:
        raise NeedsReview("Exchange rate must be positive.")
    return (amount / rate).quantize(CENT, rounding=ROUND_HALF_UP)


def section_for(payment_for):
    try:
        return PAYMENT_SECTIONS[normalized(payment_for)]
    except KeyError as exc:
        raise NeedsReview("Unknown PMT. FOR; select a valid service section.") from exc


@dataclass(frozen=True)
class ServiceRow:
    row_key: str
    section: str
    locked: bool
    populated: bool


@dataclass(frozen=True)
class Target:
    section: str
    row_key: str | None
    reference_field: str
    reference_value: str
    supplier: str


def choose_target(payment_for, supplier_invoice, supplier, rows):
    """Keep table order; choose first unlocked populated row, else a new Others row.

    The adapter must verify row identity, actual lock status, and whether replacing
    the supplier/reference is permitted before using a Target.
    """
    invoice, supplier = str(supplier_invoice or "").strip(), str(supplier or "").strip()
    if not invoice or not supplier:
        raise NeedsReview("Supplier invoice and exact TRM supplier are required.")
    section = section_for(payment_for)
    for row in rows:
        if row.section == section and not row.locked and row.populated:
            if not row.row_key:
                raise NeedsReview("Unlocked row lacks a stable identity.")
            return Target(section, row.row_key, REFERENCE_FIELDS[section], invoice, supplier)
    return Target("Others", None, REFERENCE_FIELDS["Others"], f"{invoice} / {supplier}", supplier)


@dataclass(frozen=True)
class SupplierPlan:
    action: str
    expected_base: Decimal
    attributed_locked_buying: Decimal
    buying: Decimal
    selling: Decimal
    commission: Decimal
    requires_approval: bool
    remarks_after_verified_post: str


def plan_supplier_payment(expected_base, attributed_locked_buying, available_balance=None):
    """Plan a single spreadsheet line only.

    The attributed existing locked amount must be supplied by a verified
    reconciliation adapter, which must never reuse one closure for two lines.
    """
    expected = money(expected_base)
    closed = money(attributed_locked_buying)
    delta = expected - closed
    if delta == ZERO:
        return SupplierPlan(
            "already_closed", expected, closed, ZERO, ZERO, ZERO,
            False, "Already Closed",
        )
    if delta < ZERO:
        # A zero-commission supplier credit note does not need loss approval.
        return SupplierPlan(
            "credit_note", expected, closed, delta, delta, ZERO,
            False, "Credit Note Closed",
        )
    if available_balance is None:
        raise NeedsReview("Verify the current available folder balance before planning.")
    available = money(available_balance)
    if available < ZERO:
        raise NeedsReview("Negative available balance requires manual review.")
    selling = min(delta, available)
    commission = selling - delta
    return SupplierPlan(
        "supplier_closing", expected, closed, delta, selling, commission,
        commission < ZERO, "Closed",
    )


@dataclass(frozen=True)
class CommissionPlan:
    action: str
    section: str
    description: str
    supplier: str
    quantity: int
    rate: Decimal
    payable: Decimal
    vat: Decimal
    commission: Decimal
    expected_selling: Decimal
    requires_approval: bool
    closing_date: date
    remarks_after_verified_post: str


def plan_commission(description, amount, closing_month, closing_date):
    kind = normalized(description)
    label = {"cancellation": "Cancellation", "loss adjustment": "Loss Adjustment"}.get(kind)
    if label is None:
        raise NeedsReview("Select Cancellation or Loss Adjustment.")
    amount = money(amount)
    if amount == ZERO:
        raise NeedsReview("Zero commission has no closing to create.")
    if not isinstance(closing_date, date) or closing_date.strftime("%Y-%m") != closing_month:
        raise NeedsReview("Closing date must be within the provided closing month.")
    return CommissionPlan(
        "commission_closing", "Others", label, "INHOUSE", 1, ZERO, ZERO, ZERO,
        amount, amount, amount < ZERO, closing_date, "Closed",
    )


CREDIT_NOTE_SECTION_CONTROLS = {
    "Air Tickets": "All Tickets",
    "Hotels": "Hotels",
    "Transport": "Transport",
    "VISA": "VISA",
    "Others": "Others",
}


@dataclass(frozen=True)
class CreditNotePlan:
    folder: str
    original_row_key: str
    section: str
    selected_section: str
    supplier_invoice: str
    supplier: str
    signed_credit: Decimal
    form_buying: Decimal
    form_selling: Decimal
    commission: Decimal
    closing_date: date
    requires_approval: bool = False

    @property
    def expected_path(self):
        return f"/{self.folder}/create-creditnote"


def plan_credit_note(
    *, folder, original_row_key, original_section, original_row_locked,
    supplier_invoice, supplier, signed_credit, closing_date, form_amount_sign="positive",
):
    """Plan the separate Manage Credit Note operation, never a normal edit.

    The adapter must supply a uniquely verified original locked row that
    matches the supplier and invoice. The user confirmed this TRM installation
    requires positive form amounts and posts negative ledger credits.
    """
    folder = str(folder).strip()
    if not re.fullmatch(r"[0-9]+", folder):
        raise NeedsReview("A verified numeric folder ID is required.")
    if not original_row_locked or not str(original_row_key or "").strip():
        raise NeedsReview("A uniquely identified original locked service row is required.")
    if original_section not in CREDIT_NOTE_SECTION_CONTROLS:
        raise NeedsReview("Unsupported credit-note service section.")
    supplier_invoice = str(supplier_invoice or "").strip()
    supplier = str(supplier or "").strip()
    if not supplier_invoice or not supplier:
        raise NeedsReview("A verified supplier invoice and supplier are required.")
    signed_credit = money(signed_credit)
    if signed_credit >= ZERO:
        raise NeedsReview("The ledger credit must be negative.")
    if form_amount_sign != "positive":
        raise NeedsReview("TRM Manage Credit Note requires positive form amounts.")
    if not isinstance(closing_date, date):
        raise NeedsReview("Choose the closing date.")
    form_amount = abs(signed_credit)
    return CreditNotePlan(
        folder, str(original_row_key), original_section,
        CREDIT_NOTE_SECTION_CONTROLS[original_section],
        supplier_invoice, supplier, signed_credit, form_amount, form_amount,
        ZERO, closing_date,
    )


def validate_credit_note_draft(
    plan, *, path, selected_sections, retained_service_rows,
    original_row_key, supplier_invoice, supplier, buying, selling,
    commission, total_buying, total_selling, total_commission, closing_date,
    passenger_records_unchanged,
):
    """Pure preflight. No DOM mutation, navigation, click or posting.
    Revalidate actual page, retained row, totals, and date
    immediately before Update Record. The live adapter must fetch these
    values from the current page and verify the unchanged passenger records.
    """
    checks = [
        (path.rstrip("/") == plan.expected_path, "Not on the dedicated credit-note page."),
        (list(selected_sections) == [plan.selected_section], "Exactly the intended section must be selected."),
        (retained_service_rows == 1, "Exactly one service row must remain."),
        (str(original_row_key) == plan.original_row_key, "The original service row changed."),
        (normalized(supplier_invoice) == normalized(plan.supplier_invoice), "Supplier invoice changed."),
        (normalized(supplier) == normalized(plan.supplier), "Supplier changed."),
        (closing_date == plan.closing_date, "Closing date changed."),
        (passenger_records_unchanged is True, "Passenger records must remain unchanged."),
        (money(buying) == plan.form_buying, "Draft buying amount differs."),
        (money(selling) == plan.form_selling, "Draft selling amount differs."),
        (money(commission) == ZERO, "Draft commission must be zero."),
        (money(total_buying) == plan.form_buying, "The credit-note total buying differs."),
        (money(total_selling) == plan.form_selling, "The credit-note total selling differs."),
        (money(total_commission) == ZERO, "Total commission must be zero."),
    ]
    for ok, message in checks:
        if not ok:
            raise NeedsReview(message)
    return True
