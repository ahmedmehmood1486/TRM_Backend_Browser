"""
Payment parsing and deterministic, exact minor-unit matching.

Supports positive and negative payment rows,
supplier refunds, credit notes and signed currency conversion.
"""

import csv
import hashlib
import io
import json
import re
from datetime import date


CURRENCIES = (
    "GBP SAR USD EUR AED PKR CAD AUD QAR OMR "
    "KWD BHD CHF JPY INR TRY THB IDR"
).split()

CUR = "|".join(CURRENCIES)

MAX_AMOUNT = 100_000_000_000

FOLDERS = {
    "FOLDER",
    "FOLDER #",
    "FOLDER NO",
    "FOLDER NUMBER",
    "PROFILE #",
    "PROFILE",
    "PROFILE NO",
    "PROFILE NUMBER"
}

COSTS = {
    "TOTAL COST",
    "TOTAL AMOUNT",
    "AMOUNT",
    "COST"
}


# ======================================================
# BASIC HELPERS
# ======================================================

def tidy(v):

    return str(
        v if v is not None else ""
    ).replace("\u00a0", " ").strip()


def norm(v):

    return " ".join(
        tidy(v).upper().split()
    )


# ======================================================
# MONEY PARSING
# ======================================================

def money(v, allow_negative=False, blank=False):

    s = tidy(v)

    if not s and blank:
        return 0

    neg = s.startswith("(") and s.endswith(")")

    if neg:
        s = s[1:-1].strip()

    s = re.sub(
        rf"^({CUR})\s*|\s*({CUR})$",
        "",
        s,
        flags=re.I
    ).strip()

    s = re.sub(
        r"^[£$€]\s*",
        "",
        s
    ).strip()

    if s.startswith("-"):

        if neg:
            raise ValueError(
                "Invalid negative amount."
            )

        neg = True

        s = re.sub(
            r"^[£$€]\s*",
            "",
            s[1:].strip()
        )

    if (
        not re.fullmatch(
            r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?",
            s
        )
        or len(s) > 24
    ):

        raise ValueError(
            "Invalid monetary amount: " + tidy(v)[:60]
        )

    parts = s.replace(",", "").split(".")

    n = (
        int(parts[0]) * 100
        +
        int(
            (
                parts[1]
                if len(parts) > 1
                else ""
            ).ljust(2, "0")
        )
    )

    if n > MAX_AMOUNT or (neg and not allow_negative):

        raise ValueError(
            "Amount out of supported range."
        )

    return -n if neg else n


def fmt(p):

    return (
        ("-" if p < 0 else "")
        +
        f"{abs(p)//100}.{abs(p)%100:02d}"
    )


# ======================================================
# FOLDER NORMALIZATION
# ======================================================

def folder(v, strip=True):

    s = re.sub(
        r"\s+",
        "",
        tidy(v).upper()
    )

    if not re.fullmatch(r"[A-Z0-9-]+", s):

        raise ValueError(
            "Invalid folder: " + tidy(v)[:60]
        )

    return (
        s[2:]
        if strip and re.fullmatch(r"TL\d+", s)
        else s
    )


def text(v, name, maximum, required=False):

    if (
        not isinstance(v, str)
        or len(v.strip()) > maximum
        or required and not v.strip()
    ):

        raise ValueError(
            "Invalid " + name + "."
        )

    return v.strip()


# ======================================================
# PARSE PAYMENT SHEET
# ======================================================

