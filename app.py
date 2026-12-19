import base64, hashlib, io, uuid
from datetime import date, timedelta

import gspread
import pandas as pd
import streamlit as st
from google.oauth2.service_account import Credentials
from gspread.utils import ValueRenderOption
from PIL import Image

st.set_page_config(page_title="Sistema Financeiro", page_icon="💰", layout="wide")

COLS = {
    "lancamentos": ["id", "data", "cliente", "descricao", "fornecedor", "categoria", "centro",
                    "tipo", "valor", "conta", "status", "chave"],
    "tarefas": ["id", "data", "titulo", "observacao", "status", "imagem"],
    "clientes": ["nome", "cnpj", "telefone", "email", "endereco", "observacao"],
    "fornecedores": ["nome", "cnpj", "telefone", "email", "observacao"],
    "plano_contas": ["codigo", "nome", "tipo"],
    "contas_bancarias": ["cliente", "banco", "agencia", "conta", "data_inicio", "saldo_inicial"],
    "centros": ["cliente", "nome"],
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
        w.update([COLS[name]], raw=True)
        return w


@st.cache_data(ttl=60)
def load(name):
    v = ws(name).get_all_values(value_render_option=ValueRenderOption.unformatted)
    df = pd.DataFrame(v[1:], columns=v[0]) if len(v) > 1 else pd.DataFrame(columns=COLS[name])
    df = df.reindex(columns=COLS[name])
    for c in df.columns:
        if c in ("valor", "saldo_inicial"):
            df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)
        else:
            df[c] = df[c].fillna("").astype(str)
    return df


def num_ids(df):
    """Numera os lançamentos em sequência (1, 2, 3...). Linhas sem número recebem o próximo."""
    df = df.reset_index(drop=True)
    s = df["id"].astype(str).str.replace(r"\.0$", "", regex=True)
    h = s.str.startswith("H") & (df["chave"] == "")
    df.loc[h, "chave"] = s[h]  # preserva a chave antiga de importação
    ok = s.str.isdigit()
    nxt = int(s[ok].astype(int).max()) + 1 if ok.any() else 1
    for i in s.index[~ok]:
        s[i] = str(nxt)
        nxt += 1
    df["id"] = s.astype(int)
    return df


def save(name, df):
    w = ws(name)
    df = df.reindex(columns=COLS[name]).fillna("")
    if name == "lancamentos":
        df = num_ids(df)
    if w.col_count < len(COLS[name]):
        w.add_cols(len(COLS[name]) - w.col_count)
    if w.row_count < len(df) + 1:
        w.add_rows(len(df) + 1 - w.row_count)
    w.clear()
    w.update([COLS[name]] + df.astype(object).values.tolist(), raw=True)
    load.clear()


def new_id():
    return "L" + uuid.uuid4().hex[:12]


def hash_id(*parts):
    return "H" + hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()[:12]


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
        if len(s) < 45000:
            return s
    return ""


def rotulo(r):
    return f"{r.banco} ag {r.agencia} cc {r.conta}".strip()


# ---------- menu e cliente ----------
page = st.sidebar.radio(
    "Menu", ["Cadastro", "Lançamentos", "Importar", "Relatórios", "Agenda", "Tarefas"])
clientes_df = load("clientes")
cli = st.sidebar.selectbox("Cliente", ["Todos"] + clientes_df["nome"].tolist())


def need_cliente():
    if cli == "Todos":
        st.warning("Escolha um cliente no menu lateral (cadastre em Cadastro > Clientes).")
        st.stop()


def contas_cli():
    cb = load("contas_bancarias")
    cb = cb[cb["cliente"] == cli]
    return [rotulo(r) for r in cb.itertuples()]


# ---------- CADASTRO ----------
def editor(name, cfg=None, scoped=False, datecols=()):
    df = load(name)
    view = (df[df["cliente"] == cli].drop(columns="cliente") if scoped else df).copy()
    for c in datecols:
        view[c] = pd.to_datetime(view[c], errors="coerce").dt.date
    ed = st.data_editor(view, num_rows="dynamic", use_container_width=True, hide_index=True,
                        column_config=cfg or {}, key="ed_" + name)
    if st.button("Salvar", key="sv_" + name, type="primary"):
        ed = ed.copy()
        for c in datecols:
            ed[c] = ed[c].map(lambda x: x.isoformat() if hasattr(x, "isoformat") else "")
        k = view.columns[0]
        ed = ed[ed[k].fillna("").astype(str).str.strip() != ""]
        if scoped:
            ed["cliente"] = cli
            ed = pd.concat([df[df["cliente"] != cli], ed], ignore_index=True)
        save(name, ed)
        st.success("Salvo")
        st.rerun()


