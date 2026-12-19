import base64, hashlib, io
from datetime import date, timedelta

import gspread
import pandas as pd
import streamlit as st
from google.oauth2.service_account import Credentials
from PIL import Image

st.set_page_config(page_title="Sistema Financeiro", page_icon="💰", layout="wide")

COLS = {
    "lancamentos": ["id", "data", "descricao", "categoria", "tipo", "valor", "conta", "status"],
    "tarefas": ["id", "data", "titulo", "observacao", "status", "imagem"],
    "contas": ["conta", "saldo_inicial"],
}
STATUS_T = ["Pendente", "Em execução", "Concluído"]
ICON = {"Pendente": "🟡", "Em execução": "🔵", "Concluído": "🟢"}

# ---------- acesso ----------
if "senha" in st.secrets and not st.session_state.get("ok"):
    s = st.text_input("Senha", type="password")
    if st.button("Entrar"):
        if s == st.secrets["senha"]:
            st.session_state.ok = True
            st.rerun()
        st.error("Senha incorreta")
    st.stop()


# ---------- Google Sheets ----------
@st.cache_resource
def book():
    cred = Credentials.from_service_account_info(
        dict(st.secrets["gcp_service_account"]),
        scopes=["https://www.googleapis.com/auth/spreadsheets"],
    )
    return gspread.authorize(cred).open_by_key(st.secrets["sheet_id"])


def ws(name):
    b = book()
    try:
        return b.worksheet(name)
    except gspread.WorksheetNotFound:
        w = b.add_worksheet(name, 1000, len(COLS[name]))
        w.update([COLS[name]])
        return w


@st.cache_data(ttl=60)
def load(name):
    df = pd.DataFrame(ws(name).get_all_records(), columns=COLS[name])
    if "valor" in df:
        df["valor"] = pd.to_numeric(df["valor"], errors="coerce").fillna(0.0)
    if "saldo_inicial" in df:
        df["saldo_inicial"] = pd.to_numeric(df["saldo_inicial"], errors="coerce").fillna(0.0)
    for c in ("data", "categoria", "conta", "status", "descricao", "titulo", "observacao", "imagem"):
        if c in df:
            df[c] = df[c].astype(str)
    return df


def save(name, df):
    w = ws(name)
    df = df[COLS[name]].fillna("")
    w.clear()
    w.update([COLS[name]] + df.astype(object).values.tolist())
    load.clear()


def new_id(prefix, *parts):
    return prefix + hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()[:12]


def brl(v):
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def to_num(x):
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).replace("R$", "").replace(" ", "").strip()
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def img_b64(f):
    im = Image.open(f).convert("RGB")
    for w, q in [(900, 70), (700, 60), (500, 50), (350, 40)]:
        i = im.copy()
        i.thumbnail((w, w))
        b = io.BytesIO()
        i.save(b, "JPEG", quality=q)
        s = base64.b64encode(b.getvalue()).decode()
        if len(s) < 45000:  # limite de célula do Sheets: 50.000
            return s
    return ""


page = st.sidebar.radio(
    "Menu",
    ["Lançamentos", "Importar", "Relatórios", "Agenda", "Tarefas"],
)
contas_df = load("contas")
contas = contas_df["conta"].tolist() or ["Conta principal"]

# ---------- LANÇAMENTOS ----------
if page == "Lançamentos":
    st.header("Lançamentos")
    with st.form("novo", clear_on_submit=True):
        c1, c2 = st.columns(2)
        d = c1.date_input("Data / vencimento", date.today(), format="DD/MM/YYYY")
        tipo = c2.selectbox("Tipo", ["Receita", "Despesa"])
        desc = st.text_input("Descrição")
        c3, c4 = st.columns(2)
        cat = c3.text_input("Categoria", "Geral")
        val = c4.number_input("Valor (R$)", min_value=0.0, step=10.0, format="%.2f")
        c5, c6 = st.columns(2)
        conta = c5.selectbox("Conta", contas)
        status = c6.selectbox("Situação", ["Pago", "Pendente"])
        if st.form_submit_button("Lançar", use_container_width=True):
            df = load("lancamentos")
            row = {
                "id": new_id("L", d, desc, val, len(df), conta),
                "data": d.isoformat(), "descricao": desc, "categoria": cat or "Geral",
                "tipo": tipo, "valor": val, "conta": conta, "status": status,
            }
            save("lancamentos", pd.concat([df, pd.DataFrame([row])], ignore_index=True))
            st.success("Lançamento salvo")
            st.rerun()

    st.subheader("Editar / excluir")
    st.caption("Edite as células ou apague linhas (selecione e use a lixeira) e clique em Salvar.")
    df = load("lancamentos").sort_values("data", ascending=False)
    ed = st.data_editor(
        df, num_rows="dynamic", use_container_width=True, hide_index=True,
        column_config={
            "id": None,
            "tipo": st.column_config.SelectboxColumn(options=["Receita", "Despesa"]),
            "status": st.column_config.SelectboxColumn(options=["Pago", "Pendente"]),
            "valor": st.column_config.NumberColumn(format="%.2f"),
        },
    )
    if st.button("Salvar alterações"):
        ed = ed.copy()
        ed["id"] = [i if isinstance(i, str) and i else new_id("L", n, r.data, r.descricao, r.valor)
                    for n, (i, r) in enumerate(zip(ed["id"], ed.itertuples()))]
        save("lancamentos", ed)
        st.success("Salvo")
        st.rerun()