def parse_sheet(raw):

    if (
        not isinstance(raw, str)
        or len(raw) > 500_000
    ):

        raise ValueError(
            "Paste a valid payment chunk of at most "
            "500,000 characters."
        )

    rows = list(
        csv.reader(
            io.StringIO(raw.lstrip("\ufeff")),
            delimiter="\t" if "\t" in raw else ",",
            strict=True
        )
    )

    headers = [

        i

        for i, r in enumerate(rows)

        if set(map(norm, r)) & FOLDERS
        and set(map(norm, r)) & COSTS

    ]

    if len(headers) != 1:

        raise ValueError(
            "Paste exactly one chunk with "
            "FOLDER / PROFILE # and TOTAL COST / AMOUNT."
        )

    hi = headers[0]

    h = list(map(norm, rows[hi]))

    def idx(options):

        return next(

            (
                i for i, n in enumerate(h)
                if n in options
            ),

            -1

        )

    fi = idx(FOLDERS)

    ai = idx(COSTS)

    gi = idx({"GBP"})

    ci = idx({"CURRENCY"})

    si = idx({

        "SUPPLIER INV.",
        "SUPPLIER INV",
        "SUPPLIER INVOICE",
        "INVOICE"

    })

    pi = idx({

        "PMT. FOR",
        "PMT FOR",
        "SERVICE"

    })

    ri = idx({"REMARKS"})

    def cell(r, i):

        return (
            tidy(r[i])
            if 0 <= i < len(r)
            else ""
        )

    def currency(v):

        if "£" in v:
            return "GBP"

        if "€" in v:
            return "EUR"

        m = re.search(
            rf"\b({CUR})\b",
            v.upper()
        )

        return m.group(1) if m else ""

    found = set()

    warnings = []

    lines = []

    for i, r in enumerate(rows[hi+1:], hi+2):

        f = cell(r, fi)

        if not f:
            continue

        if norm(f) in {

            "TOTAL",
            "TOTALS",
            "GRAND TOTAL",
            "SUBTOTAL"

        }:

            break

        if not re.search(r"\d", f):

            if (
                len([v for v in r if tidy(v)]) == 1
                and re.search(r"PMT|PAYMENT", f, re.I)
            ):

                break

            raise ValueError(
                f"Row {i}: invalid folder."
            )

        folder(f, False)

        av = cell(r, ai)

        cur = currency(
            cell(r, ci) if ci >= 0 else av
        )

        if (
            re.fullmatch(rf"{CUR}|£|\$|€", av, re.I)
            or (
                not av
                and cell(r, ai+1)
                and ai+1 < len(h)
                and h[ai+1] == ""
            )
        ):

            cur = currency(av) or cur

            av = cell(r, ai+1)

        # Negative payment rows are permitted.

        amount = money(
            av,
            allow_negative=True
        )

        if amount == 0:

            raise ValueError(
                f"Row {i}: amount must not be zero."
            )

        if cur:
            found.add(cur)

        remarks = cell(r, ri)

        if remarks and norm(remarks) != "CLOSED":

            warnings.append(i)

        lines.append(

            dict(

                folder=f,

                amount=amount,

                invoice=cell(r, si),

                service=cell(r, pi),

                remarks=remarks,

                sheetGBP=(
                    money(
                        cell(r, gi),
                        allow_negative=True
                    )
                    if cell(r, gi)
                    else None
                )

            )

        )

    if not lines:

        raise ValueError(
            "No payment lines found."
        )

    if len(found) > 1:

        raise ValueError(
            "Mixed source currencies detected."
        )

    return (
        lines,
        next(iter(found), ""),
        warnings
    )


# ======================================================
# EXACT SIGNED FX ALLOCATION
# ======================================================

def allocate(weights, total):

    if (
        not weights
        or any(
            type(w) is not int or w == 0
            for w in weights
        )
        or type(total) is not int
        or total < 0
        or sum(weights) <= 0
    ):

        raise ValueError(
            "Invalid allocation."
        )

    s = sum(weights)

    parts = [

        divmod(w * total, s)

        for w in weights

    ]

    result = [v[0] for v in parts]

    order = sorted(

        range(len(parts)),

        key=lambda i: (
            -parts[i][1],
            i
        )

    )

    for i in order[:total - sum(result)]:

        result[i] += 1

    return result


# ======================================================
# PARSE AND VALIDATE TRADE INVOICE REQUEST
# ======================================================

