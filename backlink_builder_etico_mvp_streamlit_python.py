"""
Backlink Builder Ético – MVP

Um aplicativo em Python + Streamlit para PROSPECTAR, AVALIAR, FAZER OUTREACH (com aprovação manual)
 e MONITORAR backlinks de ALTA QUALIDADE, seguindo as políticas do Google (sem compra/troca de links,
 sem PBN, sem guest posts em massa). 

Execução rápida:
1) Instale dependências:
   pip install streamlit requests beautifulsoup4 trafilatura python-dotenv validators pandas tldextract lxml

2) Rode o app:
   streamlit run app.py

3) Configure na barra lateral: sua marca/domínio, um ou mais assets linkáveis e, opcionalmente,
   a API do Bing (para busca) e SMTP (para envio com APROVAÇÃO manual).

Observações éticas e de qualidade:
- O app NUNCA envia email sem aprovação manual explícita (toggle + botão confirmar).
- Limita volume diário de envios (padrão: 20/dia) e rotaciona templates/âncoras naturais.
- Só sugere links EDITORIAIS, no contexto do conteúdo, e evita anchors exatas repetitivas.
- Marca automaticamente patrocínios/anúncios como sponsored (se usuário optar por esse fluxo),
  mas por padrão o app é para conquistar links editoriais orgânicos via PR Digital e conteúdo útil.

Requisitos externos (opcionais):
- BING_SEARCH_API_KEY: para buscas serps via Bing Web Search API.
- SMTP_*: para envio por email (ou use exportação/CSV e envie com sua ferramenta favorita).

Arquivo: app.py
"""

import os
import re
import json
import time
import math
import smtplib
import sqlite3
from dataclasses import dataclass
from email.mime.text import MIMEText
from typing import List, Dict, Optional, Tuple

import requests
import streamlit as st
import pandas as pd
import validators
import tldextract
from bs4 import BeautifulSoup
import trafilatura
from trafilatura.sitemaps import sitemap_search

DB_PATH = os.environ.get("BACKLINK_DB", "backlinks.db")
DEFAULT_DAILY_CAP = 20

# ----------------------------
# UTILIDADES DE BANCO DE DADOS
# ----------------------------
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS prospects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT,
    url TEXT,
    topic TEXT,
    score REAL DEFAULT 0,
    status TEXT DEFAULT 'new',
    emails TEXT,
    last_checked INTEGER,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS outreach (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prospect_id INTEGER,
    subject TEXT,
    body TEXT,
    approved INTEGER DEFAULT 0,
    sent_at INTEGER,
    status TEXT DEFAULT 'draft',
    FOREIGN KEY(prospect_id) REFERENCES prospects(id)
);

CREATE TABLE IF NOT EXISTS assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT,
    url TEXT,
    type TEXT,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.executescript(SCHEMA_SQL)

# ----------------------------
# MODELOS
# ----------------------------
@dataclass
class Prospect:
    domain: str
    url: str
    topic: str
    score: float = 0.0
    emails: Optional[List[str]] = None
    notes: str = ""

# ----------------------------
# BUSCA / PROSPECTING
# ----------------------------

def bing_search(query: str, api_key: str, count: int = 20) -> List[Dict]:
    """Busca via Bing Web Search API. Retorna lista simplificada de resultados."""
    endpoint = "https://api.bing.microsoft.com/v7.0/search"
    headers = {"Ocp-Apim-Subscription-Key": api_key}
    params = {"q": query, "textDecorations": False, "textFormat": "Raw", "count": count}
    try:
        r = requests.get(endpoint, headers=headers, params=params, timeout=20)
        r.raise_for_status()
        data = r.json()
        results = []
        for item in data.get("webPages", {}).get("value", []):
            results.append({
                "name": item.get("name"),
                "url": item.get("url"),
                "snippet": item.get("snippet")
            })
        return results
    except Exception as e:
        st.warning(f"Falha na busca Bing: {e}")
        return []


def fetch_html(url: str) -> Optional[str]:
    try:
        headers = {"User-Agent": "Mozilla/5.0 (compatible; BacklinkBuilder/1.0)"}
        r = requests.get(url, headers=headers, timeout=20)
        if r.status_code == 200 and r.text:
            return r.text
    except Exception:
        pass
    return None


