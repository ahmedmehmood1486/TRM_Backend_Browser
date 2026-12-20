-- SPMS Auth worker upgrade for the EXISTING TRM queue.
-- Before running, set exactly one value: worker_email below.
-- Use an existing Supplier Register Auth login, preferably a dedicated automation
-- account in Authentication > Users, with a strong password and confirmed email.
-- Do NOT paste a password, API key or PAT here.
-- Cancel/finish any running legacy workflow before applying this upgrade.
begin;

do $prerequisite$
begin
  if to_regclass('public.spms_trm_invoice_jobs') is null
     or to_regclass('public.spms_trm_worker_runtime') is null
     or to_regprocedure('public.spms_trm_payment_matches(uuid,jsonb)') is null then
    raise exception 'Existing SPMS TRM queue migration is required first.';
  end if;
  if exists (select 1 from public.spms_trm_invoice_jobs
             where status in ('scanning','verifying','posting')) then
    raise exception 'Worker job in progress or unresolved lease. Verify it before upgrading.';
  end if;
end $prerequisite$;

create table if not exists public.spms_trm_worker_identity (
  singleton boolean primary key check(singleton),
  worker_user_id uuid not null references auth.users(id) on delete cascade
);
alter table public.spms_trm_worker_identity enable row level security;
revoke all on table public.spms_trm_worker_identity from public, anon, authenticated;

do $configure$
declare
  worker_email text := 'REPLACE_WITH_SPMS_LOGIN_EMAIL';
  worker_id uuid;
begin
  select id into strict worker_id from auth.users
    where lower(trim(email))=lower(trim(worker_email))
      and email_confirmed_at is not null;
  insert into public.spms_trm_worker_identity(singleton,worker_user_id)
  values (true,worker_id)
  on conflict(singleton) do update set worker_user_id=excluded.worker_user_id;
exception
  when no_data_found then raise exception 'Set worker_email to a confirmed existing Supabase Auth login in this SPMS project.';
  when too_many_rows then raise exception 'More than one Auth login matches worker_email. Use a unique login.';
end $configure$;

-- Worker authority is assigned to exactly one verified Auth user ID.
-- A normal Admin session is NOT sufficient unless it is the configured identity.
create or replace function public.spms_trm_auth_worker_allowed()
returns boolean language sql stable security definer set search_path='' as $$
  select exists (
    select 1
    from public.spms_trm_worker_identity i
    join auth.users u on u.id=i.worker_user_id
    where i.singleton and i.worker_user_id=auth.uid()
      and u.email_confirmed_at is not null
      and (u.banned_until is null or u.banned_until<now())
      and not exists (
        select 1 from public.spms_users s
        where s.id=u.id and s.is_active is distinct from true
      )
  )
$$;
revoke all on function public.spms_trm_auth_worker_allowed() from public, anon, authenticated;

-- Read-only poll avoids installing Chromium whenever there is no work.
-- Include expired leases so the claim RPC can recover their state.
create or replace function public.spms_trm_auth_worker_pending(p_allow_post boolean default false)
returns boolean language plpgsql security definer set search_path='' as $$
begin
  if not public.spms_trm_auth_worker_allowed() then raise exception 'Worker authentication failed'; end if;
  return exists (
    select 1 from public.spms_trm_invoice_jobs
    where status='queued' or (coalesce(p_allow_post,false) and status='approved')
       or (status in ('scanning','verifying','posting') and lease_until<now())
  );
end $$;

create or replace function public.spms_trm_auth_worker_heartbeat(p_state text,p_posting boolean)
returns jsonb language plpgsql security definer set search_path='' as $$
begin
 if not public.spms_trm_auth_worker_allowed() then raise exception 'Worker authentication failed';end if;
 if p_state not in ('polling','idle','authenticated','processing','stopped','login_failed') then raise exception 'Invalid heartbeat';end if;
 update public.spms_trm_worker_runtime set last_poll_at=now(),last_login_at=case when p_state='authenticated' then now() else last_login_at end,state=p_state,posting_enabled=coalesce(p_posting,false) where singleton;
 return jsonb_build_object('ok',true);