def parse_request(b):

    supplier = text(

        b.get("supplier"),

        "supplier",

        200,

        True

    )

    branch = text(

        b.get("branch", ""),

        "branch",

        200

    )

    reference = text(

        b.get("reference"),

        "reference",

        180,

        True

    )

    post_date = text(

        b.get("date"),

        "post date",

        10,

        True

    )

    if not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}",
        post_date
    ):

        raise ValueError(
            "Invalid post date."
        )

    date.fromisoformat(post_date)

    currency = b.get("currency")

    if currency not in CURRENCIES:

        raise ValueError(
            "Choose a supported currency."
        )

    debit = money(

        text(

            b.get("bankDebit"),

            "GBP debit",

            40,

            True

        )

    )

    charges = money(

        text(

            b.get("charges") or "0",

            "GBP charges",

            40

        )

    )

    desc = text(

        b.get("bankDescription", ""),

        "bank description",

        5000,

        True

    )

    fee_desc = text(

        b.get("chargesDescription", ""),

        "charges description",

        5000

    )

    if charges and not fee_desc:

        raise ValueError(
            "Enter the separate bank fee description."
        )

    # ==================================================
    # READ PAYMENT LINES
    # ==================================================

    if isinstance(b.get("paymentPaste"), str):

        lines, sheet_currency, warnings = parse_sheet(
            b["paymentPaste"]
        )

    elif isinstance(b.get("lines"), list):

        if len(b["lines"]) > 1000:

            raise ValueError(
                "Use at most 1000 payment lines."
            )

        lines = []

        sheet_currency = ""

        warnings = []

        for r in b["lines"]:

            if not isinstance(r, dict):

                raise ValueError(
                    "Invalid payment line."
                )

            lines.append(

                dict(

                    folder=text(

                        r.get("folder"),

                        "folder",

                        60,

                        True

                    ),

                    amount=money(

                        r.get("amount"),

                        allow_negative=True

                    ),

                    invoice=text(

                        r.get("invoice", ""),

                        "invoice",

                        200

                    ),

                    service=text(

                        r.get("service", ""),

                        "service",

                        200

                    ),

                    remarks=text(

                        r.get("remarks", ""),

                        "remarks",

                        200

                    )

                )

            )

            if (
                lines[-1]["remarks"]
                and norm(lines[-1]["remarks"]) != "CLOSED"
            ):

                warnings.append(len(lines))

    else:

        raise ValueError(
            "Paste payment data or supply payment lines."
        )

    if (
        not lines
        or len(lines) > 1000
        or any(x["amount"] == 0 for x in lines)
    ):

        raise ValueError(
            "Use 1–1000 nonzero signed payment lines."
        )

    if sheet_currency and sheet_currency != currency:

        raise ValueError(
            "Sheet and selected currencies differ."
        )

    # ==================================================
    # CALCULATE NET PAYMENT
    # ==================================================

    source = sum(
        x["amount"] for x in lines
    )

    bank_total = debit + charges

    target = (
        source
        if currency == "GBP"
        else bank_total
    )

    if source <= 0:

        raise ValueError(

            "Trade invoice requires a positive net payment; "
            "a net refund needs a purchase return."

        )

    if (
        debit <= 0
        or max(source, bank_total) > MAX_AMOUNT
    ):

        raise ValueError(
            "Payment amount out of range."
        )

    if currency == "GBP" and debit != source:

        raise ValueError(

            "GBP principal debit must equal "
            "the payment total; enter fees separately."

        )

    strip = b.get("stripTL") is not False

    # ==================================================
    # GROUP POSITIVE AND NEGATIVE AMOUNTS
    # ==================================================

    groups = {}

    seen = set()

    repeated = False

    for r in lines:

        f = folder(
            r["folder"],
            strip
        )

        group = groups.setdefault(

            f,

            {

                "positive": [],

                "negative": []

            }

        )

        group[

            "positive"
            if r["amount"] > 0
            else "negative"

        ].append(r["amount"])

        k = (

            f,

            r["amount"],

            r["invoice"],

            r["service"]

        )

        repeated = repeated or k in seen

        seen.add(k)

    if (
        repeated or warnings
    ) and b.get("reviewRepeatedRows") is not True:

        raise ValueError(

            "Review repeated rows and non-Closed "
            "remarks before confirming."

        )

    # ==================================================
    # SIGNED EXCHANGE RATE ALLOCATION
    # ==================================================

    buckets = [

        (f, sign, sum(g[sign]))

        for f, g in groups.items()

        for sign in ("positive", "negative")

        if g[sign]

    ]

    targets = (

        [v for _, _, v in buckets]

        if currency == "GBP"

        else allocate(

            [v for _, _, v in buckets],

            target

        )

    )

    folders = {

        f: dict(

            folder=f,

            source=(
                sum(g["positive"])
                +
                sum(g["negative"])
            ),

            target=0,

            positiveTarget=0,

            negativeTarget=0

        )

        for f, g in groups.items()

    }

    for (f, sign, weight), value in zip(
        buckets,
        targets
    ):

        if (
            value == 0
            or (value > 0) != (weight > 0)
            or abs(value) > MAX_AMOUNT
        ):

            raise ValueError(

                "Signed folder allocation "
                "is zero or out of range."

            )

        folders[f]["target"] += value

        folders[f][sign + "Target"] = value

        if currency != "GBP" and any(

            x == 0

            for x in allocate(

                [abs(a) for a in groups[f][sign]],

                abs(value)

            )

        ):

            raise ValueError(

                "A payment line rounds to zero GBP; "
                "review the payment."

            )

    if (

        sum(
            x["target"]
            for x in folders.values()
        ) != target

        or any(

            abs(x["target"]) > MAX_AMOUNT

            for x in folders.values()

        )

    ):

        raise ValueError(
            "Folder allocated totals do not reconcile."
        )

    return dict(

        supplier=supplier,

        branch=branch,

        reference=reference,

        date=post_date,

        currency=currency,

        bankDescription=desc,

        chargesDescription=fee_desc,

        sourceTotal=source,

        bankTotal=bank_total,

        target=target,

        stripTL=strip,

        folders=list(folders.values())

    )