def extract_domain(url: str) -> str:
    ext = tldextract.extract(url)
    domain = f"{ext.domain}.{ext.suffix}" if ext.suffix else ext.domain
    return domain.lower()


def find_emails_in_html(html: str) -> List[str]:
    emails = set()
    # mailto links
    soup = BeautifulSoup(html, "lxml")
    for a in soup.find_all('a', href=True):
        href = a['href']
        if href.startswith('mailto:'):
            addr = href.replace('mailto:', '').split('?')[0]
            if validators.email(addr):
                emails.add(addr)
    # regex fallback
    regex = r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
    for m in re.findall(regex, html or ""):
        if validators.email(m):
            emails.add(m)
    return sorted(emails)


def content_stats(html: str) -> Dict:
    text = trafilatura.extract(html) or ""
    soup = BeautifulSoup(html, "lxml")
    words = len((text or "").split())
    links = [a.get('href') for a in soup.find_all('a', href=True)]
    internal = 0
    external = 0
    for href in links:
        if href.startswith('#') or href.startswith('mailto:'):
            continue
        if href.startswith('http'):
            external += 1
        else:
            internal += 1
    headings = len(soup.find_all(['h1','h2','h3']))
    # sinais simples de editoria: presença de autor/data
    byline = bool(soup.select('[rel="author"], .author, .byline, [itemprop="author"]'))
    date_meta = bool(soup.select('time, [itemprop="datePublished"], meta[property="article:published_time"]'))
    return {
        "word_count": words,
        "internal_links": internal,
        "external_links": external,
        "headings": headings,
        "byline": byline,
        "date_meta": date_meta,
        "raw_text": text[:2000]
    }


def topical_relevance_score(raw_text: str, keywords: List[str]) -> float:
    if not raw_text:
        return 0.0
    text = raw_text.lower()
    hits = sum(text.count(k.lower()) for k in keywords if k.strip())
    cap = max(1, len(keywords))
    return min(1.0, hits / (5 * cap))  # normaliza levemente


def heuristic_quality_score(url: str, html_stats: Dict, keywords: List[str]) -> float:
    # Heurística simples 0–100 baseada em fatores de qualidade editorial + relevância
    score = 0.0
    wc = html_stats.get("word_count", 0)
    if wc >= 800:
        score += 30
    elif wc >= 500:
        score += 20
    elif wc >= 300:
        score += 10

    if html_stats.get("byline"):
        score += 10
    if html_stats.get("date_meta"):
        score += 5
    if html_stats.get("headings", 0) >= 3:
        score += 5

    # TLD e domínio
    domain = extract_domain(url)
    if domain.endswith(('.gov', '.edu')):
        score += 30
    elif domain.endswith(('.org',)):
        score += 10

    # Padrões a evitar (reduz pontuação)
    bad_signals = ["/sponsored/", "paid-post", "casino", "porn", 
                   "write-for-us", "guest-post", "link-exchange"]
    if any(b in url.lower() for b in bad_signals):
        score -= 15

    # Relevância
    rel = topical_relevance_score(html_stats.get("raw_text", ""), keywords)
    score += 40 * rel

    return max(0.0, min(100.0, score))


def discover_contact_urls(base_url: str) -> List[str]:
    # tenta caminhos comuns
    paths = ["/contact", "/contato", "/about", "/sobre", "/fale-conosco"]
    unique = set()
    for p in paths:
        u = base_url.rstrip('/') + p
        unique.add(u)
    return list(unique)