end $$;
create or replace function public.spms_trm_auth_worker_claim(p_allow_post boolean default false)
returns jsonb language plpgsql security definer set search_path='' as $$
declare j public.spms_trm_invoice_jobs%rowtype;v_lease uuid;
begin
 if not public.spms_trm_auth_worker_allowed() then raise exception 'Worker authentication failed';end if;
 -- Posting outcome after a lost worker is unknown and NEVER reclaimed.
 update public.spms_trm_invoice_jobs set status=case when status='posting' then 'unknown' else 'failed' end,
 status_message=case when status='posting' then 'Worker interrupted during posting. Verify in TRM; do not retry.' else 'Worker interrupted before posting. Cancel and request again if appropriate.' end,
 lease_id=null,lease_until=null,updated_at=now()
 where status in ('scanning','verifying','posting') and lease_until<now();
 -- Never post a stale or changed SPMS payment.
 update public.spms_trm_invoice_jobs set status='needs_review',status_message='SPMS payment changed or Admin authorization revoked',updated_at=now()
 where status in ('queued','approved') and (not public.spms_trm_payment_matches(payment_id,request_payload)
 or not public.spms_trm_user_is_admin(requested_by)
 or (status='approved' and not public.spms_trm_user_is_admin(approved_by)));
 select * into j from public.spms_trm_invoice_jobs
 where status='queued' or (coalesce(p_allow_post,false) and status='approved')
 order by case when status='approved' then 0 else 1 end,created_at limit 1 for update skip locked;
 if not found then return null;end if;
 v_lease=gen_random_uuid();
 update public.spms_trm_invoice_jobs set status=case when j.status='queued' then 'scanning' else 'verifying' end,
 lease_id=v_lease,lease_until=now()+interval '25 minutes',updated_at=now(),status_message='GitHub worker processing' where id=j.id;
 return jsonb_build_object('id',j.id,'lease_id',v_lease,'phase',case when j.status='queued' then 'scan' else 'post' end,'request',j.request_payload,'preview',j.preview);
end $$;
create or replace function public.spms_trm_auth_worker_begin_post(p_job_id uuid,p_lease_id uuid)
returns jsonb language plpgsql security definer set search_path='' as $$
declare j public.spms_trm_invoice_jobs%rowtype;
begin
 if not public.spms_trm_auth_worker_allowed() then raise exception 'Worker authentication failed';end if;
 select * into j from public.spms_trm_invoice_jobs where id=p_job_id for update;
 if not found or j.status<>'verifying' or j.lease_id is distinct from p_lease_id or j.lease_until<now() or j.approved_at is null or j.preview is null then raise exception 'Posting lease expired or not approved';end if;
 if not public.spms_trm_payment_matches(j.payment_id,j.request_payload) then raise exception 'SPMS payment changed';end if;
 if not public.spms_trm_user_is_admin(j.requested_by) or not public.spms_trm_user_is_admin(j.approved_by) then raise exception 'Admin authorization revoked';end if;
 if not exists(select 1 from public.spms_trm_worker_runtime where singleton and posting_enabled) then raise exception 'Live posting disabled';end if;
 -- Serialize and block a second supplier/reference attempt across payment IDs.
 perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(lower(trim(j.request_payload->>'supplier')) || ':' || lower(trim(j.request_payload->>'reference')),0));
 if exists(select 1 from public.spms_trm_invoice_jobs other where other.id<>j.id
  and other.status in ('posting','created','unknown')
  and lower(trim(other.request_payload->>'supplier'))=lower(trim(j.request_payload->>'supplier'))
  and lower(trim(other.request_payload->>'reference'))=lower(trim(j.request_payload->>'reference'))) then
  raise exception 'Existing posting attempt for this supplier/reference. Verify TRM.';
 end if;
 update public.spms_trm_invoice_jobs set status='posting',status_message='Posting intent recorded; do not manually retry',updated_at=now() where id=p_job_id;
 return jsonb_build_object('ok',true);