if page == "Cadastro":
    st.header("Cadastro")
    t1, t2, t3, t4, t5 = st.tabs(
        ["Clientes", "Fornecedores", "Plano de contas", "Contas bancárias", "Centros de resultado"])
    with t1:
        st.caption("Empresas atendidas. Use a lixeira para excluir uma linha e clique em Salvar.")
        editor("clientes")
    with t2:
        editor("fornecedores")
    with t3:
        editor("plano_contas", {"tipo": st.column_config.SelectboxColumn(
            "tipo", options=["Receita", "Despesa"], required=True)})
    with t4:
        need_cliente()
        st.caption("Informe o saldo do último dia do mês anterior ao início. "
                   "Ex.: início 01/12/2026 → saldo de 30/11/2026.")
        editor("contas_bancarias", {
            "data_inicio": st.column_config.DateColumn("data_inicio", format="DD/MM/YYYY"),
            "saldo_inicial": st.column_config.NumberColumn("saldo_inicial", format="%.2f"),
        }, scoped=True, datecols=("data_inicio",))
    with t5:
        need_cliente()
        st.caption("Filiais ou unidades do cliente.")
        editor("centros", scoped=True)

# ---------- LANÇAMENTOS ----------
elif page == "Lançamentos":
    st.header(f"Lançamentos · {cli}")
    need_cliente()
    cb = contas_cli()
    if not cb:
        st.warning("Cadastre uma conta bancária deste cliente em Cadastro > Contas bancárias.")
    forn = load("fornecedores")["nome"].tolist()
    ct = load("centros")
    ct = ct[ct["cliente"] == cli]["nome"].tolist()
    pl = load("plano_contas")
    tipo = st.radio("Tipo", ["Receita", "Despesa"], horizontal=True, format_func=lambda x: {
        "Receita": "🔵 Receita (recebimento)", "Despesa": "🔴 Despesa (pagamento)"}[x])
    plan = [f"{r.codigo} - {r.nome}" for r in pl[pl["tipo"] == tipo].itertuples()]
    with st.form("novo", clear_on_submit=True):
        c1, c2 = st.columns(2)
        d = c1.date_input("Data / vencimento", date.today(), format="DD/MM/YYYY")
        valor = c2.number_input("Valor (R$)", min_value=0.0, step=10.0, format="%.2f")
        desc = st.text_input("Descrição")
        c3, c4 = st.columns(2)
        fo = c3.selectbox("Fornecedor", ["—"] + forn)
        cat = c4.selectbox("Plano de contas", plan) if plan else c4.text_input("Plano de contas", "Geral")
        c5, c6, c7 = st.columns(3)
        cen = c5.selectbox("Centro de resultado", ["—"] + ct)
        conta = c6.selectbox("Conta bancária", cb or ["Sem conta"])
        status = c7.selectbox("Situação", ["Pago", "Pendente"])
        if st.form_submit_button("Lançar", use_container_width=True):
            df = load("lancamentos")
            row = {"id": "", "data": d.isoformat(), "cliente": cli, "descricao": desc,
                   "fornecedor": "" if fo == "—" else fo, "categoria": cat,
                   "centro": "" if cen == "—" else cen, "tipo": tipo, "valor": valor,
                   "conta": conta, "status": status}
            save("lancamentos", pd.concat([df, pd.DataFrame([row])], ignore_index=True))
            n = int(pd.to_numeric(load("lancamentos")["id"], errors="coerce").max())
            st.success(f"Lançamento nº {n} salvo")

    st.subheader("Editar / excluir")
    df = load("lancamentos")
    view = df[df["cliente"] == cli].drop(columns="cliente").copy()
    view["id"] = pd.to_numeric(view["id"], errors="coerce")
    view = view.sort_values("id", ascending=False)
    view.insert(1, "•", ["🔵" if t == "Receita" else "🔴" for t in view["tipo"]])
    ed = st.data_editor(
        view, num_rows="dynamic", use_container_width=True, hide_index=True,
        column_config={
            "id": st.column_config.NumberColumn("Nº", format="%d", disabled=True),
            "chave": None,
            "•": st.column_config.TextColumn("", disabled=True, width="small"),
            "tipo": st.column_config.SelectboxColumn(options=["Receita", "Despesa"]),
            "status": st.column_config.SelectboxColumn(options=["Pago", "Pendente"]),
            "valor": st.column_config.NumberColumn(format="%.2f"),
        })
    if st.button("Salvar alterações"):
        ed = ed.copy()
        ed["cliente"] = cli
        save("lancamentos", pd.concat([df[df["cliente"] != cli], ed], ignore_index=True))
        st.success("Salvo")
        st.rerun()

