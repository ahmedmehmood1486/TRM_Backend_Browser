# SPMS + TRM — GitHub-hosted Python worker v3.0

This package contains changes for **three different destinations**. Do not upload the entire outer folder into either repository. No installation on your Windows computer is necessary. GitHub Actions runs the Python/Playwright worker on demand; GitHub Pages only serves SPMS. There is no permanent TRM session, no server at localhost and no Chrome extension.

## 1. Secondary repository: TRM_Backend_Browser

Back up and replace the **contents of the existing secondary backend repository** with everything inside the package's TRM_Backend_Browser folder, including hidden .github and .gitignore. Keep this repository private. The new workflow is .github/workflows/main.yml. Delete only old TRM local-test/Node worker files and old TRM workflow(s) in the secondary repo, not unrelated project files. Disable the older Node TRM worker workflow if it still exists in the main SPMS repository; there must not be two running workers using the same queue.

No TRM username/password, payment data, database service-role key, or GitHub token is included. Do not commit secrets.

## 2. Supabase SQL migration

In your existing SPMS Supabase project's SQL Editor, run the entire file:

    supabase/migrations/202612190002_spms_trm_python_queue.sql

It creates or upgrades the queue, worker heartbeat, and token-authenticated RPCs. It does not alter your SPMS payment table, payment status constraint or other user permissions. By design, only active Admins may read/request/approve/cancel invoice jobs or dispatch the worker. It assumes your existing tables are public.spms_users and public.spms_payment_requests with the columns used by the supplied SPMS app. Older unposted Node previews are set to Needs review so they can be cancelled and scanned again. Created or uncertain invoices are preserved. Do not rerun the migration casually during processing.

Then run **supabase/configure_worker_token.sql** once. This generates a random worker secret in SQL, stores its SHA-256 digest, and returns the plaintext only to your SQL Editor. Copy that result directly to the GitHub secret in Step 3. Re-running rotates the secret and invalidates the old worker token. Do not send the result in chat, put it in GitHub code, store it in frontend config, or commit the SQL output.

## 3. GitHub Actions repository Secrets

Under secondary TRM_Backend_Browser → Settings → Secrets and variables → Actions → Secrets, create or update:

| Name | Value |
|---|---|
| TRM_USERNAME | Your current authorised TRM username |
| TRM_PASSWORD | Your current TRM password |
| SUPABASE_URL | Your existing SPMS project URL from js/config.js |
| SUPABASE_PUBLISHABLE_KEY | Your existing project publishable or anon key (not service_role) |
| SPMS_TRM_WORKER_TOKEN | The plaintext result from configure_worker_token.sql |

Under the same area → Variables, create TRM_ENABLE_POSTING with value **false**.

Go to Actions → SPMS TRM Python Worker → Run workflow → select mode **health**. This installs Python dependencies and Chromium on the GitHub runner, runs offline tests, signs in once, verifies the actual Purchase Order page, then exits. No invoice request is claimed or posted in health mode. Report any authentication or connection error first. Manual authentication requirements, including MFA or CAPTCHA, halt the worker; do not attempt to bypass them.

The process mode claims queued jobs (up to four per run), logs in headlessly and sends exact matching previews back to SPMS. The workflow is on-demand; optional hourly polling is commented out to avoid unrequested recurring runner usage. Concurrent dispatches can coalesce, so use Retry dispatch or manually run process mode for any job that remains queued. GitHub Actions minute limits and network access constraints may apply.

## 4. Supabase Edge Function (secure on-demand dispatch)

Create or update the Edge Function named **spms-trm-dispatch** using:

    supabase/functions/spms-trm-dispatch/index.ts

Deploy it via your Supabase dashboard Edge Functions editor or CLI. The function verifies the supplied Supabase Auth access token against Auth, then requires the active Admin role through the database RPC, and verifies the requested job is eligible under RLS. It sends only a generic process-mode workflow dispatch, never payment data, bank lines, credentials or a client-controlled repo.

Create a GitHub fine-grained personal access token (short expiration, only the secondary repository), with repository **Actions: Read and write** permission. If GitHub requires organisation approval, complete it normally. The GitHub user must already have permission to trigger workflows in that repository.