end $$;
create or replace function public.spms_trm_auth_worker_finish(p_job_id uuid,p_lease_id uuid,p_status text,p_message text,p_data jsonb default null,p_invoice_number text default null)
returns jsonb language plpgsql security definer set search_path='' as $$
declare j public.spms_trm_invoice_jobs%rowtype;
begin
 if not public.spms_trm_auth_worker_allowed() then raise exception 'Worker authentication failed';end if;
 select * into j from public.spms_trm_invoice_jobs where id=p_job_id for update;
 if not found or j.lease_id is distinct from p_lease_id or j.lease_until<now() then raise exception 'Worker lease expired';end if;
 if not ((j.status='scanning' and p_status in ('awaiting_approval','needs_review','failed')) or (j.status='verifying' and p_status in ('needs_review','failed')) or (j.status='posting' and p_status in ('created','unknown'))) then raise exception 'Invalid worker transition';end if;
 if p_status='awaiting_approval' and (p_data is null or p_data->>'engine' is distinct from 'python-v1' or p_data->>'exact' is distinct from 'true' or coalesce(p_data->>'fingerprint','') !~ '^[0-9a-f]{64}$' or jsonb_typeof(p_data->'folders') is distinct from 'array') then raise exception 'Preview required';end if;
 if p_status='created' and length(trim(coalesce(p_invoice_number,''))) not between 1 and 100 then raise exception 'Verified invoice number required';end if;
 if p_data is not null and pg_column_size(p_data)>500000 then raise exception 'Result too large';end if;
 update public.spms_trm_invoice_jobs set status=p_status,status_message=left(coalesce(p_message,''),1000),
 preview=case when p_status='awaiting_approval' then p_data else preview end,
 result=case when p_status='awaiting_approval' then result else p_data end,
 invoice_number=case when p_status='created' then p_invoice_number else invoice_number end,
 lease_id=null,lease_until=null,updated_at=now() where id=p_job_id;
 return jsonb_build_object('id',p_job_id,'status',p_status);
end $$;

-- Disable the old independent token entry points. Preserve all jobs and old
-- token configuration for audited rollback (not available to API users).
revoke all on function public.spms_trm_worker_heartbeat(text,text,boolean),
  public.spms_trm_worker_claim(text,boolean),
  public.spms_trm_worker_begin_post(text,uuid,uuid),
  public.spms_trm_worker_finish(text,uuid,uuid,text,text,jsonb,text)
from public, anon, authenticated;

-- Only a verified authenticated session for the designated worker can call these.
revoke all on function public.spms_trm_auth_worker_pending(boolean),
  public.spms_trm_auth_worker_heartbeat(text,boolean),
  public.spms_trm_auth_worker_claim(boolean),
  public.spms_trm_auth_worker_begin_post(uuid,uuid),
  public.spms_trm_auth_worker_finish(uuid,uuid,text,text,jsonb,text)
from public, anon, authenticated;
grant execute on function public.spms_trm_auth_worker_pending(boolean),
  public.spms_trm_auth_worker_heartbeat(text,boolean),
  public.spms_trm_auth_worker_claim(boolean),
  public.spms_trm_auth_worker_begin_post(uuid,uuid),
  public.spms_trm_auth_worker_finish(uuid,uuid,text,text,jsonb,text)
to authenticated;

update public.spms_trm_worker_runtime
set posting_enabled=false,state='not_configured',last_poll_at=null,last_login_at=null
where singleton;
commit;
notify pgrst, 'reload schema';

select exists(select 1 from public.spms_trm_worker_identity where singleton) as worker_login_configured,
       (select posting_enabled from public.spms_trm_worker_runtime where singleton) as posting_enabled,
       'AUTH WORKER MIGRATION OK - RUN HEALTH MODE' as next_step;