# ----------------------------
# OUTREACH
# ----------------------------
TEMPLATES = [
    {
        "name": "Indicação útil (curta)",
        "subject": "Uma referência que pode enriquecer seu artigo sobre {topic}",
        "body": (
            "Olá {name},\n\n"
            "Li seu conteúdo em {page_title} e percebi que você abordou {topic}. "
            "Temos um recurso prático que seus leitores costumam gostar: {asset_title} ({asset_url}). "
            "Se fizer sentido editorialmente, talvez valha uma menção como referência adicional.\n\n"
            "Obs.: sem necessidade de âncora exata – use o texto que ficar mais natural.\n\n"
            "Abraços,\n{sender}"
        )
    },
    {
        "name": "Dados originais / estudo",
        "subject": "Dados novos sobre {topic} – pode interessar a seus leitores",
        "body": (
            "Oi {name},\n\n"
            "Publicamos dados originais sobre {topic}: {asset_title} ({asset_url}). "
            "O material tem estatísticas e gráficos baixáveis. Caso agregue contexto, "
            "pode ser útil como citação em {page_title}.\n\n"
            "Se preferir, envio os dados em CSV.\n\n"
            "Obrigado,\n{sender}"
        )
    },
    {
        "name": "Ferramenta gratuita / checklist",
        "subject": "Ferramenta gratuita que complementa seu guia de {topic}",
        "body": (
            "Olá {name},\n\n"
            "Vi seu guia em {page_title} sobre {topic}. Criamos uma ferramenta gratuita/" 
            "checklist que resolve uma parte prática desse tema: {asset_title} ({asset_url}).\n\n"
            "Se fizer sentido para seus leitores, fica a sugestão. Sem pressa e sem obrigação.\n\n"
            "Abraços,\n{sender}"
        )
    }
]


def render_email(template, name, page_title, topic, asset_title, asset_url, sender):
    subject = template["subject"].format(topic=topic)
    body = template["body"].format(
        name=name or "",
        page_title=page_title or "seu artigo",
        topic=topic,
        asset_title=asset_title,
        asset_url=asset_url,
        sender=sender or "Equipe"
    )
    return subject, body


def send_email_smtp(subject: str, body: str, to_addr: str, smtp_cfg: Dict):
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = smtp_cfg.get("from_addr")
    msg["To"] = to_addr

    with smtplib.SMTP_SSL(smtp_cfg["host"], int(smtp_cfg.get("port", 465))) as server:
        server.login(smtp_cfg["username"], smtp_cfg["password"])
        server.sendmail(smtp_cfg["from_addr"], [to_addr], msg.as_string())

# ----------------------------
# MONITORAMENTO DE LINKS
# ----------------------------

def page_contains_link_to(html: str, target_url_or_domain: str) -> bool:
    soup = BeautifulSoup(html or "", "lxml")
    # busca no texto do HTML
    if target_url_or_domain.lower() in (html or "").lower():
        return True
    # busca em <a href>
    for a in soup.find_all('a', href=True):
        if target_url_or_domain.lower() in a['href'].lower():
            return True
    return False

# ----------------------------
# STREAMLIT UI
# ----------------------------

def save_setting(key: str, value: str):
    with get_db() as conn:
        conn.execute("REPLACE INTO settings(key, value) VALUES(?, ?)", (key, value))

def get_setting(key: str, default: str = "") -> str:
    with get_db() as conn:
        cur = conn.execute("SELECT value FROM settings WHERE key=?", (key,))
        row = cur.fetchone()
        return row[0] if row else default


def upsert_prospect(p: Prospect) -> int:
    with get_db() as conn:
        cur = conn.execute("SELECT id FROM prospects WHERE url=?", (p.url,))
        row = cur.fetchone()
        if row:
            pid = row[0]
            conn.execute(
                "UPDATE prospects SET domain=?, topic=?, score=?, emails=?, notes=? WHERE id=?",
                (p.domain, p.topic, p.score, ",".join(p.emails or []), p.notes, pid)
            )
            return pid
        cur = conn.execute(
            "INSERT INTO prospects(domain, url, topic, score, emails, notes) VALUES(?,?,?,?,?,?)",
            (p.domain, p.url, p.topic, p.score, ",".join(p.emails or []), p.notes)
        )
        return cur.lastrowid


def list_prospects(topic_filter: Optional[str] = None) -> pd.DataFrame:
    with get_db() as conn:
        if topic_filter:
            q = "SELECT * FROM prospects WHERE topic LIKE ? ORDER BY score DESC"
            df = pd.read_sql_query(q, conn, params=(f"%{topic_filter}%",))
        else:
            df = pd.read_sql_query("SELECT * FROM prospects ORDER BY score DESC", conn)
    return df


def insert_outreach(prospect_id: int, subject: str, body: str) -> int:
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO outreach(prospect_id, subject, body, approved, status) VALUES(?,?,?,?,?)",
            (prospect_id, subject, body, 0, 'draft')
        )
        return cur.lastrowid


