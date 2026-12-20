-- SPMS: private backend settings and encrypted TRM credentials.
-- Install AFTER spms_trm_auth_worker_migration.sql.
-- No passwords or dummy values in this script.
-- Create the two named Vault entries in the dashboard:
--   SPMS_TRM_USERNAME
--   SPMS_TRM_PASSWORD
-- Keep live posting disabled during testing.
begin;

-- 1. Confirm existing prerequisites.
do $$
begin
  if to_regprocedure('public.spms_trm_auth_worker_allowed()') is null
     or to_regclass('public.spms_trm_worker_identity') is null
     or to_regclass('public.spms_trm_worker_runtime') is null
     or to_regclass('public.spms_trm_invoice_jobs') is null then
    raise exception 'Apply the SPMS Auth worker migration first.';
  end if;
  if not exists(select 1 from public.spms_trm_worker_identity where singleton) then
    raise exception 'Configure the designated SPMS worker login first.';
  end if;
  if to_regclass('vault.decrypted_secrets') is null
     or to_regclass('vault.secrets') is null then
    raise exception 'Enable Supabase Vault in this project first.';
  end if;
  if exists(select 1 from public.spms_trm_invoice_jobs
            where status in ('scanning','verifying','posting')) then
    raise exception 'Wait for running worker jobs to finish before changing configuration.';
  end if;
end $$;

-- 2. Store configuration, but NEVER plaintext credentials.
create table if not exists public.spms_trm_backend_settings (
  singleton boolean primary key default true check (singleton),
  trm_username_secret_name text not null default 'SPMS_TRM_USERNAME',
  trm_password_secret_name text not null default 'SPMS_TRM_PASSWORD',
  posting_enabled boolean not null default false,
  updated_at timestamptz not null default now()
);

insert into public.spms_trm_backend_settings(singleton)
values (true) on conflict (singleton) do nothing;

alter table public.spms_trm_backend_settings enable row level security;
revoke all on table public.spms_trm_backend_settings
from public, anon, authenticated;

-- Vault is server-only. Do not allow browser/API users direct schema access.
-- Trusted security-definer functions can still access the named secrets.
revoke usage on schema vault from public, anon, authenticated;

do $$
begin
  if has_schema_privilege('anon','vault','USAGE')
     or has_schema_privilege('authenticated','vault','USAGE') then
    raise exception 'Vault still grants direct client schema access; review inherited permissions.';
  end if;
end $$;

-- 3. Read the database's posting switch. Internal helper only.
create or replace function public.spms_trm_backend_posting_allowed()
returns boolean
language sql stable security definer set search_path=''
as $$
  select coalesce((
    select posting_enabled
    from public.spms_trm_backend_settings
    where singleton
  ), false)
$$;

revoke all on function public.spms_trm_backend_posting_allowed()
from public, anon, authenticated;

-- 4. Allow ONLY the designated SPMS Auth worker to obtain settings.
-- Scheduled checks request p_include_credentials=false by default.
-- The worker requests true only when it needs to log into TRM.
create or replace function public.spms_trm_auth_worker_settings(
  p_include_credentials boolean default false
)
returns jsonb
language plpgsql security definer set search_path=''
as $$
declare
  cfg public.spms_trm_backend_settings%rowtype;
  trm_username text;
  trm_password text;
begin
  if not public.spms_trm_auth_worker_allowed() then
    raise exception 'Worker authentication failed.';
  end if;

  select * into strict cfg
  from public.spms_trm_backend_settings
  where singleton;

  if not coalesce(p_include_credentials,false) then
    return jsonb_build_object('posting_enabled',cfg.posting_enabled);
  end if;

  select decrypted_secret into strict trm_username
  from vault.decrypted_secrets
  where name=cfg.trm_username_secret_name;

  select decrypted_secret into strict trm_password
  from vault.decrypted_secrets
  where name=cfg.trm_password_secret_name;

  if nullif(trim(trm_username),'') is null
     or nullif(trm_password,'') is null then
    raise exception 'TRM Vault credentials are empty.';
  end if;

  return jsonb_build_object(
    'trm_username',trm_username,
    'trm_password',trm_password,
    'posting_enabled',cfg.posting_enabled
  );
