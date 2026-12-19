-- SPMS TRM Python background invoice queue (Admin-only). Run as the Supabase project database administrator.
-- Does not change existing payment tables or the existing payment status constraint.
begin;
create table if not exists public.spms_trm_invoice_jobs (
  id uuid primary key default gen_random_uuid(),
  payment_id uuid not null,
  requested_by uuid not null,
  request_payload jsonb not null,
  status text not null default 'queued' check(status in ('queued','scanning','awaiting_approval','approved','verifying','posting','created','needs_review','failed','unknown','cancelled')),
  preview jsonb,
  result jsonb,
  status_message text,
  invoice_number text,
  approved_by uuid,
  approved_at timestamptz,
  lease_id uuid,
  lease_until timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create unique index if not exists spms_trm_one_active_job_per_payment on public.spms_trm_invoice_jobs(payment_id) where status <> 'cancelled';
create index if not exists spms_trm_jobs_queue_idx on public.spms_trm_invoice_jobs(status,created_at);
create table if not exists public.spms_trm_worker_config (
  singleton boolean primary key check(singleton),
  secret_sha256 text not null check(secret_sha256 ~ '^[0-9a-f]{64}$')
);
create table if not exists public.spms_trm_worker_runtime (
  singleton boolean primary key check(singleton),
  last_poll_at timestamptz,
  last_login_at timestamptz,
  posting_enabled boolean not null default false,
  state text not null default 'not_configured'
);
insert into public.spms_trm_worker_runtime(singleton) values(true) on conflict do nothing;
update public.spms_trm_worker_runtime set posting_enabled=false,state='not_configured',last_poll_at=null,last_login_at=null where singleton;
-- A prior Node.js preview must be rescanned before approval in the Python version.
update public.spms_trm_invoice_jobs set status='needs_review',status_message='Backend upgrade: cancel this unposted legacy preview and request a new scan.', updated_at=now()
where status in ('awaiting_approval','approved') and preview->>'engine' is distinct from 'python-v1';
alter table public.spms_trm_invoice_jobs enable row level security;
alter table public.spms_trm_worker_config enable row level security;
alter table public.spms_trm_worker_runtime enable row level security;
revoke all on public.spms_trm_invoice_jobs, public.spms_trm_worker_config, public.spms_trm_worker_runtime from anon, authenticated;
grant select on public.spms_trm_invoice_jobs to authenticated;
create or replace function public.spms_trm_has_access()
returns boolean language sql stable security definer set search_path='' as $$
  select exists(select 1 from public.spms_users u where u.id=auth.uid() and u.is_active is true and lower(trim(u.role))='admin')
$$;
revoke all on function public.spms_trm_has_access() from public, anon;
grant execute on function public.spms_trm_has_access() to authenticated;
drop policy if exists spms_trm_jobs_read on public.spms_trm_invoice_jobs;
create policy spms_trm_jobs_read on public.spms_trm_invoice_jobs for select to authenticated using (public.spms_trm_has_access());

create or replace function public.spms_trm_user_is_admin(p_user uuid)
returns boolean language sql stable security definer set search_path='' as $$
 select exists(select 1 from public.spms_users u where u.id=p_user and u.is_active is true and lower(trim(u.role))='admin')
$$;
revoke all on function public.spms_trm_user_is_admin(uuid) from public, anon, authenticated;

create or replace function public.spms_trm_job_owner(p_user uuid)
returns boolean language sql stable security definer set search_path='' as $$
  select public.spms_trm_has_access()
$$;
revoke all on function public.spms_trm_job_owner(uuid) from public, anon, authenticated;

create or replace function public.spms_trm_payment_matches(p_payment_id uuid,p_request jsonb)
returns boolean language sql stable security definer set search_path='' as $$
 select exists(select 1 from public.spms_payment_requests p where p.id=p_payment_id
  and p.status='Paid' and p.currency=p_request->>'currency'
  and p.company=p_request->>'company' and p.vendor=p_request->>'vendor'
  and (p.amount*100)::numeric = (p_request->>'requestedAmount')::numeric)
$$;
revoke all on function public.spms_trm_payment_matches(uuid,jsonb) from public, anon, authenticated;

create or replace function public.spms_trm_enqueue(p_request jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
 v_payment uuid; v_total numeric; v_amount numeric; v_bank numeric; v_fees numeric; v_id uuid; v_line jsonb;
begin
 if not public.spms_trm_has_access() then raise exception 'SPMS Admin access required'; end if;
 if p_request is null or pg_catalog.pg_column_size(p_request)>500000 or p_request->>'source' is distinct from 'SPMS' or p_request->>'version' is distinct from '1' then raise exception 'Invalid invoice request';end if;
 if coalesce(p_request->>'paymentId','') !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' then raise exception 'Invalid payment ID';end if;
 v_payment=(p_request->>'paymentId')::uuid;
 if coalesce(p_request->>'requestedAmount','') !~ '^[0-9]{1,12}$' or coalesce(p_request->>'bankDebit','') !~ '^[0-9]{1,12}$' or coalesce(p_request->>'charges','') !~ '^[0-9]{1,12}$' then raise exception 'Invalid request amounts';end if;
 v_amount=(p_request->>'requestedAmount')::numeric;v_bank=(p_request->>'bankDebit')::numeric;v_fees=(p_request->>'charges')::numeric;
 if v_amount<=0 or v_amount>100000000000 or v_bank<=0 or v_bank+v_fees>100000000000 then raise exception 'Invalid invoice amount';end if;
 if not public.spms_trm_payment_matches(v_payment,p_request) then raise exception 'Payment must still be Paid and match company, vendor, currency and amount';end if;
 if coalesce(p_request->>'currency','') not in ('GBP','SAR','USD','EUR','AED','PKR','CAD','AUD','QAR','OMR','KWD','BHD','CHF','JPY','INR','TRY','THB','IDR') then raise exception 'Unsupported currency';end if;
 if p_request->>'currency'='GBP' and v_bank<>v_amount then raise exception 'GBP principal must equal source payment';end if;
 if length(trim(coalesce(p_request->>'reference',''))) not between 1 and 180 or length(trim(coalesce(p_request->>'supplier',''))) not between 1 and 200 or length(trim(coalesce(p_request->>'bankDescription',''))) not between 1 and 5000 or (v_fees>0 and length(trim(coalesce(p_request->>'chargesDescription',''))) not between 1 and 5000) then raise exception 'Missing invoice reference, supplier or statement descriptions';end if;
 if coalesce(p_request->>'date','') !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' then raise exception 'Invalid post date';end if;
 perform (p_request->>'date')::date;
 if jsonb_typeof(p_request->'lines') is distinct from 'array' then raise exception 'Payment lines required';end if;
 if jsonb_array_length(p_request->'lines') not between 1 and 1000 then raise exception 'Use 1 to 1000 payment lines';end if;
 v_total=0;
 for v_line in select value from jsonb_array_elements(p_request->'lines') loop
  if coalesce(v_line->>'folder','') !~ '^[A-Za-z0-9 -]{1,60}$' or coalesce(v_line->>'amount','') !~ '^[0-9]{1,12}$' or (v_line->>'amount')::numeric<=0 then raise exception 'Invalid folder line';end if;
  v_total=v_total+(v_line->>'amount')::numeric;
 end loop;
 if v_total<>v_amount then raise exception 'Folder total must equal the Paid request amount exactly';end if;
 insert into public.spms_trm_invoice_jobs(payment_id,requested_by,request_payload,status_message) values(v_payment,auth.uid(),p_request,'Queued for GitHub worker') returning id into v_id;
 return jsonb_build_object('id',v_id,'status','queued');
exception when unique_violation then raise exception 'A trade invoice request already exists for this payment. Review its status instead of duplicating it.';
end $$;

create or replace function public.spms_trm_approve(p_job_id uuid)
returns jsonb language plpgsql security definer set search_path='' as $$
declare j public.spms_trm_invoice_jobs%rowtype;
begin
 select * into j from public.spms_trm_invoice_jobs where id=p_job_id for update;
 if not found or not public.spms_trm_job_owner(j.requested_by) then raise exception 'Not authorized';end if;
 if j.status<>'awaiting_approval' or j.preview is null or j.preview->>'engine' is distinct from 'python-v1' or j.preview->>'exact' is distinct from 'true' or coalesce(j.preview->>'fingerprint','') !~ '^[0-9a-f]{64}$' then raise exception 'Request not ready for approval';end if;
 if not public.spms_trm_user_is_admin(j.requested_by) then raise exception 'Original requester no longer has Admin access';end if;
 if not exists(select 1 from public.spms_trm_worker_runtime where singleton and posting_enabled) then raise exception 'Posting is disabled. Review the preview without approving.';end if;
 if not public.spms_trm_payment_matches(j.payment_id,j.request_payload) then raise exception 'SPMS payment has changed';end if;
 update public.spms_trm_invoice_jobs set status='approved',approved_by=auth.uid(),approved_at=now(),updated_at=now(),status_message='Approved; queued for verified posting' where id=p_job_id;
 return jsonb_build_object('id',p_job_id,'status','approved');
end $$;
create or replace function public.spms_trm_cancel(p_job_id uuid)
returns jsonb language plpgsql security definer set search_path='' as $$
declare j public.spms_trm_invoice_jobs%rowtype;
begin
 select * into j from public.spms_trm_invoice_jobs where id=p_job_id for update;
 if not found or not public.spms_trm_job_owner(j.requested_by) then raise exception 'Not authorized';end if;
 if j.status not in ('queued','awaiting_approval','approved','needs_review','failed') then raise exception 'Cannot cancel a running, posted or uncertain invoice';end if;
 update public.spms_trm_invoice_jobs set status='cancelled', updated_at=now(),status_message='Cancelled before posting' where id=p_job_id;
 return jsonb_build_object('id',p_job_id,'status','cancelled');
end $$;
create or replace function public.spms_trm_worker_status()
returns jsonb language plpgsql security definer set search_path='' as $$
begin
 if not public.spms_trm_has_access() then raise exception 'SPMS Admin access required';end if;
 return (select jsonb_build_object('last_poll_at',last_poll_at,'last_login_at',last_login_at,'posting_enabled',posting_enabled,'state',state) from public.spms_trm_worker_runtime where singleton);
end $$;
revoke all on function public.spms_trm_enqueue(jsonb), public.spms_trm_approve(uuid), public.spms_trm_cancel(uuid), public.spms_trm_worker_status() from public, anon;
grant execute on function public.spms_trm_enqueue(jsonb), public.spms_trm_approve(uuid), public.spms_trm_cancel(uuid), public.spms_trm_worker_status() to authenticated;

-- Worker uses a high-entropy independent secret, not the Supabase service-role key.
create or replace function public.spms_trm_token_valid(p_token text)
returns boolean language sql stable security definer set search_path='' as $$
 select length(coalesce(p_token,'')) between 32 and 256 and exists(select 1 from public.spms_trm_worker_config where singleton and secret_sha256=encode(sha256(convert_to(p_token,'UTF8')),'hex'))
$$;
revoke all on function public.spms_trm_token_valid(text) from public, anon, authenticated;

create or replace function public.spms_trm_worker_heartbeat(p_token text,p_state text,p_posting boolean)
returns jsonb language plpgsql security definer set search_path='' as $$
begin
 if not public.spms_trm_token_valid(p_token) then raise exception 'Worker authentication failed';end if;
 if p_state not in ('polling','idle','authenticated','processing','stopped','login_failed') then raise exception 'Invalid heartbeat';end if;
 update public.spms_trm_worker_runtime set last_poll_at=now(),last_login_at=case when p_state='authenticated' then now() else last_login_at end,state=p_state,posting_enabled=coalesce(p_posting,false) where singleton;
 return jsonb_build_object('ok',true);
end $$;
create or replace function public.spms_trm_worker_claim(p_token text,p_allow_post boolean default false)
returns jsonb language plpgsql security definer set search_path='' as $$
declare j public.spms_trm_invoice_jobs%rowtype;v_lease uuid;
begin
 if not public.spms_trm_token_valid(p_token) then raise exception 'Worker authentication failed';end if;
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
create or replace function public.spms_trm_worker_begin_post(p_token text,p_job_id uuid,p_lease_id uuid)
returns jsonb language plpgsql security definer set search_path='' as $$
declare j public.spms_trm_invoice_jobs%rowtype;
begin
 if not public.spms_trm_token_valid(p_token) then raise exception 'Worker authentication failed';end if;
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
create or replace function public.spms_trm_worker_finish(p_token text,p_job_id uuid,p_lease_id uuid,p_status text,p_message text,p_data jsonb default null,p_invoice_number text default null)
returns jsonb language plpgsql security definer set search_path='' as $$
declare j public.spms_trm_invoice_jobs%rowtype;
begin
 if not public.spms_trm_token_valid(p_token) then raise exception 'Worker authentication failed';end if;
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
revoke all on function public.spms_trm_worker_heartbeat(text,text,boolean), public.spms_trm_worker_claim(text,boolean), public.spms_trm_worker_begin_post(text,uuid,uuid), public.spms_trm_worker_finish(text,uuid,uuid,text,text,jsonb,text) from public;
grant execute on function public.spms_trm_worker_heartbeat(text,text,boolean), public.spms_trm_worker_claim(text,boolean), public.spms_trm_worker_begin_post(text,uuid,uuid), public.spms_trm_worker_finish(text,uuid,uuid,text,text,jsonb,text) to anon,authenticated;
commit;

-- Worker token configuration is intentionally separate. In SQL Editor after this migration:
-- INSERT INTO public.spms_trm_worker_config(singleton,secret_sha256)
-- VALUES (true, 'PASTE_64_CHARACTER_SHA256_DIGEST_HERE')
-- ON CONFLICT (singleton) DO UPDATE SET secret_sha256=excluded.secret_sha256;
-- The plaintext token belongs only in GitHub Actions Secrets, not in committed code or this SQL.
