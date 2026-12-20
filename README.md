# SPMS TRM Vault Worker

For the existing SupplierRegister project. The project URL and current public
publishable key come from the supplied frontend configuration. No personal access
token, service key or dispatch Edge Function is needed. The Actions schedule runs
at minutes 07, 22, 37 and 52 each hour. Scheduling may be delayed and uses runner time.

## Upgrade

1. Wait for old workers to finish. Pause the old workflow during replacement.
2. In the SPMS Supabase SQL editor run sql/verify_only.sql. Expect four true
   values followed by false. If settings_rpc is false, apply the entire
   sql/spms_trm_backend_settings.sql once, then verify again. Review that file
   before running it. It revokes general API roles' usage on the Vault schema
   across the project and turns posting off. Leave the existing Auth worker
   migration alone if you have already installed it.
3. Missing Vault entries belong in Supabase Vault with names SPMS_TRM_USERNAME
   and SPMS_TRM_PASSWORD. The read-only check tests names only. Use health mode
   to verify actual login. The designated Auth account can retrieve both secrets
   through the protected RPC from any valid session, including a browser session.
   Prefer a dedicated worker account. Anyone with workflow edit rights can affect
   secrets, so protect the branch. Never paste credential values in code or chat.
4. In TRM_Backend_Browser > Settings > Secrets and variables > Actions set
   repository variable SPMS_EMAIL to the designated worker email used in SQL
   and repository secret SPMS_PASSWORD to that account's Supabase Auth password.
   If SPMS_EMAIL was a secret, also create it as a variable. The workflow reads
   vars.SPMS_EMAIL. Keep the password exclusively in Secrets.
5. Extract and upload the ZIP contents to the backend repository root. Replace
   .github/workflows/main.yml and remove any duplicate legacy workflow. Verify
   the workflow name is SPMS TRM Vault Worker. If the frontend still shows Retry
   dispatch, copy frontend-patch/js/spms-trade-invoices.js into SupplierRegister
   at js/spms-trade-invoices.js. Skip this if the scheduled version is installed.
6. Enable the workflow and immediately select Run workflow > health. This checks
   both logins without claiming an invoice. Scheduled runs can process queued jobs
   as soon as the workflow is enabled. For a strictly manual rollout, comment out
   the schedule key and its cron line until the health test succeeds.
7. In process mode up to four eligible jobs are handled per run. Review-only
   mode scans queued jobs and returns previews. The database posting_enabled
   setting is authoritative. The old GitHub variable TRM_ENABLE_POSTING has no
   effect. Keep posting_enabled false throughout testing. Never resubmit a job
   with an uncertain posting outcome. Admin approval is still required to post.

## Troubleshooting

- Login failure: verify the email variable, password secret and configured Auth ID.
- Missing settings RPC or permission failure: check the full settings migration
  and the confirmed worker identity. Never share the response of a credentials RPC.
- Health succeeds but no preview: health does not claim work. Check a process run.
- Existing scheduled frontend and queue remain compatible. No re-enqueue needed.

Offline tests: python -m unittest discover -s tests -v