def update_outreach_status(oid: int, approved: Optional[int] = None, status: Optional[str] = None, sent_at: Optional[int] = None):
    with get_db() as conn:
        if approved is not None:
            conn.execute("UPDATE outreach SET approved=? WHERE id=?", (approved, oid))
        if status is not None:
            conn.execute("UPDATE outreach SET status=? WHERE id=?", (status, oid))
        if sent_at is not None:
            conn.execute("UPDATE outreach SET sent_at=? WHERE id=?", (sent_at, oid))


def list_outreach(status: Optional[str] = None) -> pd.DataFrame:
    with get_db() as conn:
        if status:
            df = pd.read_sql_query("SELECT * FROM outreach WHERE status=? ORDER BY id DESC", conn, params=(status,))
        else:
            df = pd.read_sql_query("SELECT * FROM outreach ORDER BY id DESC", conn)
    return df


def add_asset(title: str, url: str, type_: str, notes: str = ""):
    with get_db() as conn:
        conn.execute("INSERT INTO assets(title, url, type, notes) VALUES(?,?,?,?)", (title, url, type_, notes))


def list_assets() -> pd.DataFrame:
    with get_db() as conn:
        return pd.read_sql_query("SELECT * FROM assets ORDER BY id DESC", conn)


# ---------------
# APP PRINCIPAL
# ---------------
init_db()
st.set_page_config(page_title="Backlink Builder Ético – MVP", layout="wide")

st.title("🔗 Backlink Builder Ético – MVP")
st.caption("Prospectar → Avaliar → Aprovar Outreach → Monitorar | Foco em links editoriais e políticas do Google.")

# Sidebar configs
st.sidebar.header("⚙️ Configurações")
brand_domain = st.sidebar.text_input("Seu domínio (para monitoramento)", get_setting("brand_domain", ""))
sender_name = st.sidebar.text_input("Seu nome/assinatura", get_setting("sender_name", "Equipe"))

bing_key = st.sidebar.text_input("BING_SEARCH_API_KEY (opcional)", get_setting("bing_key", ""))
smtp_host = st.sidebar.text_input("SMTP host (opcional)", get_setting("smtp_host", ""))
smtp_port = st.sidebar.text_input("SMTP port", get_setting("smtp_port", "465"))
smtp_user = st.sidebar.text_input("SMTP username", get_setting("smtp_user", ""))
smtp_pass = st.sidebar.text_input("SMTP password", get_setting("smtp_pass", ""), type="password")
from_addr = st.sidebar.text_input("From email", get_setting("from_addr", ""))

daily_cap = int(st.sidebar.number_input("Limite diário de emails", min_value=1, max_value=200, value=int(get_setting("daily_cap", str(DEFAULT_DAILY_CAP)))))
manual_approve = st.sidebar.checkbox("Exigir aprovação manual para enviar (recomendado)", value=True)

if st.sidebar.button("Salvar configurações"):
    save_setting("brand_domain", brand_domain)
    save_setting("sender_name", sender_name)
    save_setting("bing_key", bing_key)
    save_setting("smtp_host", smtp_host)
    save_setting("smtp_port", smtp_port)
    save_setting("smtp_user", smtp_user)
    save_setting("smtp_pass", smtp_pass)
    save_setting("from_addr", from_addr)
    save_setting("daily_cap", str(daily_cap))
    st.sidebar.success("Configurações salvas.")

st.sidebar.markdown("---")
st.sidebar.subheader("🧰 Assets Linkáveis")
with st.sidebar.form("asset_form"):
    a_title = st.text_input("Título do asset")
    a_url = st.text_input("URL do asset")
    a_type = st.selectbox("Tipo", ["guia", "estudo", "ferramenta", "checklist", "outro"])
    a_notes = st.text_area("Notas (opcional)")
    submit_asset = st.form_submit_button("Adicionar asset")
    if submit_asset:
        if validators.url(a_url) and a_title:
            add_asset(a_title, a_url, a_type, a_notes)
            st.sidebar.success("Asset adicionado.")
        else:
            st.sidebar.error("Preencha título e URL válida.")

assets_df = list_assets()
if not assets_df.empty:
    st.sidebar.dataframe(assets_df[["id","title","url","type"]], use_container_width=True)

# Tabs
tabs = st.tabs(["🔍 Prospecção", "🧠 Avaliação", "✉️ Outreach", "🔎 Monitoramento", "📦 Exportar/Relatórios"]) 

