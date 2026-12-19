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
  try {
    const url = Deno.env.get("SUPABASE_URL")!;
    const publishableKeys = JSON.parse(Deno.env.get("SUPABASE_PUBLISHABLE_KEYS") ?? "{}");
    const secretKeys = JSON.parse(Deno.env.get("SUPABASE_SECRET_KEYS") ?? "{}");
    const serviceKey = secretKeys.default ?? Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
    const anonKey = publishableKeys.default ?? Deno.env.get("SUPABASE_ANON_KEY");
    if (!serviceKey || !anonKey) return json({ error: "Configuração do serviço indisponível." }, 503);
    const secret = Deno.env.get("CPF_HMAC_SECRET");
    if (!secret) return json({ error: "Serviço temporariamente indisponível." }, 503);
    const authHeader = req.headers.get("Authorization");
    if (!authHeader?.startsWith("Bearer ")) return json({ error: "Não autorizado." }, 401);
    const admin = createClient(url, serviceKey, { auth: { persistSession: false } });
    const tokenClient = createClient(url, anonKey, { global: { headers: { Authorization: authHeader } }, auth: { persistSession: false } });
    const { data: userData, error: userError } = await tokenClient.auth.getUser();
    if (userError || !userData.user) return json({ error: "Não autorizado." }, 401);
    const { data: caller } = await admin.from("profiles").select("role, active").eq("id", userData.user.id).maybeSingle();
    if (caller?.role !== "admin" || caller.active !== true) return json({ error: "Acesso restrito ao administrador." }, 403);
    const body = await req.json();
    const targetId = String(body.user_id ?? "");
    const cpf = normalizeCpf(body.cpf);
    if (!targetId || !cpf) return json({ error: "Dados inválidos." }, 400);
    const cpfHash = await hmacHex(secret, cpf);
    const { error } = await admin.from("profiles").update({ cpf_hash: cpfHash }).eq("id", targetId);
    if (error) return json({ error: "Não foi possível atualizar o CPF. Verifique se já está cadastrado." }, 409);
    return json({ success: true });
  } catch { return json({ error: "Solicitação inválida." }, 400); }
});
