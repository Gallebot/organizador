# Despliegue privado en Ubuntu

La app iOS usa HTTPS. Este ejemplo publica el contenedor exclusivamente dentro de un tailnet mediante Tailscale Serve. En los comandos, el código de `backend/` está en `/srv/organizador/app` y los datos en `/srv/organizador/data`. Usa tu propia dirección en lugar de `https://organizador.example.ts.net`.

## Docker Compose y Tailscale Serve

1. Conecta el servidor y el iPhone al mismo tailnet. Comprueba los clientes con `tailscale status` y habilita MagicDNS y los certificados HTTPS del tailnet si Serve los solicita.
2. Para una actualización, crea y verifica un respaldo con `docker exec organizador python manage.py backup /data/backups`. Conserva la versión previa de la imagen y el archivo `deploy/.env`.
3. Copia el contenido de `backend/` al directorio de la app. Para una instalación nueva, crea el directorio de datos con `sudo install -d -o 1000 -g 1000 -m 0750 /srv/organizador/data`. El servicio Compose se ejecuta con UID y GID 1000.
4. Desde `/srv/organizador/app/deploy`, copia `.env.example` a `.env` al instalar por primera vez. Ajusta los valores del entorno para que Compose solo abra el puerto en loopback y use cookies seguras.

   ```dotenv
   ORGANIZADOR_BIND=127.0.0.1
   ORGANIZADOR_COOKIE_SECURE=1
   ORGANIZADOR_DATA=/srv/organizador/data
   ```

5. Construye y arranca el servicio. El arranque inicializa SQLite y aplica las migraciones. En una instalación nueva fija la contraseña una vez.

   ```sh
   docker compose up -d --build
   docker compose ps
   docker compose logs --tail 80 organizador
   ```

   Para fijar la contraseña inicial ejecuta `docker compose exec organizador python manage.py set-password`.

6. Comprueba el backend en `http://127.0.0.1:8410/login` y activa Serve.

   ```sh
   curl -fsS -o /dev/null http://127.0.0.1:8410/login
   sudo tailscale serve --bg --https=443 http://127.0.0.1:8410
   tailscale serve status
   ```

7. Desde otro equipo del tailnet, usa la dirección HTTPS que imprime Serve. Comprueba que `/login` responde con HTTP 200 y `/api/v1/cards` con HTTP 401 y JSON cuando falta el token. Introduce esa dirección en la app y verifica que un movimiento de prueba aparece también en la web.

Si Serve devuelve `No serve config`, verifica primero la respuesta local y ejecuta el comando en una sesión donde puedas usar `sudo` y completar la habilitación de HTTPS si se solicita. Tailscale Serve limita el acceso al tailnet. [Documentación de Tailscale Serve](https://tailscale.com/docs/reference/tailscale-cli/serve).

## Respaldo y reversión

Los datos y respaldos se conservan en el directorio montado en `/data`. Para revertir una actualización recupera la imagen y configuración anteriores y vuelve a levantar el servicio. Antes de restaurar una base, detén el servicio y conserva una copia del estado actual. Valida compatibilidad de esquema con la versión a la que vas a volver. Si vas a retirar la publicación HTTPS, usa `sudo tailscale serve --https=443 off`.

## Instalación con systemd y nginx

`backend/deploy/install.sh` instala el código en `/opt/organizador`, crea el servicio systemd y usa `/var/lib/organizador` para persistencia. En el servidor, desde una copia de `backend/`:

```sh
tar --exclude='./data' --exclude='./.venv' --exclude='./deploy/.env' --exclude='./dist' -czf /tmp/organizador.tar.gz .
sudo sh deploy/install.sh /tmp/organizador.tar.gz
```

El script admite como segundo argumento un respaldo SQLite para una instalación sin base previa. Fija la contraseña con el comando que imprime. Configura `ORGANIZADOR_COOKIE_SECURE=1` en `/etc/organizador.env` para el sitio HTTPS. Incluye `backend/deploy/nginx-tarjetas.conf` en el bloque HTTPS de nginx, ajusta la subred permitida y recarga tras validar con `sudo nginx -t`. Esta configuración web usa el prefijo `/tarjetas/`. Para iOS, usa la instalación Compose con HTTPS y la API servida en la raíz.

Programa respaldos con `backend/deploy/backup.sh`. Para actualizar, ejecuta el instalador con el nuevo paquete de código. La base permanece en el directorio de datos.