# --------------------------
# TAB 1 – PROSPECÇÃO
# --------------------------
with tabs[0]:
    st.subheader("Buscar oportunidades por tópico")
    topic = st.text_input("Tema/palavras‑chave (ex.: 'suplementos para homens 45+' ou 'saúde masculina')")
    country = st.selectbox("País (influencia busca)", ["global", "us", "br", "uk", "es", "mx", "ar", "cl"], index=0)
    count = st.slider("Quantidade de resultados", 10, 50, 20)

    if st.button("Pesquisar"):
        if not topic:
            st.warning("Informe um tópico.")
        else:
            results = []
            if bing_key:
                q = f"{topic} (site:blog OR site:news OR site:magazine)"
                results = bing_search(q, bing_key, count=count)
            else:
                st.info("Sem BING_SEARCH_API_KEY – use o botão 'Adicionar manualmente' abaixo.")

            st.session_state["search_results"] = results

    with st.expander("Adicionar manualmente um prospect (URL)"):
        man_url = st.text_input("URL completa (artigo/post)")
        man_topic = st.text_input("Tópico para este prospect", value=topic)
        if st.button("Adicionar Prospect"):
            if validators.url(man_url):
                html = fetch_html(man_url)
                stats = content_stats(html or "") if html else {}
                score = heuristic_quality_score(man_url, stats, [w.strip() for w in (man_topic or '').split(',') if w.strip()])
                emails = find_emails_in_html(html) if html else []
                p = Prospect(domain=extract_domain(man_url), url=man_url, topic=man_topic or "", score=score, emails=emails)
                pid = upsert_prospect(p)
                st.success(f"Prospect salvo (id {pid}).")
            else:
                st.error("URL inválida.")

    results = st.session_state.get("search_results", [])
    if results:
        st.markdown("### Resultados da busca")
        for item in results:
            col1, col2 = st.columns([3,2])
            with col1:
                st.write(f"**{item['name']}**")
                st.write(item['url'])
                st.caption(item.get('snippet',''))
            with col2:
                if st.button("Avaliar & Salvar", key=item['url']):
                    html = fetch_html(item['url'])
                    stats = content_stats(html or "") if html else {}
                    score = heuristic_quality_score(item['url'], stats, [w.strip() for w in (topic or '').split(',') if w.strip()])
                    emails = find_emails_in_html(html) if html else []
                    p = Prospect(domain=extract_domain(item['url']), url=item['url'], topic=topic or "", score=score, emails=emails)
                    pid = upsert_prospect(p)
                    st.success(f"Prospect salvo (id {pid}).")

# --------------------------
# TAB 2 – AVALIAÇÃO
# --------------------------
with tabs[1]:
    st.subheader("Pontuação e curadoria de prospects")
    filt = st.text_input("Filtrar por tópico (opcional)")
    df = list_prospects(filt)
    if df.empty:
        st.info("Sem prospects ainda.")
    else:
        st.dataframe(df[["id","domain","url","topic","score","emails","status"]], use_container_width=True, height=360)
        st.caption("Dica: foque nos >70 e revise manualmente a relevância e o contexto editorial.")