# ---------- IMPORTAR ----------
elif page == "Importar":
    st.header("Importar extrato ou planilha")
    f = st.file_uploader("Arquivo .xls, .xlsx, .csv ou .ofx", type=["xls", "xlsx", "csv", "ofx"])
    if f:
        nome = f.name.lower()
        try:
            if nome.endswith(".ofx"):
                from ofxparse import OfxParser
                o = OfxParser.parse(io.BytesIO(f.read()))
                rows = [
                    {"data": t.date.date().isoformat(),
                     "descricao": (t.memo or t.payee or "").strip(),
                     "valor": float(t.amount)}
                    for a in o.accounts for t in a.statement.transactions
                ]
                src = pd.DataFrame(rows)
                m = {"data": "data", "descricao": "descricao", "valor": "valor", "categoria": "—", "tipo": "—"}
            else:
                src = pd.read_csv(f, sep=None, engine="python") if nome.endswith(".csv") else pd.read_excel(f)
                op = list(src.columns)
                st.write("Indique quais colunas do arquivo correspondem a cada campo:")
                c1, c2 = st.columns(2)
                m = {
                    "data": c1.selectbox("Data", op),
                    "descricao": c2.selectbox("Descrição", op, index=min(1, len(op) - 1)),
                    "valor": c1.selectbox("Valor", op, index=min(2, len(op) - 1)),
                    "categoria": c2.selectbox("Categoria (opcional)", ["—"] + op),
                    "tipo": c1.selectbox("Tipo Receita/Despesa (opcional)", ["—"] + op),
                }
        except Exception as e:
            st.error(f"Não consegui ler o arquivo: {e}")
            st.stop()

        out = pd.DataFrame()
        out["data"] = pd.to_datetime(src[m["data"]], dayfirst=True, errors="coerce").dt.date.astype(str)
        out["descricao"] = src[m["descricao"]].astype(str)
        v = src[m["valor"]].map(to_num)
        out["categoria"] = src[m["categoria"]].astype(str) if m["categoria"] != "—" else "Geral"
        if m["tipo"] != "—":
            out["tipo"] = src[m["tipo"]].astype(str).str.lower().map(
                lambda x: "Receita" if x.startswith(("r", "c", "e")) else "Despesa")
        else:
            out["tipo"] = ["Receita" if x >= 0 else "Despesa" for x in v]
        out["valor"] = v.abs()
        c1, c2 = st.columns(2)
        out["conta"] = c1.selectbox("Conta", contas)
        out["status"] = c2.selectbox("Situação", ["Pago", "Pendente"])
        out = out[out["data"] != "NaT"]
        seq = out.groupby(["data", "descricao", "valor", "tipo", "conta"]).cumcount()
        out["id"] = [new_id("L", *r, s) for r, s in zip(
            out[["data", "descricao", "valor", "tipo", "conta"]].itertuples(index=False), seq)]
        exist = set(load("lancamentos")["id"])
        novos = out[~out["id"].isin(exist)]
        st.info(f"{len(out)} linhas lidas · {len(novos)} novas · {len(out) - len(novos)} já importadas (ignoradas)")
        st.dataframe(novos, use_container_width=True, hide_index=True)
        if len(novos) and st.button("Importar agora", type="primary"):
            save("lancamentos", pd.concat([load("lancamentos"), novos[COLS["lancamentos"]]], ignore_index=True))
            st.success(f"{len(novos)} lançamentos importados")