exception
  when no_data_found then
    raise exception 'Backend configuration or named TRM Vault entries are missing.';
  when too_many_rows then
    raise exception 'Duplicate backend configuration or Vault secret names.';
end $$;

revoke all on function public.spms_trm_auth_worker_settings(boolean)
from public, anon, authenticated;
grant execute on function public.spms_trm_auth_worker_settings(boolean)
to authenticated;

-- 5. Independent database-level posting lock. Existing worker RPCs
-- remain intact. A GitHub-side posting flag cannot override this lock.
create or replace function public.spms_trm_guard_runtime_posting()
returns trigger
language plpgsql security definer set search_path=''
as $$
begin
  if not public.spms_trm_backend_posting_allowed() then
    new.posting_enabled := false;
  end if;
  return new;
end $$;
revoke all on function public.spms_trm_guard_runtime_posting()
from public, anon, authenticated;

drop trigger if exists spms_trm_guard_runtime_posting
on public.spms_trm_worker_runtime;
create trigger spms_trm_guard_runtime_posting
before insert or update of posting_enabled
on public.spms_trm_worker_runtime
for each row execute function public.spms_trm_guard_runtime_posting();

create or replace function public.spms_trm_guard_invoice_posting()
returns trigger
language plpgsql security definer set search_path=''
as $$
begin
  if new.status='posting' and old.status is distinct from 'posting'
     and not public.spms_trm_backend_posting_allowed() then
    raise exception 'Live TRM posting is disabled in backend settings.';
  end if;
  return new;
end $$;
revoke all on function public.spms_trm_guard_invoice_posting()
from public, anon, authenticated;

drop trigger if exists spms_trm_guard_invoice_posting
on public.spms_trm_invoice_jobs;
create trigger spms_trm_guard_invoice_posting
before update of status
on public.spms_trm_invoice_jobs
for each row execute function public.spms_trm_guard_invoice_posting();

-- Disabling the database switch immediately disables the runtime flag.
create or replace function public.spms_trm_settings_sync_runtime()
returns trigger
language plpgsql security definer set search_path=''
as $$
begin
  if not new.posting_enabled then
    update public.spms_trm_worker_runtime
    set posting_enabled=false where singleton;
  end if;
  return new;
end $$;
revoke all on function public.spms_trm_settings_sync_runtime()
from public, anon, authenticated;

drop trigger if exists spms_trm_settings_sync_runtime
on public.spms_trm_backend_settings;
create trigger spms_trm_settings_sync_runtime
after update of posting_enabled
on public.spms_trm_backend_settings
for each row execute function public.spms_trm_settings_sync_runtime();

-- Always start in review-only mode, even if this migration is re-run.
update public.spms_trm_backend_settings
set posting_enabled=false, updated_at=now()
where singleton;
update public.spms_trm_worker_runtime
set posting_enabled=false where singleton;

commit;
notify pgrst, 'reload schema';

-- 6. Safe verification: names and booleans only; no secret values.
select
  exists(select 1 from public.spms_trm_worker_identity where singleton)
    as worker_login_configured,
  exists(select 1 from vault.secrets v where v.name=s.trm_username_secret_name)
    as trm_username_configured,
  exists(select 1 from vault.secrets v where v.name=s.trm_password_secret_name)
    as trm_password_configured,
  s.posting_enabled,
  case when
    exists(select 1 from vault.secrets v where v.name=s.trm_username_secret_name)
    and exists(select 1 from vault.secrets v where v.name=s.trm_password_secret_name)
  then 'SETTINGS OK - UPDATE BACKEND'
  else 'SETTINGS OK - ADD TWO VAULT ENTRIES'
  end as next_step
from public.spms_trm_backend_settings s
where s.singleton;