# ======================================================
# EXACT SUBSET MATCHING
# ======================================================

def subset(entries, target, limit=150_000):

    if len(entries) > 120:

        return "complex", []

    if any(

        type(e.get("amount")) is not int

        or abs(e["amount"]) > MAX_AMOUNT

        for e in entries

    ):

        raise ValueError(
            "Invalid closing amount."
        )

    neg = [0] * (len(entries) + 1)

    pos = [0] * (len(entries) + 1)

    for i in range(len(entries)-1, -1, -1):

        neg[i] = (

            neg[i+1]

            +

            min(0, entries[i]["amount"])

        )

        pos[i] = (

            pos[i+1]

            +

            max(0, entries[i]["amount"])

        )

    dp = {0: [()]}

    for i, e in enumerate(entries):

        nxt = {}

        def add(s, paths):

            if (

                s + neg[i+1] > target

                or s + pos[i+1] < target

            ):

                return

            bucket = nxt.setdefault(s, [])

            bucket.extend(

                paths[:2-len(bucket)]

            )

        for s, paths in dp.items():

            add(s, paths)

            add(

                s + e["amount"],

                [

                    p + (e["id"],)

                    for p in paths

                ]

            )

            if len(nxt) > limit:

                return "complex", []

        dp = nxt

    opts = [

        p

        for p in dp.get(target, [])

        if p

    ]

    return (

        (

            "unmatched"

            if not opts

            else "matched"

            if len(opts) == 1

            else "ambiguous"

        ),

        opts

    )


# ======================================================
# SIGNED FOLDER MATCHING
# ======================================================

