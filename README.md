# 🧠 Crypto Brain

IA própria em Python que analisa as **200 moedas mais negociadas da Binance** (API pública, sem chave), avisa no **Telegram** a hora de comprar, acompanha as moedas que você comprou até o **lucro que você pediu** e alerta quando uma delas ameaça **despencar**. Vem com um painel com um **cérebro animado**.

> ⚠️ Ferramenta de apoio à decisão, **não é recomendação financeira**. Cripto é muito volátil: nenhum sinal garante lucro. Invista só o que pode perder.

## Como o cérebro funciona

| Parte | O que faz |
|---|---|
| **Instinto (regras)** | Tendência 7d/30d, alta saudável em 24h, recuo em tendência de alta, RSI, MACD, volume x preço, liquidez, queda forte na última hora → nota de 0 a 100 |
| **Rede neural própria** | Aprende sozinha. A cada varredura "fotografa" 25 moedas, espera 24h e confere se subiram ≥3%. Também aprende com cada sinal que enviou e com cada venda sua. |
| **Decisão** | Nota final = mistura dos dois. A rede começa com peso 0% e ganha voz até 60% conforme acumula experiência. |
| **Detector de perigo** | Quedas em 1h/24h, MACD virando, RSI fraco, volume disparando na queda, distância do topo → nota de perigo 0–100 |
| **Alvo/stop sugeridos** | Calculados pela volatilidade de cada moeda |

O histórico de preços e tudo o que o cérebro aprendeu ficam em `data/brain.db`, então ele não esquece nada quando você reinicia.

## Instalação (Windows, Mac ou Linux)

1. Instale o Python 3.10 ou mais novo.
2. Na pasta do projeto (para rodar no seu computador):
   ```bash
   pip install -r requirements.txt
   ```
3. Teste sem chave nenhuma (mercado simulado):
   ```bash
   python main.py --demo
   ```
   Abra **http://127.0.0.1:8080** e veja o cérebro.

## Configuração

Os dados de mercado vêm da **API pública da Binance**: não precisa de chave nenhuma.

Só falta o **Telegram**, configurado direto no painel:

1. No Telegram, fale com o **@BotFather**, mande `/newbot` e copie o token.
2. Abra o painel (`http://IP_DA_VPS:8080`) e clique em **⚙️ Configurações**.
3. No primeiro acesso, crie a **senha de administrador**. Ela protege essa tela.
4. Cole o token e clique em **Salvar**. O app confere o token com o Telegram e liga o bot na hora, sem reiniciar.
5. Mande **/start** para o seu bot. Pronto, ele passa a ser seu (outras pessoas são bloqueadas).

O token fica guardado só no banco de dados da VPS (`data/brain.db`), nunca no GitHub.

## Comandos no Telegram

| Comando | Exemplo |
|---|---|
| Registrar compra | `/comprei SOL 142.5 15%` |
| …em linguagem natural | `comprei sol a 142,5 quero 15% de lucro, stop 8, investi 500` |
| Sem preço (usa o atual) e sem lucro (ele pergunta) | `/comprei SOL` → *"Quanto % de lucro você quer?"* → `15` |
| Registrar venda (ele aprende com o resultado) | `/vendi SOL 165` |
| Mudar alvo / stop | `/lucro SOL 20` · `/stop SOL 5` |
| Carteira com lucro agora | `/carteira` |
| Análise de uma moeda | `/analise BTC` |
| Melhores oportunidades | `/top` |
| O que o cérebro aprendeu | `/cerebro` |

## Alertas que você recebe

- 🟢 **Hora de comprar?** — nota ≥ 72, com motivos, alvo e stop sugeridos
- 👀 **Chegando no alvo** — 80% do lucro desejado
- 🎯💰 **Hora de vender** — bateu seu alvo; ele diz se o impulso ainda está forte ou se é melhor realizar
- ⚠️ **Devolvendo o lucro** — já passou do alvo e caiu 3% do topo
- 🛑 **Stop atingido**
- 🚨 **Pode despencar** — perigo ≥ 60/100, com os motivos
- 🌪️ **Mercado em queda forte** — top 20 caindo em média 2,5% na última hora

## Ajustes finos (`.env`)

- `BUY_SCORE_THRESHOLD` — mais alto = menos sinais, mais seletivos
- `CONVERT=BRL` — tudo em reais
- `LEARN_HORIZON_HOURS` / `LEARN_WIN_PCT` — o que o cérebro considera um "acerto"
- `MIN_VOLUME_USD` — ignora moedas com pouca liquidez

## Deixar rodando 24h (hospedagem)

O app precisa ficar **sempre ligado** para vigiar o mercado e ouvir o Telegram.

❌ **Vercel / Netlify / funções serverless não servem.** Elas só rodam por alguns segundos quando chega uma requisição e depois desligam, apagando também o banco de dados. É daí que vem o erro `PYTHON_ENTRYPOINT_NOT_FOUND`.

✅ **Use um destes:**

**Railway** (mais fácil)
1. Suba a pasta para um repositório no GitHub (sem o arquivo `.env`!).
2. Em railway.app: *New Project → Deploy from GitHub* e escolha o repositório.
3. Em *Variables*, crie as variáveis do `.env.example` (o token do Telegram também pode ser colado depois pelo painel).
4. Em *Volumes*, monte um volume em `/app/data` para o cérebro não perder a memória a cada deploy.
5. Ele detecta o `Procfile` sozinho. Em *Settings → Networking*, gere um domínio para abrir o painel.

**Render**: crie um *Web Service* com Start Command
`gunicorn main:app --workers 1 --threads 4 --timeout 120 --bind 0.0.0.0:$PORT`
e adicione um *Disk* em `/opt/render/project/src/data`. O plano grátis "dorme" sem acesso, por isso use um plano pago.

**VPS / PC / Raspberry Pi**: `python main.py` (ou `docker build -t crypto-brain . && docker run -d --env-file .env -v $(pwd)/data:/app/data -p 8080:8080 crypto-brain`).

⚠️ Sempre **1 worker** só: mais de um abriria vários cérebros e bots duplicados.

## Arquivos

```
main.py          inicia tudo
brain.py         o cérebro (indicadores + rede neural que aprende)
engine.py        varredura, sinais, vigilância das posições, aprendizado
telegram_bot.py  bot e entendimento das suas mensagens
binance.py       dados de mercado da Binance (sem chave)
settings.py      configurações salvas pelo painel
storage.py       memória (SQLite)
dashboard.py     servidor do painel
web/index.html   painel com o cérebro animado
demo.py          mercado simulado
```