# ---------- IMPORTAR ----------
elif page == "Importar":
    st.header(f"Importar extrato ou planilha · {cli}")
    need_cliente()
    cb = contas_cli()
    ct = load("centros")
    ct = ct[ct["cliente"] == cli]["nome"].tolist()
    f = st.file_uploader("Arquivo .xls, .xlsx, .csv ou .ofx", type=["xls", "xlsx", "csv", "ofx"])
    if f:
        nome = f.name.lower()
        try:
            if nome.endswith(".ofx"):
                from ofxparse import OfxParser
                o = OfxParser.parse(io.BytesIO(f.read()))
                src = pd.DataFrame([
                    {"data": t.date.date().isoformat(),
                     "descricao": (t.memo or t.payee or "").strip(), "valor": float(t.amount)}
                    for a in o.accounts for t in a.statement.transactions])
                m = {"data": "data", "descricao": "descricao", "valor": "valor",
                     "categoria": "—", "tipo": "—"}
            else:
                src = pd.read_csv(f, sep=None, engine="python") if nome.endswith(".csv") else pd.read_excel(f)
                op = list(src.columns)
                st.write("Indique quais colunas do arquivo correspondem a cada campo:")
                c1, c2 = st.columns(2)
                m = {"data": c1.selectbox("Data", op),
                     "descricao": c2.selectbox("Descrição", op, index=min(1, len(op) - 1)),
                     "valor": c1.selectbox("Valor", op, index=min(2, len(op) - 1)),
                     "categoria": c2.selectbox("Plano de contas (opcional)", ["—"] + op),
                     "tipo": c1.selectbox("Tipo Receita/Despesa (opcional)", ["—"] + op)}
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
        c1, c2, c3 = st.columns(3)
        out["conta"] = c1.selectbox("Conta bancária", cb or ["Sem conta"])
        cen = c2.selectbox("Centro de resultado", ["—"] + ct)
        out["centro"] = "" if cen == "—" else cen
        out["status"] = c3.selectbox("Situação", ["Pago", "Pendente"])
        out["cliente"] = cli
        out["fornecedor"] = ""
        out = out[out["data"] != "NaT"]
        k = ["data", "descricao", "valor", "tipo", "conta", "cliente"]
        seq = out.groupby(k).cumcount()
        out["chave"] = [hash_id(*r, s) for r, s in zip(out[k].itertuples(index=False), seq)]
        out["id"] = ""
        novos = out[~out["chave"].isin(set(load("lancamentos")["chave"]))]
        st.info(f"{len(out)} linhas lidas · {len(novos)} novas · {len(out) - len(novos)} já importadas (ignoradas)")
        st.dataframe(novos.drop(columns=["id", "chave"]), use_container_width=True, hide_index=True)
        if len(novos) and st.button("Importar agora", type="primary"):
            save("lancamentos", pd.concat([load("lancamentos"), novos], ignore_index=True))
            st.success(f"{len(novos)} lançamentos importados")