def match_folder(f, candidates):

    # Retain existing matching for positive-only imports.

    if not f.get("negativeTarget"):

        return subset(

            candidates,

            f["target"]

        )

    # Explicit credit notes must match real negative
    # TRM closing records.

    parts = [

        subset(

            [

                e for e in candidates

                if e["amount"] < 0

            ],

            f["negativeTarget"]

        )

    ]

    if f.get("positiveTarget"):

        parts.append(

            subset(

                [

                    e for e in candidates

                    if e["amount"] > 0

                ],

                f["positiveTarget"]

            )

        )

    for status in (

        "complex",

        "unmatched",

        "ambiguous"

    ):

        if any(p[0] == status for p in parts):

            return status, []

    return (

        "matched",

        [

            tuple(

                i

                for _, opts in parts

                for i in opts[0]

            )

        ]

    )


# ======================================================
# PREVIEW TRM PURCHASE MATCHES
# ======================================================

def preview(r, snapshot):

    if (

        norm(r["supplier"])

        != norm(snapshot.get("supplier"))

        or (

            r["branch"]

            and norm(r["branch"])

            != norm(snapshot.get("branch"))

        )

    ):

        raise ValueError(
            "TRM supplier or branch mismatch."
        )

    rows = snapshot.get("rows")

    if (
        not isinstance(rows, list)
        or len(rows) > 25000
    ):

        raise ValueError(
            "Unsupported closing list."
        )

    ids = set()

    groups = {}

    for c in rows:

        cid = c.get("id")

        if (

            not isinstance(cid, str)

            or not cid

            or cid in ids

        ):

            raise ValueError(

                "Missing or duplicate "
                "TRM closing identifier."

            )

        ids.add(cid)

        if (

            type(c.get("amount")) is not int

            or abs(c["amount"]) > MAX_AMOUNT

        ):

            raise ValueError(
                "Invalid closing amount."
            )

        if c.get("eligible") is not False:

            groups.setdefault(

                folder(

                    c["folder"],

                    r["stripTL"]

                ),

                []

            ).append(c)

    folders = []

    chosen = []

    for f in r["folders"]:

        candidates = groups.get(

            f["folder"],

            []

        )

        status, opts = match_folder(

            f,

            candidates

        )

        selected = [

            c

            for c in candidates

            if status == "matched"

            and c["id"] in opts[0]

        ]

        chosen.extend(

            c["id"]

            for c in selected

        )

        folders.append(

            dict(

                **f,

                status=status,

                candidates=len(candidates),

                closings=[

                    dict(

                        amount=c["amount"],

                        service=c.get("service", ""),

                        reference=c.get("reference", "")

                    )

                    for c in selected

                ]

            )

        )

    exact = all(

        f["status"] == "matched"

        for f in folders

    )

    if exact and (

        len(chosen) != len(set(chosen))

        or sum(

            c["amount"]

            for f in folders

            for c in f["closings"]

        ) != r["target"]

    ):

        raise ValueError(
            "Closing sum did not reconcile."
        )

    sig = snapshot.get("signature")

    if not isinstance(sig, str) or not sig:

        raise ValueError(
            "Missing closing table signature."
        )

    # ==================================================
    # DUPLICATE AND CHANGE PROTECTION
    # ==================================================

    fingerprint = hashlib.sha256(

        json.dumps(

            [

                r["supplier"],

                r["branch"],

                r["date"],

                r["reference"],

                r["target"],

                sig,

                sorted(chosen)

            ],

            ensure_ascii=False

        ).encode()

    ).hexdigest()

    return dict(

        exact=exact,

        folders=folders,

        ids=chosen,

        total=r["target"],

        sourceTotal=r["sourceTotal"],

        bankTotal=r["bankTotal"],

        signature=sig,

        fingerprint=fingerprint

    )


# ======================================================
# PUBLIC PREVIEW
# ======================================================

def public_preview(p):

    return {

        k: p[k]

        for k in (

            "exact",

            "folders",

            "total",

            "sourceTotal",

            "bankTotal"

        )

    }
