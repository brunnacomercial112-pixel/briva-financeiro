import { createClient } from "https://esm.sh/@supabase/supabase-js@2";

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};
function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { ...corsHeaders, "Content-Type": "application/json" } });
}
function normalizeCpf(value: unknown): string | null {
  const cpf = String(value ?? "").replace(/\D/g, "");
  if (cpf.length !== 11 || /^([0-9])\1{10}$/.test(cpf)) return null;
  const d = cpf.split("").map(Number);
  for (let p = 9; p <= 10; p++) {
    const sum = d.slice(0, p).reduce((s, n, i) => s + n * (p + 1 - i), 0);
    const r = (sum * 10) % 11;
    if (d[p] !== (r === 10 ? 0 : r)) return null;
  }
  return cpf;
}
async function hmacHex(secret: string, value: string): Promise<string> {
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const sig = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(value));
  return [...new Uint8Array(sig)].map((b) => b.toString(16).padStart(2, "0")).join("");
}
Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: corsHeaders });
  if (req.method !== "POST") return json({ error: "Solicitação inválida." }, 405);
  const url = Deno.env.get("SUPABASE_URL")!;
  const publishableKeys = JSON.parse(Deno.env.get("SUPABASE_PUBLISHABLE_KEYS") ?? "{}");
  const secretKeys = JSON.parse(Deno.env.get("SUPABASE_SECRET_KEYS") ?? "{}");
  const anonKey = publishableKeys.default ?? Deno.env.get("SUPABASE_ANON_KEY");
  const serviceKey = secretKeys.default ?? Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  if (!anonKey || !serviceKey) return json({ error: "Configuração do serviço indisponível." }, 503);
  const secret = Deno.env.get("CPF_HMAC_SECRET");
  if (!secret) return json({ error: "Serviço temporariamente indisponível." }, 503);
  try {
    const body = await req.json();
    const cpf = normalizeCpf(body.cpf);
    const password = typeof body.password === "string" ? body.password : "";
    if (!cpf || !password || password.length > 256) return json({ error: "CPF ou senha inválidos." }, 400);
    const cpfHash = await hmacHex(secret, cpf);
    const ip = req.headers.get("x-forwarded-for")?.split(",")[0]?.trim() ?? "unknown";
    const bucketHash = await hmacHex(secret, cpfHash + ":" + ip);
    const admin = createClient(url, serviceKey, { auth: { persistSession: false } });
    const { data: allowed, error: limitError } = await admin.rpc("consume_cpf_login_attempt", { p_bucket_hash: bucketHash });
    if (limitError || allowed !== true) return json({ error: "Não foi possível entrar. Confira os dados ou tente mais tarde." }, 429);
    const { data: profile, error: lookupError } = await admin.from("profiles")
      .select("email, active").eq("cpf_hash", cpfHash).maybeSingle();
    if (lookupError || !profile?.email || profile.active !== true) return json({ error: "CPF ou senha inválidos." }, 401);
    const auth = createClient(url, anonKey, { auth: { persistSession: false, autoRefreshToken: false } });
    const { data, error } = await auth.auth.signInWithPassword({ email: profile.email, password });
    if (error || !data.session) return json({ error: "CPF ou senha inválidos." }, 401);
    return json({
      access_token: data.session.access_token, refresh_token: data.session.refresh_token,
      expires_at: data.session.expires_at, token_type: data.session.token_type,
      user: { id: data.user.id, email: data.user.email },
    });
  } catch { return json({ error: "Solicitação inválida." }, 400); }
});
