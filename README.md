# Backlink Builder Ético – MVP (Streamlit)

App para **prospecção, avaliação, outreach com aprovação manual e monitoramento** de backlinks **sem** compra/troca/PBN, conforme políticas do Google.

## 📦 Arquivos do projeto
- `app.py` → o código principal (copie do canvas desta conversa).
- `requirements.txt` → dependências do Python (usado no deploy).
- `README.md` → este guia.
- (opcional) `.streamlit/secrets.toml` → segredos em ambiente local (na nuvem use *Settings → Secrets*).

## ▶️ Rodando localmente
```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

## ☁️ Deploy no Streamlit Community Cloud
1. Crie um repositório no **GitHub** (ex.: `backlink-builder`).
2. Adicione **app.py**, **requirements.txt** e **README.md**. Faça *commit*.
3. Acesse **streamlit.app** → **Create app** → conecte ao GitHub → escolha o repo/branch e `app.py`.
4. **Deploy**.
5. Após subir, configure segredos em: **⋯ → Settings → Secrets** (exemplo abaixo).

### 🔐 Exemplo de `Secrets` (TOML)
```toml
BING_SEARCH_API_KEY = "sua_chave"         # opcional
SMTP_HOST = "smtp.seuprovedor.com"        # opcional
SMTP_PORT = "465"
SMTP_USERNAME = "usuario"
SMTP_PASSWORD = "senha"
FROM_ADDR = "voce@dominio.com"
```

> No código atual você também pode preencher dados pela **sidebar**. Para mais segurança, prefira *Secrets* no painel.

## 🧪 Teste rápido após o deploy
- Adicione **um asset linkável** na sidebar.
- Faça uma **busca de prospects** (ou adicione manualmente uma URL).
- Gere um **rascunho de email** (outreach) — envio apenas com **aprovação manual** e SMTP configurado.
- Use a aba **Monitoramento** para checar se uma página já contém link/menção ao seu domínio.

## 🛠️ Dicas e problemas comuns
- **ModuleNotFoundError** → revise `requirements.txt` e rode um *re-deploy*.
- **Erro de envio SMTP na camada gratuita** de alguns hosts → utilize provedores com **API HTTP** (SendGrid/Mailgun/Resend) ou configure SMTP compatível.
- **Desempenho** → limite resultados por busca, evite fazer scraping pesado e utilize **CSV export** para trabalhar em lotes.

---

Feito com ❤️ para ajudar você a conquistar **links editoriais de qualidade** com ética e escala.
