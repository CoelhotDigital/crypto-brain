#!/usr/bin/env bash
# Instalador automático do Crypto Brain para VPS Ubuntu/Debian (ex.: Hostinger)
# Uso:  cd crypto_brain && bash instalar.sh
set -e

VERDE="\033[1;32m"; AZUL="\033[1;36m"; AMARELO="\033[1;33m"; FIM="\033[0m"
passo() { echo -e "\n${AZUL}==> $1${FIM}"; }

if [ "$(id -u)" -ne 0 ]; then
  echo "Rode como root:  sudo bash instalar.sh"; exit 1
fi

PASTA="$(cd "$(dirname "$0")" && pwd)"
cd "$PASTA"

passo "1/5 Instalando o Python (pode levar 1-2 minutos)…"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y >/dev/null
apt-get install -y python3 python3-venv python3-pip >/dev/null
echo "ok"

passo "2/5 Instalando as bibliotecas do app…"
python3 -m venv venv
./venv/bin/pip install --quiet --upgrade pip
./venv/bin/pip install --quiet -r requirements.txt
echo "ok"

passo "3/5 Configurando suas chaves…"
if [ ! -f .env ]; then
  cp .env.example .env
fi
ATUAL_CMC=$(grep -E '^CMC_API_KEY=' .env | cut -d= -f2-)
ATUAL_TG=$(grep -E '^TELEGRAM_TOKEN=' .env | cut -d= -f2-)

if [ -z "$ATUAL_CMC" ] || [ "$ATUAL_CMC" = "coloque_sua_chave_aqui" ]; then
  echo -e "${AMARELO}Cole sua chave da CoinMarketCap e aperte Enter:${FIM}"
  read -r CMC
  sed -i "s|^CMC_API_KEY=.*|CMC_API_KEY=${CMC}|" .env
fi
if [ -z "$ATUAL_TG" ] || [[ "$ATUAL_TG" == 123456789:* ]]; then
  echo -e "${AMARELO}Cole o token do seu bot do Telegram (do @BotFather) e aperte Enter:${FIM}"
  read -r TG
  sed -i "s|^TELEGRAM_TOKEN=.*|TELEGRAM_TOKEN=${TG}|" .env
fi
echo -e "${AMARELO}Quer os preços em reais (BRL) ou dólar (USD)? [BRL/USD] (Enter = USD):${FIM}"
read -r MOEDA
MOEDA=$(echo "${MOEDA:-USD}" | tr '[:lower:]' '[:upper:]')
if [ "$MOEDA" = "BRL" ] || [ "$MOEDA" = "USD" ]; then
  sed -i "s|^CONVERT=.*|CONVERT=${MOEDA}|" .env
fi
chmod 600 .env
echo "ok"

passo "4/5 Criando o serviço para rodar 24h (e voltar sozinho se a VPS reiniciar)…"
cat > /etc/systemd/system/crypto-brain.service <<EOF
[Unit]
Description=Crypto Brain
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=${PASTA}
ExecStart=${PASTA}/venv/bin/python main.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable crypto-brain >/dev/null 2>&1
systemctl restart crypto-brain
echo "ok"

passo "5/5 Conferindo…"
sleep 8
if systemctl is-active --quiet crypto-brain; then
  echo -e "${VERDE}"
  echo "✅ CRYPTO BRAIN INSTALADO E RODANDO!"
  echo ""
  echo "👉 Agora abra o seu bot no Telegram e mande:  /start"
  echo -e "${FIM}"
  echo "Comandos úteis:"
  echo "  ver se está rodando ...  systemctl status crypto-brain"
  echo "  ver o que ele faz ......  journalctl -u crypto-brain -f   (Ctrl+C para sair)"
  echo "  reiniciar ..............  systemctl restart crypto-brain"
  echo "  parar ..................  systemctl stop crypto-brain"
  echo "  mudar as chaves ........  nano ${PASTA}/.env   e depois reiniciar"
else
  echo -e "${AMARELO}⚠️ Algo deu errado. Últimas mensagens:${FIM}"
  journalctl -u crypto-brain -n 25 --no-pager
  echo ""
  echo "Confira as chaves com:  nano ${PASTA}/.env   e rode de novo: bash instalar.sh"
fi