In Supabase Edge Function secrets add these values:

| Name | Value |
|---|---|
| GITHUB_REPO_OWNER | ahmedmehmood1486 (verify account) |
| GITHUB_REPO_NAME | TRM_Backend_Browser (verify exact secondary repository slug) |
| GITHUB_REPO_BRANCH | main (use actual default branch) |
| GITHUB_DISPATCH_TOKEN | Fine-grained PAT; store only in Supabase secrets |
| SPMS_ALLOWED_ORIGIN | Actual main SPMS website origin e.g. https://ahmedmehmood1486.github.io — no repo path, no trailing slash |

SPMS_ALLOWED_ORIGIN must match the scheme/hostname/port of the **SPMS website**, not the TRM site or backend API. For separately approved multiple origins, use a comma-separated list; do not use wildcard or null. Supabase supplies SUPABASE_URL and SUPABASE_ANON_KEY automatically to its Edge Function environment. Keep the normal JWT gateway verification if it works for your project; the function also validates the user independently.

If deployment or triggering fails, you can manually run process mode. Do not submit a duplicate invoice request; the existing one remains queued.

## 5. Main SPMS repository (SupplierRegister)

Copy the updated files under SPMS/js/ into the corresponding js/ folder of the existing **main** website repo. The package includes a replacement app.js and index.html based on the last available integrated snapshot. If your live app.js/index.html has newer unrelated edits, follow SPMS/ADMIN_UI_CHANGES.md to patch them instead. Your current config.js, Supabase client, Daily Supplier Sheet, and unrelated pages remain untouched. The guide includes an optional targeted patch for the Daily Supplier Sheet alternate request button, if your latest version has one. The existing website theme is unchanged.

The website now calls Supabase Auth/RPCs, not a companion extension or localhost server. Admin-only queue authorization is enforced independently of frontend role checks.

## 6. Test without posting

In SPMS log in as Admin; check that a Paid row shows Request Trade Invoice, and a User account cannot access the request workflow. Select the actual Paid payment, exact TRM supplier, reference, date, source currency and amount lines, plus actual GBP debit and separately charged fees if applicable. Confirm the payment details; request the invoice. The job moves Queued → Scanning TRM → Awaiting approval or Needs review/Failed.

For GBP, the source total must equal the principal bank debit; fees are tracked separately. For other supported currencies, the actual GBP debit plus separate charges is allocated across folders with penny-exact rounding. IDR is included, along with the prior currencies. The worker matches unique exact combinations, including negative refund entries; missing or ambiguous combinations are not approximated. Folder rows must equal the original SPMS request amount.

Review the exact closing preview. **No invoice can be approved for posting while the worker is in review-only mode.** Checkout, GitHub health, Supabase migration and live authenticated TRM selector verification are required before considering posting.

Only after an authorised administrator verifies the real TRM preview may they set TRM_ENABLE_POSTING=true in GitHub Variables, run a new health workflow to update posting mode, then explicitly approve the exact preview from SPMS. The worker rescans and compares the approved fingerprint; changing or ambiguous rows block posting. It records database intent before one Create Trade Invoice click, with additional checks on active Admin approval and duplicate supplier/reference. Uncertain clicks are never retried; inspect actual TRM history. The existing SPMS payment status remains Paid until you independently verify the actual invoice and update it manually. No bank reconciliation is performed.

## 7. Validation and limitations

22 automated tests exercise minor-unit amounts, GBP fees, foreign currency and IDR allocation, exact signed closing selection, duplicate/ambiguous records, preview changes, intent-before-click, review-only mode, and uncertain outcomes. JS syntax and workflow static checks were performed. The actual Supabase migration/Edge deployment and live TRM browser have not been tested against your production services. The DOM selector code is based on screenshots; a TRM custom dropdown, MFA, CAPTCHA, new page, or confirmation dialog may require manual review. This worker is a temporary execution job, not a permanent authenticated session.

GitHub runs on demand without your PC. Never use the GitHub Pages URL to test the Python worker or publish its credentials; inspect Actions logs and the SPMS worker status panel instead.
