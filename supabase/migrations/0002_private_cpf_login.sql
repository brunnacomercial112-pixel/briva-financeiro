-- BRIVA Financeiro 2.0 - Identificadores privados de login por CPF
-- O CPF nunca deve ser exposto por tabelas/views acessíveis pela API pública.
-- O HMAC e o fluxo de autenticação serão implementados em Edge Function usando segredo do servidor.

create schema if not exists private;
revoke all on schema private from public, anon, authenticated;

create table if not exists private.user_login_identifiers (
  user_id uuid primary key references auth.users(id) on delete cascade,
  cpf_hmac text not null unique,
  created_at timestamptz not null default now()
);

revoke all on private.user_login_identifiers from public, anon, authenticated;

-- Não armazenamos CPF em texto puro. A Edge Function calculará HMAC-SHA256
-- usando um segredo guardado em Supabase Secrets e fará a associação do usuário.
-- A autenticação deverá usar alias interno determinístico e não revelar se CPF existe.
