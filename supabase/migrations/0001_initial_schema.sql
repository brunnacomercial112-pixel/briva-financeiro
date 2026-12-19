-- BRIVA Financeiro 2.0
-- Migration inicial: estrutura multiempresa e controle de acesso.
-- Executar somente em um projeto Supabase novo, após revisar e fazer backup dos dados antigos.
-- Não contém dados de clientes nem credenciais.

create extension if not exists pgcrypto;

create type public.tenant_kind as enum ('client', 'internal');
create type public.user_role as enum ('admin', 'supervisor', 'operator', 'consultant', 'viewer');
create type public.entry_type as enum ('income', 'expense', 'transfer');
create type public.entry_status as enum ('pending', 'paid', 'cancelled');
create type public.task_status as enum ('pending', 'in_progress', 'completed', 'cancelled');

create table public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  full_name text not null default '',
  email text not null,
  role public.user_role not null default 'operator',
  active boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table public.tenants (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  document text,
  kind public.tenant_kind not null default 'client',
  active boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table public.client_access (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.profiles(id) on delete cascade,
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  access_role public.user_role not null default 'operator',
  created_at timestamptz not null default now(),
  unique (user_id, tenant_id)
);

create table public.suppliers (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  name text not null,
  document text,
  phone text,
  email text,
  notes text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table public.bank_accounts (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  bank_name text not null,
  branch text,
  account_number text,
  opening_date date,
  opening_balance numeric(14,2) not null default 0,
  active boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table public.chart_of_accounts (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid references public.tenants(id) on delete cascade,
  code text,
  name text not null,
  entry_type public.entry_type not null,
  active boolean not null default true,
  created_at timestamptz not null default now()
);

create table public.cost_centers (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  name text not null,
  active boolean not null default true,
  created_at timestamptz not null default now(),
  unique (tenant_id, name)
);

create table public.financial_entries (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  bank_account_id uuid references public.bank_accounts(id) on delete set null,
  supplier_id uuid references public.suppliers(id) on delete set null,
  chart_account_id uuid references public.chart_of_accounts(id) on delete set null,
  cost_center_id uuid references public.cost_centers(id) on delete set null,
  entry_type public.entry_type not null,
  status public.entry_status not null default 'pending',
  description text not null,
  document_reference text,
  due_date date not null,
  paid_at date,
  amount numeric(14,2) not null check (amount > 0),
  import_key text,
  notes text,
  created_by uuid references public.profiles(id) on delete set null,
  updated_by uuid references public.profiles(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (tenant_id, import_key)
);

create table public.tasks (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid references public.tenants(id) on delete cascade,
  title text not null,
  description text,
  due_date date,
  status public.task_status not null default 'pending',
  assigned_to uuid references public.profiles(id) on delete set null,
  created_by uuid references public.profiles(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table public.service_catalog (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  description text,
  default_price numeric(14,2) not null default 0,
  active boolean not null default true,
  created_at timestamptz not null default now()
);

create table public.contracts (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  service_id uuid references public.service_catalog(id) on delete set null,
  description text not null,
  monthly_fee numeric(14,2) not null default 0,
  starts_on date not null,
  ends_on date,
  active boolean not null default true,
  notes text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table public.billings (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  contract_id uuid references public.contracts(id) on delete set null,
  description text not null,
  billing_kind text not null check (billing_kind in ('monthly', 'additional')),
  reference_month date,
  due_date date not null,
  paid_at date,
  amount numeric(14,2) not null check (amount >= 0),
  status public.entry_status not null default 'pending',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table public.audit_events (
  id bigint generated always as identity primary key,
  tenant_id uuid references public.tenants(id) on delete set null,
  actor_id uuid references public.profiles(id) on delete set null,
  action text not null,
  table_name text not null,
  record_id text,
  details jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index financial_entries_tenant_due_idx on public.financial_entries (tenant_id, due_date);
create index financial_entries_tenant_status_idx on public.financial_entries (tenant_id, status);
create index tasks_tenant_due_idx on public.tasks (tenant_id, due_date);
create index billings_tenant_due_idx on public.billings (tenant_id, due_date);
create index audit_events_tenant_created_idx on public.audit_events (tenant_id, created_at desc);

create or replace function public.is_admin()
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  select exists (
    select 1 from public.profiles p
    where p.id = auth.uid() and p.active = true and p.role = 'admin'
  );
$$;

create or replace function public.can_access_tenant(target_tenant uuid)
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  select public.is_admin() or exists (
    select 1 from public.client_access ca
    join public.profiles p on p.id = ca.user_id
    join public.tenants t on t.id = ca.tenant_id
    where ca.user_id = auth.uid()
      and ca.tenant_id = target_tenant
      and p.active = true
      and t.active = true
  );
$$;

create or replace function public.can_manage_tenant(target_tenant uuid)
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  select public.is_admin() or exists (
    select 1 from public.client_access ca
    join public.profiles p on p.id = ca.user_id
    join public.tenants t on t.id = ca.tenant_id
    where ca.user_id = auth.uid()
      and ca.tenant_id = target_tenant
      and p.active = true
      and t.active = true
      and ca.access_role in ('admin', 'supervisor', 'operator')
  );
$$;

create or replace function public.set_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

create or replace function public.create_profile_for_auth_user()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  insert into public.profiles (id, full_name, email)
  values (
    new.id,
    coalesce(new.raw_user_meta_data ->> 'full_name', ''),
    coalesce(new.email, '')
  )
  on conflict (id) do nothing;
  return new;
end;
$$;

create trigger on_auth_user_created
after insert on auth.users
for each row execute procedure public.create_profile_for_auth_user();

do $$
declare
  t text;
begin
  foreach t in array array['profiles','tenants','suppliers','bank_accounts','chart_of_accounts',
    'cost_centers','financial_entries','tasks','service_catalog','contracts','billings','audit_events']
  loop
    execute format('create trigger set_%I_updated_at before update on public.%I for each row execute procedure public.set_updated_at()', t, t);
  end loop;
end;
$$;

alter table public.profiles enable row level security;
alter table public.tenants enable row level security;
alter table public.client_access enable row level security;
alter table public.suppliers enable row level security;
alter table public.bank_accounts enable row level security;
alter table public.chart_of_accounts enable row level security;
alter table public.cost_centers enable row level security;
alter table public.financial_entries enable row level security;
alter table public.tasks enable row level security;
alter table public.service_catalog enable row level security;
alter table public.contracts enable row level security;
alter table public.billings enable row level security;
alter table public.audit_events enable row level security;

create policy "profiles_read_self_or_admin" on public.profiles
for select to authenticated using (id = auth.uid() or public.is_admin());
create policy "profiles_admin_manage" on public.profiles
for all to authenticated using (public.is_admin()) with check (public.is_admin());

create policy "tenants_read_authorized" on public.tenants
for select to authenticated using (public.can_access_tenant(id));
create policy "tenants_admin_manage" on public.tenants
for all to authenticated using (public.is_admin()) with check (public.is_admin());

create policy "client_access_read_self_or_admin" on public.client_access
for select to authenticated using (user_id = auth.uid() or public.is_admin());
create policy "client_access_admin_manage" on public.client_access
for all to authenticated using (public.is_admin()) with check (public.is_admin());

create policy "suppliers_access" on public.suppliers
for all to authenticated using (public.can_access_tenant(tenant_id))
with check (public.can_manage_tenant(tenant_id));
create policy "bank_accounts_access" on public.bank_accounts
for all to authenticated using (public.can_access_tenant(tenant_id))
with check (public.can_manage_tenant(tenant_id));
create policy "chart_accounts_read" on public.chart_of_accounts
for select to authenticated using (tenant_id is null or public.can_access_tenant(tenant_id));
create policy "chart_accounts_manage" on public.chart_of_accounts
for all to authenticated using (tenant_id is not null and public.can_access_tenant(tenant_id))
with check (tenant_id is not null and public.can_manage_tenant(tenant_id));
create policy "cost_centers_access" on public.cost_centers
for all to authenticated using (public.can_access_tenant(tenant_id))
with check (public.can_manage_tenant(tenant_id));
create policy "financial_entries_access" on public.financial_entries
for all to authenticated using (public.can_access_tenant(tenant_id))
with check (public.can_manage_tenant(tenant_id));
create policy "tasks_access" on public.tasks
for all to authenticated using (tenant_id is null or public.can_access_tenant(tenant_id))
with check (tenant_id is null or public.can_manage_tenant(tenant_id));
create policy "service_catalog_read" on public.service_catalog
for select to authenticated using (true);
create policy "service_catalog_admin_manage" on public.service_catalog
for all to authenticated using (public.is_admin()) with check (public.is_admin());
create policy "contracts_access" on public.contracts
for all to authenticated using (public.can_access_tenant(tenant_id))
with check (public.can_manage_tenant(tenant_id));
create policy "billings_access" on public.billings
for all to authenticated using (public.can_access_tenant(tenant_id))
with check (public.can_manage_tenant(tenant_id));
create policy "audit_read_admin" on public.audit_events
for select to authenticated using (public.is_admin() or public.can_access_tenant(tenant_id));
create policy "audit_insert_authorized" on public.audit_events
for insert to authenticated with check (actor_id = auth.uid() and (tenant_id is null or public.can_access_tenant(tenant_id)));

-- IMPORTANTE: depois do primeiro cadastro via Supabase Auth, promova manualmente
-- o usuário administrador executando no SQL Editor, substituindo o e-mail:
-- update public.profiles set role = 'admin' where email = 'SEU_EMAIL';
-- Em seguida, crie os tenants e conceda acessos em client_access.
