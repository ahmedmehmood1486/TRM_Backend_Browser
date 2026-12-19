-- RUN ONCE in SQL Editor after the queue migration.
-- Rotates the queue worker token; copy the result directly into GitHub Actions
-- secret SPMS_TRM_WORKER_TOKEN. Do not share or commit the returned value.
with token as (
  select replace(gen_random_uuid()::text,'-','') ||
         replace(gen_random_uuid()::text,'-','') as plaintext
), changed as (
  insert into public.spms_trm_worker_config(singleton, secret_sha256)
  select true,encode(sha256(convert_to(plaintext,'UTF8')),'hex') from token
  on conflict(singleton) do update set secret_sha256=excluded.secret_sha256
  returning singleton
)
select token.plaintext as github_worker_secret
from token cross join changed;
