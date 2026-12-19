# TRM Backend Browser — Python v2.0

Separate local backend repository for testing TRM browser automation, with the burgundy/cream test dashboard. Replaces the Node.js backend. It uses Python, FastAPI, Playwright and an encrypted local vault. No Node.js installation or Chrome extension is required. The existing SPMS website is unchanged.

## Windows quick start

1. Install Python 3.11 or newer from https://www.python.org/downloads/ (enable the PATH option).
2. Extract the ZIP, open the folder containing `main.py`, and double-click `setup.bat`. This creates a private Python virtual environment and downloads the required packages and Chromium.
3. Double-click `start.bat`.
4. Open http://127.0.0.1:8787 in your ordinary Chrome browser. Keep the terminal open.

Alternatively, from PowerShell in the repository folder:

```powershell
py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m playwright install chromium
.venv\Scripts\python.exe main.py
```

Use the local address, not a github.io address. GitHub Pages serves static files and cannot run this Python server. The optional GitHub Actions workflow only runs automated tests. Actual TRM access and first-time dependency installation need internet access. The offline matching example does not need TRM.

## First connection

- Click **Run offline example** to verify that the API returns the exact £40 + £60 = £100 combination.
- Click **Open backend TRM browser**. The dedicated browser opens at https://travelresourcemanager.com/purchase-order.
- Sign in normally and open the Purchase Order page. The status becomes connected only when the backend recognizes the Fetch Purchases control.
- Leave the server running. Its own persistent browser profile retains cookies where TRM allows. Closing the dashboard does not stop the backend. Actual logout or expired sessions require login again.
- You can optionally save/edit credentials with a separate 12+ character vault passphrase. This encrypts the credentials using AES-256-GCM and scrypt. The passphrase itself is not retained. To change credentials, enter the current passphrase and confirm it (or provide and confirm a new passphrase); leave unchanged username/password blank. Use **Sign in with saved credentials** to unlock and attempt login. Complete MFA, CAPTCHA or unrecognized forms manually.
- To use installed Chrome instead of downloaded Chromium, set `$env:TRM_BROWSER_CHANNEL="chrome"` before starting the backend. It still uses a dedicated isolated profile.

No existing credentials are embedded. The previous Node.js credential format is not imported; enter credentials again if you used the older repository. Never upload your runtime data directory, credentials, or browser profile to GitHub.

## Payment testing

1. Enter the exact TRM supplier, payment reference, currency, post date, statement description and actual GBP bank debit. If applicable, enter separate bank charges and their description.
2. Paste payment lines or import an XLSX/CSV/TSV file and choose the desired worksheet/payment chunk. The browser reads spreadsheets locally and sends the selected rows to the Python engine. Headers may use FOLDER or PROFILE # and TOTAL COST or AMOUNT.
3. Validate the amounts. GBP matches the principal payment amount; separate charges remain included in the bank total. For non-GBP, the source amounts allocate actual GBP total including separate charges proportionally with exact penny reconciliation. Repeated folders are grouped; review repeated payment lines or non-Closed remarks.
4. Click **Fetch supplier & scan**, or manually choose the exact supplier and click Fetch Purchases in the dedicated browser and then use **Scan current TRM list**. Clear Highlight Folder and unrelated checked rows before scanning.
5. The Python engine finds one unique exact single closing or combination, including negative refund entries, for each folder. It blocks missing and ambiguous matches, excessive complexity, duplicate closing IDs and mismatched suppliers. No approximate matching.
6. Click **Prepare exact closings in TRM**, then inspect the actual selected rows, post date, reference and FULL AMOUNT. No trade invoice is posted in test mode.

The browser page adapter is based on your TRM screenshots, not a documented TRM API. Login fields, dropdowns, purchase-table extraction and posting behavior still need a real account test; use manual sign-in/fetch if the corresponding control is unrecognized. The backend never bypasses MFA or verification.

## Optional live invoice posting

Posting is disabled by default. Only after successful dry runs, an authorized administrator may stop the backend and start it with:

```powershell
$env:TRM_ENABLE_POSTING="true"
.venv\Scripts\python.exe main.py
```

A fresh exact match and verified preparation, reference and exact total confirmation are required. The local ledger records intent before clicking Create. A confirmation dialog is not automatically accepted. If no independently recognizable invoice number appears, the outcome is marked uncertain; check actual TRM history and do not retry an uncertain attempt. Duplicate supplier/reference posting attempts are blocked. In order to return to test mode, stop the server and run `Remove-Item Env:TRM_ENABLE_POSTING` before restarting.

## API

Localhost only. The dashboard receives a new per-start bearer token and sends it on each API call. Cross-origin and unexpected host headers are rejected. The dashboard must be served by this Python server. This ZIP does not alter or integrate an external SPMS website; a separately authenticated/request-limited bridge will be needed for cross-origin integration.

| Method | Route | Purpose |
| --- | --- | --- |
| GET | /api/status | Browser / credential / test mode status |
| POST | /api/connect | Open persistent TRM browser |
| POST | /api/close-browser | Close browser |
| POST | /api/credentials/save | Encrypt/update credentials |
| POST | /api/credentials/login | Unlock and attempt login |
| POST | /api/credentials/delete | Delete credentials (confirmation required) |
| POST | /api/validate | Payment input & target calculation |
| POST | /api/offline-example | Demonstrate exact matching |
| POST | /api/scan | Fetch or scan matching purchase rows |
| POST | /api/prepare | Reverify and prepare a valid preview |
| POST | /api/create | Optional, explicitly confirmed live posting |
| GET | /api/attempts | Local attempt history |

Example JSON input for validate/scan (amounts are decimal strings, output totals in integer minor units):

```json
{"supplier":"HIJAZ WAY TRANSPORT","branch":"","reference":"Example payment","date":"2026-12-19","currency":"GBP","bankDebit":"100.00","charges":"0","bankDescription":"Example bank statement line","chargesDescription":"","paymentPaste":"FOLDER\tTOTAL COST\n123456\t100.00","stripTL":true,"reviewRepeatedRows":false,"mode":"current"}
```

Prepare requires previewId returned by scan. Create requires the same prepared previewId, confirmReference and confirmTotal (e.g. "100.00"). HTTP errors are returned as JSON. There is no automatic posting on validation or scanning.

## Repository and tests

Upload the contents of this folder (including hidden .github and .gitignore) as the replacement secondary repository. Do not merge old Node.js files or upload runtime data.

- main.py — local FastAPI server, safeguards and HTTP API
- trm_browser.py — async Playwright controller
- invoice_matcher.py — Python validation, exact conversion and signed subset matching
- credentials.py — encrypted vault
- public/ — dashboard, local XLSX reader and browser JavaScript
- browser_scripts/ — page DOM adapter injected by Python Playwright
- setup.bat, start.bat — Windows setup/start
- .github/workflows/main.yml — offline test workflow
- tests/ — 24 automated unit and simulated HTTP/browser-management tests

To run the tests:

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The tests require no live TRM connectivity or browser installation. Actual live browser operation has not been verified in development; use the dedicated browser to test it with your account. Intended for one trusted local user, not public internet exposure.
