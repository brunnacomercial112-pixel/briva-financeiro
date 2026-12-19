-- BRIVA Financeiro 2.0 — login por CPF
-- Armazena somente HMAC-SHA-256 do CPF; nunca o CPF em texto puro.
alter table public.profiles add column if not exists cpf_hash text;
create unique index if not exists profiles_cpf_hash_unique
  on public.profiles (cpf_hash) where cpf_hash is not null;

create table if not exists public.cpf_login_attempts (
  bucket_hash text primary key,
  window_started_at timestamptz not null default now(),
  attempts integer not null default 0
);
alter table public.cpf_login_attempts enable row level security;

create or replace function public.consume_cpf_login_attempt(p_bucket_hash text)
returns boolean language plpgsql security definer set search_path = ''
as $$
declare current_attempts integer;
begin
  insert into public.cpf_login_attempts(bucket_hash, window_started_at, attempts)
  values (p_bucket_hash, now(), 1)
  on conflict (bucket_hash) do update
    set attempts = case
      when public.cpf_login_attempts.window_started_at < now() - interval '15 minutes' then 1
      else public.cpf_login_attempts.attempts + 1 end,
    window_started_at = case
      when public.cpf_login_attempts.window_started_at < now() - interval '15 minutes' then now()
      else public.cpf_login_attempts.window_started_at end
  returning attempts into current_attempts;
  return current_attempts <= 8;
end;
$$;
revoke all on function public.consume_cpf_login_attempt(text) from public, anon, authenticated;
grant execute on function public.consume_cpf_login_attempt(text) to service_role;
revoke all on table public.cpf_login_attempts from public, anon, authenticated;
grant select, insert, update, delete on table public.cpf_login_attempts to service_role;