# ---------- RELATÓRIOS ----------
elif page == "Relatórios":
    st.header("Relatórios")
    df = load("lancamentos")
    hoje = date.today()
    per = st.date_input("Período", (hoje.replace(day=1), hoje), format="DD/MM/YYYY")
    ini, fim = (per[0], per[-1]) if len(per) else (hoje.replace(day=1), hoje)
    f = df[(df["data"] >= ini.isoformat()) & (df["data"] <= fim.isoformat())]
    t1, t2, t3, t4 = st.tabs(["Pagamentos", "Recebimentos", "Saldos bancários", "DRE"])

    def listagem(tipo):
        x = f[f["tipo"] == tipo]
        a, b, c = st.columns(3)
        a.metric("Total", brl(x["valor"].sum()))
        b.metric("Pago" if tipo == "Despesa" else "Recebido", brl(x[x["status"] == "Pago"]["valor"].sum()))
        c.metric("Pendente", brl(x[x["status"] == "Pendente"]["valor"].sum()))
        if len(x):
            st.bar_chart(x.groupby("categoria")["valor"].sum())
        st.dataframe(x.sort_values("data").drop(columns=["id", "tipo"]), use_container_width=True, hide_index=True)

    with t1:
        listagem("Despesa")
    with t2:
        listagem("Receita")
    with t3:
        st.caption("Informe o saldo inicial de cada conta. O saldo considera só lançamentos pagos.")
        base = contas_df if len(contas_df) else pd.DataFrame({"conta": ["Conta principal"], "saldo_inicial": [0.0]})
        ce = st.data_editor(base, num_rows="dynamic", use_container_width=True, hide_index=True)
        if st.button("Salvar contas"):
            save("contas", ce.dropna(subset=["conta"]))
            st.rerun()
        p = df[df["status"] == "Pago"].copy()
        p["mov"] = p["valor"].where(p["tipo"] == "Receita", -p["valor"])
        mov = p.groupby("conta")["mov"].sum()
        sal = ce.assign(movimento=ce["conta"].map(mov).fillna(0.0))
        sal["saldo_atual"] = sal["saldo_inicial"] + sal["movimento"]
        st.dataframe(sal, use_container_width=True, hide_index=True)
        st.metric("Saldo total", brl(sal["saldo_atual"].sum()))
    with t4:
        caixa = st.checkbox("Regime de caixa (somente pagos)")
        d = f[f["status"] == "Pago"] if caixa else f
        if d.empty:
            st.info("Sem lançamentos no período.")
        else:
            d = d.assign(mes=d["data"].str[:7])
            meses = sorted(d["mes"].unique())

            def piv(t):
                x = d[d["tipo"] == t].pivot_table(index="categoria", columns="mes", values="valor",
                                                  aggfunc="sum", fill_value=0)
                return x.reindex(columns=meses, fill_value=0)

            r, de = piv("Receita"), piv("Despesa")
            st.subheader("Receitas")
            st.dataframe(r, use_container_width=True)
            st.subheader("Despesas")
            st.dataframe(de, use_container_width=True)
            res = pd.DataFrame({"Receitas": r.sum(), "Despesas": de.sum()})
            res["Resultado"] = res["Receitas"] - res["Despesas"]
            st.subheader("Resultado")
            st.dataframe(res.T, use_container_width=True)
            st.bar_chart(res["Resultado"])

# ---------- AGENDA ----------
elif page == "Agenda":
    st.header("Agenda")
    hoje = date.today()
    ini = st.date_input("Semana de", hoje - timedelta(days=hoje.weekday()), format="DD/MM/YYYY")
    tf, lf = load("tarefas"), load("lancamentos")
    dias = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]
    for i in range(7):
        d = ini + timedelta(days=i)
        k = d.isoformat()
        with st.expander(f"{'📍 ' if d == hoje else ''}{dias[d.weekday()]} {d.strftime('%d/%m')}", expanded=d == hoje):
            ts, ls = tf[tf["data"] == k], lf[(lf["data"] == k) & (lf["status"] == "Pendente")]
            if ts.empty and ls.empty:
                st.caption("Nada agendado")
            for t in ts.itertuples():
                st.write(f"{ICON.get(t.status, '⚪')} **{t.titulo}** — {t.observacao}")
            for l in ls.itertuples():
                st.write(f"💲 {l.descricao} ({l.tipo}) — {brl(l.valor)}")

# ---------- TAREFAS ----------
elif page == "Tarefas":
    st.header("Tarefas")
    with st.form("nt", clear_on_submit=True):
        titulo = st.text_input("Título")
        c1, c2 = st.columns(2)
        d = c1.date_input("Data", date.today(), format="DD/MM/YYYY")
        stt = c2.selectbox("Situação", STATUS_T)
        obs = st.text_area("Observação")
        img = st.file_uploader("Print / imagem (opcional)", type=["png", "jpg", "jpeg", "webp"])
        if st.form_submit_button("Adicionar tarefa", use_container_width=True) and titulo:
            tf = load("tarefas")
            row = {"id": new_id("T", titulo, d, len(tf), obs), "data": d.isoformat(), "titulo": titulo,
                   "observacao": obs, "status": stt, "imagem": img_b64(img) if img else ""}
            save("tarefas", pd.concat([tf, pd.DataFrame([row])], ignore_index=True))
            st.rerun()

    tf = load("tarefas")
    filtro = st.multiselect("Mostrar", STATUS_T, default=["Pendente", "Em execução"])
    for t in tf[tf["status"].isin(filtro)].sort_values("data").itertuples():
        with st.container(border=True):
            st.markdown(f"{ICON.get(t.status, '⚪')} **{t.titulo}** · {t.data[8:]}/{t.data[5:7]}/{t.data[:4]}")
            if t.observacao:
                st.write(t.observacao)
            if t.imagem:
                st.image(base64.b64decode(t.imagem))
            c1, c2 = st.columns([3, 1])
            novo = c1.selectbox("Situação", STATUS_T, index=STATUS_T.index(t.status) if t.status in STATUS_T else 0,
                                key=f"s{t.id}", label_visibility="collapsed")
            if novo != t.status:
                tf.loc[tf["id"] == t.id, "status"] = novo
                save("tarefas", tf)
                st.rerun()
            if c2.button("Excluir", key=f"x{t.id}"):
                save("tarefas", tf[tf["id"] != t.id])
                st.rerun()