# ---------- RELATÓRIOS ----------
elif page == "Relatórios":
    st.header(f"Relatórios · {cli}")
    todos = load("lancamentos")
    if cli != "Todos":
        todos = todos[todos["cliente"] == cli]
    df = todos
    c1, c2 = st.columns(2)
    hoje = date.today()
    per = c1.date_input("Período", (hoje.replace(day=1), hoje), format="DD/MM/YYYY")
    cen = c2.selectbox("Centro de resultado", ["Todos"] + sorted(set(df["centro"]) - {""}))
    ini, fim = (per[0], per[-1]) if len(per) else (hoje.replace(day=1), hoje)
    if cen != "Todos":
        df = df[df["centro"] == cen]
    f = df[(df["data"] >= ini.isoformat()) & (df["data"] <= fim.isoformat())]
    t1, t2, t3, t4 = st.tabs(["🔴 Pagamentos", "🔵 Recebimentos", "Saldos bancários", "DRE"])

    def listagem(tipo):
        x = f[f["tipo"] == tipo]
        cor = "#3b82f6" if tipo == "Receita" else "#ef4444"
        a, b, c = st.columns(3)
        a.metric("Total", brl(x["valor"].sum()))
        b.metric("Pago" if tipo == "Despesa" else "Recebido", brl(x[x["status"] == "Pago"]["valor"].sum()))
        c.metric("Pendente", brl(x[x["status"] == "Pendente"]["valor"].sum()))
        if len(x):
            st.bar_chart(x.groupby("categoria")["valor"].sum(), color=cor)
        t = x.sort_values("data").drop(columns=["tipo", "chave"])
        st.dataframe(t.style.set_properties(**{"color": cor}).format({"valor": "{:.2f}"}),
                     use_container_width=True, hide_index=True)

    with t1:
        listagem("Despesa")
    with t2:
        listagem("Receita")
    with t3:
        cbk = load("contas_bancarias")
        if cli != "Todos":
            cbk = cbk[cbk["cliente"] == cli]
        rows = []
        for r in cbk.itertuples():
            lab = rotulo(r)
            m = todos[(todos["cliente"] == r.cliente) & (todos["conta"] == lab)
                      & (todos["status"] == "Pago") & (todos["data"] >= str(r.data_inicio))]
            mov = m["valor"].where(m["tipo"] == "Receita", -m["valor"]).sum()
            try:
                em = (date.fromisoformat(r.data_inicio) - timedelta(days=1)).strftime("%d/%m/%Y")
            except ValueError:
                em = ""
            rows.append({"cliente": r.cliente, "conta": lab, "saldo inicial em": em,
                         "saldo_inicial": r.saldo_inicial, "movimento": mov,
                         "saldo_atual": r.saldo_inicial + mov})
        if rows:
            sal = pd.DataFrame(rows)
            st.dataframe(sal, use_container_width=True, hide_index=True)
            st.metric("Saldo total", brl(sal["saldo_atual"].sum()))
        else:
            st.info("Cadastre contas bancárias em Cadastro > Contas bancárias.")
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
            st.subheader(":blue[Receitas]")
            st.dataframe(r, use_container_width=True)
            st.subheader(":red[Despesas]")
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
    if cli != "Todos":
        lf = lf[lf["cliente"] == cli]
    dias = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]
    for i in range(7):
        d = ini + timedelta(days=i)
        k = d.isoformat()
        with st.expander(f"{'📍 ' if d == hoje else ''}{dias[d.weekday()]} {d.strftime('%d/%m')}",
                         expanded=d == hoje):
            ts, ls = tf[tf["data"] == k], lf[(lf["data"] == k) & (lf["status"] == "Pendente")]
            if ts.empty and ls.empty:
                st.caption("Nada agendado")
            for t in ts.itertuples():
                st.write(f"{ICON.get(t.status, '⚪')} **{t.titulo}** — {t.observacao}")
            for l in ls.itertuples():
                st.write(f"{'🔵' if l.tipo == 'Receita' else '🔴'} {l.descricao} ({l.tipo}) — {brl(l.valor)}")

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
            row = {"id": new_id(), "data": d.isoformat(), "titulo": titulo, "observacao": obs,
                   "status": stt, "imagem": img_b64(img) if img else ""}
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
            novo = c1.selectbox("Situação", STATUS_T,
                                index=STATUS_T.index(t.status) if t.status in STATUS_T else 0,
                                key=f"s{t.id}", label_visibility="collapsed")
            if novo != t.status:
                tf.loc[tf["id"] == t.id, "status"] = novo
                save("tarefas", tf)
                st.rerun()
            if c2.button("Excluir", key=f"x{t.id}"):
                save("tarefas", tf[tf["id"] != t.id])
                st.rerun()
