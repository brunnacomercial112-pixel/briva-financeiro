# Login BRIVA por CPF

## Segurança
- Supabase Auth continua validando a senha e emitindo tokens.
- O CPF é normalizado e validado pelos dígitos verificadores.
- O banco armazena somente HMAC-SHA-256 do CPF em profiles.cpf_hash, nunca o CPF em texto puro.
- O segredo CPF_HMAC_SECRET fica somente nos secrets das Edge Functions.
- A busca CPF para e-mail ocorre exclusivamente no servidor; o e-mail não é retornado.
- CPF inexistente, usuário inativo e senha incorreta recebem a mesma mensagem.
- Há limite de 8 tentativas por combinação de CPF e IP em 15 minutos.
- A chave service_role nunca deve ir para navegador, Streamlit, repositório ou variáveis públicas.

## Arquivos
- Migration: supabase/migrations/0002_cpf_login.sql
- Login: supabase/functions/login-cpf/index.ts
- Vinculação administrativa: supabase/functions/set-user-cpf/index.ts

## Configuração
1. Execute 0002_cpf_login.sql no SQL Editor do projeto Supabase BRIVA em São Paulo.
2. Gere um segredo aleatório forte (32 bytes ou mais) e configure CPF_HMAC_SECRET nos secrets das Edge Functions.
3. Configure os secrets padrão SUPABASE_URL, SUPABASE_ANON_KEY e SUPABASE_SERVICE_ROLE_KEY. A service_role fica somente no servidor.
4. Faça deploy das funções login-cpf e set-user-cpf. A função login-cpf deve aceitar chamadas sem JWT; a validação da senha continua no Supabase Auth.
5. Com administrador autenticado, chame set-user-cpf com JSON contendo user_id (UUID do perfil) e cpf. Não coloque CPF em commits, logs ou conversas.
6. A interface chama login-cpf com CPF e senha e guarda a sessão com o SDK oficial do Supabase.

## Antes de produção
- A interface Streamlit antiga ainda usa senha compartilhada e Google Sheets; não passa a usar este login automaticamente.
- Recuperação de senha deve ocorrer por e-mail verificado ou outro canal verificado, nunca apenas pelo CPF.
- Configure CAPTCHA e limites adicionais no gateway antes de abrir o acesso público.
- Testar login válido, CPF inválido/não vinculado, senha errada, usuário inativo, CPF duplicado e limite de tentativas.
