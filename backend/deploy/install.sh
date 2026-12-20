#!/bin/sh
# Uso (en el servidor, como root):  sh install.sh /ruta/organizador.tar.gz [/ruta/organizador.db]
# Instala/actualiza la app en /opt/organizador. Los datos viven en /var/lib/organizador y NUNCA se sobrescriben
# (salvo que se pase un .db y todavía no exista uno).
set -e
TAR="$1"; DB="$2"
[ -f "$TAR" ] || { echo "Falta el paquete .tar.gz"; exit 1; }
id organizador >/dev/null 2>&1 || useradd -r -m -d /var/lib/organizador -s /usr/sbin/nologin organizador
mkdir -p /opt/organizador /var/lib/organizador
tar xzf "$TAR" -C /opt/organizador
apt-get install -y python3-venv >/dev/null
[ -d /opt/organizador/.venv ] || python3 -m venv /opt/organizador/.venv
/opt/organizador/.venv/bin/pip install -q -r /opt/organizador/requirements.txt
if [ -n "$DB" ] && [ ! -f /var/lib/organizador/organizador.db ]; then
  cp "$DB" /var/lib/organizador/organizador.db
fi
chown -R organizador: /var/lib/organizador
chown -R root: /opt/organizador
cp /opt/organizador/deploy/organizador.service /etc/systemd/system/organizador.service
systemctl daemon-reload
systemctl enable --now organizador
systemctl restart organizador
sleep 2
systemctl is-active organizador
curl -s -o /dev/null -w "app local: HTTP %{http_code}\n" http://127.0.0.1:8410/login
echo
echo "Falta (una sola vez):"
echo " 1) Contraseña:  sudo -u organizador env ORGANIZADOR_DATA_DIR=/var/lib/organizador /opt/organizador/.venv/bin/python /opt/organizador/manage.py set-password"
echo " 2) Clave Gemini: sudo sh -c 'echo GEMINI_API_KEY=... > /etc/organizador.env' && sudo chmod 600 /etc/organizador.env && sudo systemctl restart organizador"
echo " 3) nginx: pegar deploy/nginx-tarjetas.conf dentro del server{} y ejecutar: sudo nginx -t && sudo systemctl reload nginx"
