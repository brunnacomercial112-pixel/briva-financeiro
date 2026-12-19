-- BRIVA Financeiro 2.0 — perfis reutilizáveis e permissões individuais
-- Migration aditiva: preserva os dados existentes e não altera a branch main.
-- Aplicar somente depois de revisar o SQL e confirmar backup.

alter table public.client_access
  add column if not exists permission_profile_id uuid;

create table if not exists public.permission_profiles (
  id uuid primary key default gen_random_uuid(),
  name text not null unique,
  description text,
  is_system boolean not null default false,
  created_by uuid references public.profiles(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

do $
begin
  if not exists (
    select 1 from pg_constraint
    where conname = 'client_access_permission_profile_fk'
      and conrelid = 'public.client_access'::regclass
  ) then
    alter table public.client_access
      add constraint client_access_permission_profile_fk
      foreign key (permission_profile_id)
      references public.permission_profiles(id)
      on delete set null;
  end if;
end;
$;

create table if not exists public.permission_profile_permissions (
  profile_id uuid not null references public.permission_profiles(id) on delete cascade,
  module text not null,
  action text not null,
  allowed boolean not null default true,
  created_at timestamptz not null default now(),
  primary key (profile_id, module, action),
  constraint permission_profile_permissions_module_check
    check (module in (
      'dashboard','financial_entries','bank_accounts','suppliers',
      'chart_of_accounts','cost_centers','tasks','reports',
      'contracts','billings','audit_events'
    )),
  constraint permission_profile_permissions_action_check
    check (action in ('view','create','update','delete'))
);

create table if not exists public.user_permission_overrides (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.profiles(id) on delete cascade,
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  module text not null,
  action text not null,
  allowed boolean not null,
  created_by uuid references public.profiles(id) on delete set null,
  created_at timestamptz not null default now(),
  unique (user_id, tenant_id, module, action),
  constraint user_permission_overrides_module_check
    check (module in (
      'dashboard','financial_entries','bank_accounts','suppliers',
      'chart_of_accounts','cost_centers','tasks','reports',
      'contracts','billings','audit_events'
    )),
  constraint user_permission_overrides_action_check
    check (action in ('view','create','update','delete'))
);

create index if not exists user_permission_overrides_user_tenant_idx
  on public.user_permission_overrides(user_id, tenant_id);

drop trigger if exists set_permission_profiles_updated_at on public.permission_profiles;
create trigger set_permission_profiles_updated_at
before update on public.permission_profiles
for each row execute procedure public.set_updated_at();

alter table public.permission_profiles enable row level security;
alter table public.permission_profile_permissions enable row level security;
alter table public.user_permission_overrides enable row level security;

-- Perfis padrão. Podem ser ajustados pelo administrador e usados como base
-- para criar outros perfis personalizados.
insert into public.permission_profiles (name, description, is_system)
values
  ('Executor', 'Executa rotinas financeiras nos clientes autorizados.', true),
  ('Conferente', 'Consulta e confere informações, sem alterar registros financeiros.', true)
on conflict (name) do nothing;

-- Permissões iniciais do Executor.
insert into public.permission_profile_permissions (profile_id, module, action, allowed)
select pp.id, v.module, v.action, true
from public.permission_profiles pp
cross join (values
  ('dashboard','view'),
  ('financial_entries','view'),
  ('financial_entries','create'),
  ('financial_entries','update'),
  ('bank_accounts','view'),
  ('suppliers','view'),
  ('suppliers','create'),
  ('suppliers','update'),
  ('chart_of_accounts','view'),
  ('cost_centers','view'),
  ('tasks','view'),
  ('tasks','create'),
  ('tasks','update'),
  ('reports','view')
) as v(module, action)
where pp.name = 'Executor'
on conflict (profile_id, module, action) do nothing;

-- Permissões iniciais do Conferente: consulta, sem inclusão, edição ou exclusão.
insert into public.permission_profile_permissions (profile_id, module, action, allowed)
select pp.id, v.module, 'view', true
from public.permission_profiles pp
cross join (values
  ('dashboard'),
  ('financial_entries'),
  ('bank_accounts'),
  ('suppliers'),
  ('chart_of_accounts'),
  ('cost_centers'),
  ('tasks'),
  ('reports')
) as v(module)
where pp.name = 'Conferente'
on conflict (profile_id, module, action) do nothing;

-- Migra atribuições antigas para os perfis equivalentes, sem sobrescrever
-- uma escolha de perfil que já tenha sido feita.
update public.client_access ca
set permission_profile_id = pp.id
from public.permission_profiles pp
where ca.permission_profile_id is null
  and (
    (ca.access_role = 'operator' and pp.name = 'Executor')
    or (ca.access_role = 'viewer' and pp.name = 'Conferente')
  );

create or replace function public.can_perform(
  target_tenant uuid,
  target_module text,
  target_action text
)
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  select public.is_admin() or exists (
    select 1
    from public.client_access ca
    join public.profiles p on p.id = ca.user_id
    join public.tenants t on t.id = ca.tenant_id
    where ca.user_id = auth.uid()
      and ca.tenant_id = target_tenant
      and p.active = true
      and t.active = true
      and coalesce(
        (
          select upo.allowed
          from public.user_permission_overrides upo
          where upo.user_id = ca.user_id
            and upo.tenant_id = ca.tenant_id
            and upo.module = target_module
            and upo.action = target_action
        ),
        (
          select ppp.allowed
          from public.permission_profile_permissions ppp
          where ppp.profile_id = ca.permission_profile_id
            and ppp.module = target_module
            and ppp.action = target_action
        ),
        false
      ) = true
  );
$$;

-- Leitura das definições: administrador ou funcionário ao qual o perfil foi atribuído.
drop policy if exists permission_profiles_read_assigned on public.permission_profiles;
create policy permission_profiles_read_assigned
on public.permission_profiles for select to authenticated
using (
  public.is_admin()
  or exists (
    select 1 from public.client_access ca
    where ca.user_id = auth.uid()
      and ca.permission_profile_id = permission_profiles.id
  )
);
drop policy if exists permission_profiles_admin_manage on public.permission_profiles;
create policy permission_profiles_admin_manage
on public.permission_profiles for all to authenticated
using (public.is_admin()) with check (public.is_admin());

drop policy if exists permission_profile_permissions_read_assigned on public.permission_profile_permissions;
create policy permission_profile_permissions_read_assigned
on public.permission_profile_permissions for select to authenticated
using (
  public.is_admin()
  or exists (
    select 1 from public.client_access ca
    where ca.user_id = auth.uid()
      and ca.permission_profile_id = permission_profile_permissions.profile_id
  )
);
drop policy if exists permission_profile_permissions_admin_manage on public.permission_profile_permissions;
create policy permission_profile_permissions_admin_manage
on public.permission_profile_permissions for all to authenticated
using (public.is_admin()) with check (public.is_admin());

drop policy if exists user_permission_overrides_read_self_or_admin on public.user_permission_overrides;
create policy user_permission_overrides_read_self_or_admin
on public.user_permission_overrides for select to authenticated
using (user_id = auth.uid() or public.is_admin());
drop policy if exists user_permission_overrides_admin_manage on public.user_permission_overrides;
create policy user_permission_overrides_admin_manage
on public.user_permission_overrides for all to authenticated
using (public.is_admin()) with check (public.is_admin());

-- Substitui as permissões genéricas por controles por módulo e ação.
drop policy if exists suppliers_access on public.suppliers;
drop policy if exists suppliers_read on public.suppliers;
create policy suppliers_read on public.suppliers for select to authenticated
using (public.can_perform(tenant_id, 'suppliers', 'view'));
drop policy if exists suppliers_insert on public.suppliers;
create policy suppliers_insert on public.suppliers for insert to authenticated
with check (public.can_perform(tenant_id, 'suppliers', 'create'));
drop policy if exists suppliers_update on public.suppliers;
create policy suppliers_update on public.suppliers for update to authenticated
using (public.can_perform(tenant_id, 'suppliers', 'update'))
with check (public.can_perform(tenant_id, 'suppliers', 'update'));
drop policy if exists suppliers_delete on public.suppliers;
create policy suppliers_delete on public.suppliers for delete to authenticated
using (public.can_perform(tenant_id, 'suppliers', 'delete'));

drop policy if exists bank_accounts_access on public.bank_accounts;
drop policy if exists bank_accounts_read on public.bank_accounts;
create policy bank_accounts_read on public.bank_accounts for select to authenticated
using (public.can_perform(tenant_id, 'bank_accounts', 'view'));
drop policy if exists bank_accounts_insert on public.bank_accounts;
create policy bank_accounts_insert on public.bank_accounts for insert to authenticated
with check (public.can_perform(tenant_id, 'bank_accounts', 'create'));
drop policy if exists bank_accounts_update on public.bank_accounts;
create policy bank_accounts_update on public.bank_accounts for update to authenticated
using (public.can_perform(tenant_id, 'bank_accounts', 'update'))
with check (public.can_perform(tenant_id, 'bank_accounts', 'update'));
drop policy if exists bank_accounts_delete on public.bank_accounts;
create policy bank_accounts_delete on public.bank_accounts for delete to authenticated
using (public.can_perform(tenant_id, 'bank_accounts', 'delete'));

drop policy if exists chart_accounts_read on public.chart_of_accounts;
drop policy if exists chart_accounts_manage on public.chart_of_accounts;
drop policy if exists chart_accounts_read on public.chart_of_accounts;
create policy chart_accounts_read on public.chart_of_accounts for select to authenticated
using (
  (tenant_id is null and public.is_admin())
  or (tenant_id is not null and public.can_perform(tenant_id, 'chart_of_accounts', 'view'))
);
drop policy if exists chart_accounts_insert on public.chart_of_accounts;
create policy chart_accounts_insert on public.chart_of_accounts for insert to authenticated
with check (tenant_id is not null and public.can_perform(tenant_id, 'chart_of_accounts', 'create'));
drop policy if exists chart_accounts_update on public.chart_of_accounts;
create policy chart_accounts_update on public.chart_of_accounts for update to authenticated
using (tenant_id is not null and public.can_perform(tenant_id, 'chart_of_accounts', 'update'))
with check (tenant_id is not null and public.can_perform(tenant_id, 'chart_of_accounts', 'update'));
drop policy if exists chart_accounts_delete on public.chart_of_accounts;
create policy chart_accounts_delete on public.chart_of_accounts for delete to authenticated
using (tenant_id is not null and public.can_perform(tenant_id, 'chart_of_accounts', 'delete'));

drop policy if exists cost_centers_access on public.cost_centers;
drop policy if exists cost_centers_read on public.cost_centers;
create policy cost_centers_read on public.cost_centers for select to authenticated
using (public.can_perform(tenant_id, 'cost_centers', 'view'));
drop policy if exists cost_centers_insert on public.cost_centers;
create policy cost_centers_insert on public.cost_centers for insert to authenticated
with check (public.can_perform(tenant_id, 'cost_centers', 'create'));
drop policy if exists cost_centers_update on public.cost_centers;
create policy cost_centers_update on public.cost_centers for update to authenticated
using (public.can_perform(tenant_id, 'cost_centers', 'update'))
with check (public.can_perform(tenant_id, 'cost_centers', 'update'));
drop policy if exists cost_centers_delete on public.cost_centers;
create policy cost_centers_delete on public.cost_centers for delete to authenticated
using (public.can_perform(tenant_id, 'cost_centers', 'delete'));

drop policy if exists financial_entries_access on public.financial_entries;
drop policy if exists financial_entries_read on public.financial_entries;
create policy financial_entries_read on public.financial_entries for select to authenticated
using (public.can_perform(tenant_id, 'financial_entries', 'view'));
drop policy if exists financial_entries_insert on public.financial_entries;
create policy financial_entries_insert on public.financial_entries for insert to authenticated
with check (public.can_perform(tenant_id, 'financial_entries', 'create'));
drop policy if exists financial_entries_update on public.financial_entries;
create policy financial_entries_update on public.financial_entries for update to authenticated
using (public.can_perform(tenant_id, 'financial_entries', 'update'))
with check (public.can_perform(tenant_id, 'financial_entries', 'update'));
drop policy if exists financial_entries_delete on public.financial_entries;
create policy financial_entries_delete on public.financial_entries for delete to authenticated
using (public.can_perform(tenant_id, 'financial_entries', 'delete'));

drop policy if exists tasks_access on public.tasks;
drop policy if exists tasks_read on public.tasks;
create policy tasks_read on public.tasks for select to authenticated
using (tenant_id is not null and public.can_perform(tenant_id, 'tasks', 'view'));
drop policy if exists tasks_insert on public.tasks;
create policy tasks_insert on public.tasks for insert to authenticated
with check (tenant_id is not null and public.can_perform(tenant_id, 'tasks', 'create'));
drop policy if exists tasks_update on public.tasks;
create policy tasks_update on public.tasks for update to authenticated
using (tenant_id is not null and public.can_perform(tenant_id, 'tasks', 'update'))
with check (tenant_id is not null and public.can_perform(tenant_id, 'tasks', 'update'));
drop policy if exists tasks_delete on public.tasks;
create policy tasks_delete on public.tasks for delete to authenticated
using (tenant_id is not null and public.can_perform(tenant_id, 'tasks', 'delete'));

drop policy if exists contracts_access on public.contracts;
drop policy if exists contracts_read on public.contracts;
create policy contracts_read on public.contracts for select to authenticated
using (public.can_perform(tenant_id, 'contracts', 'view'));
drop policy if exists contracts_insert on public.contracts;
create policy contracts_insert on public.contracts for insert to authenticated
with check (public.can_perform(tenant_id, 'contracts', 'create'));
drop policy if exists contracts_update on public.contracts;
create policy contracts_update on public.contracts for update to authenticated
using (public.can_perform(tenant_id, 'contracts', 'update'))
with check (public.can_perform(tenant_id, 'contracts', 'update'));
drop policy if exists contracts_delete on public.contracts;
create policy contracts_delete on public.contracts for delete to authenticated
using (public.can_perform(tenant_id, 'contracts', 'delete'));

drop policy if exists billings_access on public.billings;
drop policy if exists billings_read on public.billings;
create policy billings_read on public.billings for select to authenticated
using (public.can_perform(tenant_id, 'billings', 'view'));
drop policy if exists billings_insert on public.billings;
create policy billings_insert on public.billings for insert to authenticated
with check (public.can_perform(tenant_id, 'billings', 'create'));
drop policy if exists billings_update on public.billings;
create policy billings_update on public.billings for update to authenticated
using (public.can_perform(tenant_id, 'billings', 'update'))
with check (public.can_perform(tenant_id, 'billings', 'update'));
drop policy if exists billings_delete on public.billings;
create policy billings_delete on public.billings for delete to authenticated
using (public.can_perform(tenant_id, 'billings', 'delete'));

drop policy if exists audit_read_admin on public.audit_events;
drop policy if exists audit_read_admin on public.audit_events;
create policy audit_read_admin on public.audit_events for select to authenticated
using (public.is_admin() or (tenant_id is not null and public.can_perform(tenant_id, 'audit_events', 'view')));

comment on table public.permission_profiles is
  'Perfis reutilizáveis de permissões, como Executor e Conferente.';
comment on table public.user_permission_overrides is
  'Exceções individuais por funcionário, cliente, módulo e ação. A exceção prevalece sobre o perfil.';
comment on function public.can_perform(uuid, text, text) is
  'Verifica acesso ao cliente e permissão efetiva; exceção individual prevalece sobre o perfil atribuído.';
