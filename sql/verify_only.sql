-- Read only. Does not return credentials or create a job.
select
  exists (select 1 from public.spms_trm_worker_identity where singleton) as login_assigned,
  to_regprocedure('public.spms_trm_auth_worker_settings(boolean)') is not null as settings_rpc,
  exists (select 1 from vault.secrets where name='SPMS_TRM_USERNAME') as username_saved,
  exists (select 1 from vault.secrets where name='SPMS_TRM_PASSWORD') as password_saved,
  (select posting_enabled from public.spms_trm_backend_settings where singleton) as posting_enabled;