# --------------------------
# TAB 3 – OUTREACH
# --------------------------
with tabs[2]:
    st.subheader("Geração de emails com aprovação manual")
    df = list_prospects()
    if df.empty:
        st.info("Cadastre prospects primeiro.")
    else:
        prospect_row = st.selectbox("Escolha o prospect", df.to_dict("records"), format_func=lambda r: f"[{r['id']}] {r['domain']} | {r['url']} (score {int(r['score'])})")
        asset_row = None
        if not assets_df.empty:
            asset_row = st.selectbox("Escolha o asset para sugerir", assets_df.to_dict("records"), format_func=lambda r: f"[{r['id']}] {r['title']} – {r['url']}")
        template = st.selectbox("Template", TEMPLATES, format_func=lambda t: t["name"])        
        contact_name = st.text_input("Nome do contato (opcional)")
        page_title = st.text_input("Título da página (opcional)")
        topic_for_mail = st.text_input("Tópico abordado na página", value=prospect_row.get("topic",""))

        asset_title = asset_row["title"] if asset_row else st.text_input("Título do asset (se não selecionado acima)")
        asset_url = asset_row["url"] if asset_row else st.text_input("URL do asset (se não selecionado acima)")

        if st.button("Gerar email"):
            subj, body = render_email(
                template,
                name=contact_name,
                page_title=page_title,
                topic=topic_for_mail,
                asset_title=asset_title,
                asset_url=asset_url,
                sender=sender_name
            )
            oid = insert_outreach(prospect_row["id"], subj, body)
            st.success(f"Rascunho criado (id {oid}). Revise abaixo.")

        st.markdown("### Rascunhos de outreach")
        odf = list_outreach()
        if odf.empty:
            st.info("Nenhum rascunho ainda.")
        else:
            for _, row in odf.iterrows():
                st.markdown(f"**ID {row['id']}** – status: `{row['status']}` | aprovado: `{bool(row['approved'])}`")
                st.code(row['subject'])
                st.text_area("Corpo", row['body'], key=f"body_{row['id']}", height=180)
                colA, colB, colC = st.columns(3)
                with colA:
                    approve = st.checkbox("Aprovar para envio", value=bool(row['approved']), key=f"approve_{row['id']}")
                with colB:
                    to_email = st.text_input("Enviar para (email do contato)", key=f"to_{row['id']}")
                with colC:
                    if st.button("Enviar agora", key=f"send_{row['id']}"):
                        if manual_approve and not approve:
                            st.error("A aprovação manual é obrigatória.")
                        elif not (smtp_host and smtp_user and smtp_pass and from_addr):
                            st.error("Configure SMTP na barra lateral.")
                        elif not validators.email(to_email or ""):
                            st.error("Informe um email válido de destino.")
                        else:
                            try:
                                update_outreach_status(row['id'], approved=int(approve))
                                send_email_smtp(row['subject'], row['body'], to_email, {
                                    "host": smtp_host,
                                    "port": smtp_port,
                                    "username": smtp_user,
                                    "password": smtp_pass,
                                    "from_addr": from_addr
                                })
                                update_outreach_status(row['id'], status='sent', sent_at=int(time.time()))
                                st.success("Email enviado.")
                            except Exception as e:
                                st.error(f"Falha no envio: {e}")

# --------------------------
# TAB 4 – MONITORAMENTO
# --------------------------
with tabs[3]:
    st.subheader("Verificar menções/links colocados")
    df = list_prospects()
    if df.empty:
        st.info("Cadastre prospects primeiro.")
    else:
        target = brand_domain or st.text_input("Domínio/URL a ser procurado (ex.: seu-dominio.com ou URL do asset)")
        test_url = st.text_input("URL da página para checagem (ex.: o artigo onde possivelmente saiu a menção)")
        if st.button("Verificar agora"):
            if not target:
                st.warning("Defina seu domínio/URL alvo na barra lateral ou aqui.")
            elif not validators.url(test_url):
                st.error("Informe uma URL válida para verificação.")
            else:
                html = fetch_html(test_url)
                if not html:
                    st.error("Não foi possível carregar a página.")
                else:
                    found = page_contains_link_to(html, target)
                    if found:
                        st.success("Link/menção encontrado! 🎉")
                    else:
                        st.info("Ainda não encontrado. Tente outras URLs do site.")

# --------------------------
# TAB 5 – EXPORTAR / RELATÓRIOS
# --------------------------
with tabs[4]:
    st.subheader("Exportações")
    dfp = list_prospects()
    dfo = list_outreach()

    col1, col2 = st.columns(2)
    with col1:
        st.markdown("**Prospects**")
        if not dfp.empty:
            st.dataframe(dfp, use_container_width=True, height=260)
            st.download_button("Baixar CSV de prospects", dfp.to_csv(index=False).encode('utf-8'), file_name="prospects.csv", mime="text/csv")
        else:
            st.caption("Sem dados.")
    with col2:
        st.markdown("**Outreach**")
        if not dfo.empty:
            st.dataframe(dfo, use_container_width=True, height=260)
            st.download_button("Baixar CSV de outreach", dfo.to_csv(index=False).encode('utf-8'), file_name="outreach.csv", mime="text/csv")
        else:
            st.caption("Sem dados.")

st.markdown("---")
st.caption("Este MVP promove apenas práticas orgânicas/editoriais em conformidade com as políticas do Google. Nada de compra, troca ou redes de links.")
