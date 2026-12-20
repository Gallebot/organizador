# Backend de Organizador

Flask y SQLite sirven la interfaz web y la API JSON `/api/v1` del cliente iOS. El [README principal](../README.md) explica la arquitectura y el arranque con Docker. El [despliegue privado](../docs/despliegue.md) documenta las opciones de servidor.

## Uso local sin Docker

Ejecuta desde `backend/` con Python 3.14:

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python manage.py set-password
.venv/bin/python manage.py seed
.venv/bin/python manage.py run
```

En PowerShell, crea el entorno con `py -3.14 -m venv .venv` y usa `.\.venv\Scripts\python.exe` en los demás comandos. La contraseña debe tener al menos 10 caracteres. Abre **http://127.0.0.1:8080/login**. El paso opcional `seed` llena una base vacía con datos ficticios de demostración.

SQLite, la clave de sesión y los adjuntos viven en `data/`. Usa `ORGANIZADOR_DATA_DIR` para elegir otro directorio. Para correr las pruebas usa `.venv/bin/python -m pytest -q` o su equivalente en PowerShell.

## Estados de cuenta

**Estados PDF** extrae texto en el servidor con pypdf. La propuesta permite revisar fechas, saldos y movimientos antes de confirmar qué agregar, corregir o vincular. Para PDFs cifrados, escaneados o con un formato que las reglas no reconozcan, la web permite completar la propuesta manualmente. Los documentos guardados requieren autenticación y las decisiones quedan en el historial.

## Gemini

Configura `GEMINI_API_KEY` en el entorno del servidor o en el archivo privado `data/gemini_api_key`. Puedes elegir el modelo y su respaldo con `GEMINI_MODEL` y `GEMINI_FALLBACK_MODEL`. Después, habilita el envío en **Asistente** en la web. El usuario puede revocarlo desde esa pantalla. El ranking local de tarjetas para una compra funciona sin Gemini.

Los borradores se revisan antes de confirmar. El contrato documenta el [registro en lenguaje natural](../docs/asistente-contrato.md) y el [envío de estados de cuenta al asistente](../docs/proyectos-contrato.md#leer-un-estado-de-cuenta-pdf-o-foto).

## API móvil

| Método | Ruta | Uso |
| --- | --- | --- |
| POST/DELETE | `/api/v1/session` | Iniciar o cerrar sesión |
| GET | `/api/v1/dashboard` | Panel y próximas fechas |
| GET/POST | `/api/v1/cards` | Listar o crear tarjetas |
| GET/PATCH | `/api/v1/cards/{id}` | Consultar o editar una tarjeta |
| GET/POST | `/api/v1/movements` | Listar o crear gastos y pagos |
| GET/PATCH | `/api/v1/movements/{id}` | Consultar o editar un movimiento |
| POST | `/api/v1/payments/{id}/complete` | Marcar un pago programado como realizado |

La API usa tokens Bearer. Las mutaciones anteriores, salvo las de sesión, requieren `Idempotency-Key`. Para editar, envía la revisión como `If-Match: "3"`. Los errores siguen el formato `{"error":{"code":"...","message":"..."}}`.
