#!/usr/bin/env bash
# Instala o actualiza "Finanzas de la Casa" en un contenedor Debian (Proxmox LXC).
# Uso:  bash install.sh            (primera vez o para actualizar)
set -e
APP_DIR=/opt/finanzas
DATA_DIR=/opt/finanzas-data
REPO_URL="${REPO_URL:-$(git -C "$(dirname "$0")" config --get remote.origin.url 2>/dev/null || true)}"
PORT="${PORT:-80}"

echo "==> Instalando paquetes del sistema"
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip git sqlite3 >/dev/null

if [ ! -d "$APP_DIR/.git" ]; then
  if [ -z "$REPO_URL" ]; then echo "Indica la dirección del repositorio: REPO_URL=https://github.com/USUARIO/finanzas-casa.git bash install.sh"; exit 1; fi
  echo "==> Descargando la app de $REPO_URL"
  git clone -q "$REPO_URL" "$APP_DIR"
else
  echo "==> Actualizando la app"
  git -C "$APP_DIR" pull -q
fi

mkdir -p "$DATA_DIR"
if [ -f "$DATA_DIR/finanzas.db" ]; then
  mkdir -p "$DATA_DIR/respaldos"
  sqlite3 "$DATA_DIR/finanzas.db" ".backup '$DATA_DIR/respaldos/antes-de-actualizar-$(date +%Y%m%d-%H%M).db'"
  ls -t "$DATA_DIR"/respaldos/antes-de-actualizar-*.db | tail -n +11 | xargs -r rm
fi

echo "==> Preparando Python"
[ -d "$APP_DIR/.venv" ] || python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install -q --upgrade pip
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"

echo "==> Configurando el servicio"
cat > /etc/systemd/system/finanzas.service <<UNIT
[Unit]
Description=Finanzas de la Casa
After=network.target

[Service]
Environment=DATA_DIR=$DATA_DIR
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port $PORT --proxy-headers
Restart=always

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable -q finanzas
systemctl restart finanzas

# respaldo diario a las 3:00, se guardan 30 días
cat > /etc/cron.daily/finanzas-respaldo <<CRON
#!/bin/sh
mkdir -p $DATA_DIR/respaldos
sqlite3 $DATA_DIR/finanzas.db ".backup '$DATA_DIR/respaldos/diario-\$(date +%Y%m%d).db'"
find $DATA_DIR/respaldos -name 'diario-*.db' -mtime +30 -delete
CRON
chmod +x /etc/cron.daily/finanzas-respaldo

IP=$(hostname -I | awk '{print $1}')
echo ""
echo "==> Listo. Abre http://$IP$( [ "$PORT" = 80 ] || echo ":$PORT" ) en el navegador."
