# Organizador

App para llevar mis tarjetas de crédito: cuánto debo en cada una, cuándo corta y cuándo vence, qué tengo a meses sin intereses y qué pagos vienen. Tiene app de iPhone, versión web y un backend que corre en un servidor propio.

**Demo web:** https://organizador-demo-b937.onrender.com (usuario `demo`, contraseña `demo1234`, datos ficticios; la IA está simulada; si estaba dormida, la primera carga tarda cerca de un minuto).

iOS: SwiftUI · Swift Charts · App Intents · Keychain
Backend y web: Python · Flask · SQLite · Jinja · Chart.js · pypdf · Docker

```mermaid
flowchart LR
    App["App iOS"] <-->|"API REST"| Flask["Flask: API y web"]
    Navegador --> Flask
    Flask <--> SQLite[(SQLite)]
    Flask -.->|opcional| Gemini
```

## Qué tiene

- Panel con saldo, crédito disponible, utilización y las próximas fechas de corte y pago.
- Gastos, pagos programados, cargos recurrentes, compras a MSI, calendario y exportación a CSV.
- Proyectos (un viaje, una remodelación) con presupuesto y gastos compartidos.
- Conciliación contra el estado de cuenta: el PDF se lee en el servidor y se marcan las diferencias.
- Asistente en lenguaje natural desde la web, la app o Siri: "compré unos tenis de 6,000 a 6 MSI con la Azul". No guarda nada directo: arma un borrador, te dice qué entendió y espera a que confirmes.
- La app funciona sin conexión y sincroniza cuando vuelve a ver el servidor.

## Algunas decisiones

- **Sin cobros duplicados.** Cada operación de la app lleva una `Idempotency-Key`; si la red falla y se reintenta, el servidor reconoce la operación y no la aplica dos veces.
- **Sin pisar cambios.** Las ediciones mandan la revisión del registro (`If-Match`). Si alguien lo cambió desde la web mientras tanto, la API responde con conflicto en lugar de sobrescribir.
- **Local-first.** Cada cambio se guarda primero en una cola en el teléfono y se envía en orden. Los ids temporales se reemplazan por los del servidor cuando llega la respuesta. Lo explico en [ios/LOCAL_FIRST.md](ios/LOCAL_FIRST.md).
- **Cuidado con lo que se manda a la IA.** Gemini es opcional y requiere consentimiento. Solo recibe la petición y los alias de las tarjetas; la tarjeta se identifica en el servidor y cualquier cosa que parezca un número de tarjeta se borra antes de enviar.
- Los importes se manejan siempre en centavos enteros, nunca con flotantes.
- La API guarda solo el hash de los tokens de sesión; el iPhone guarda el token en el Keychain.

## Correr el backend

```sh
docker build -t organizador backend
docker run -d --name organizador -p 8410:8410 -v organizador-data:/data organizador
docker exec -it organizador python manage.py set-password
docker exec organizador python manage.py seed    # datos ficticios de ejemplo
```

Luego entra a `http://127.0.0.1:8410`. La demo pública se describe en [docs/demo.md](docs/demo.md) y el despliegue en servidor en [docs/despliegue.md](docs/despliegue.md).

## Instalar en tu iPhone

Cada quien usa su propio servidor y sus propios datos. Necesitas una Mac con Xcode, un Apple ID (sirve una cuenta gratuita) y un servidor con el backend corriendo.

Si solo quieres ver que funciona, salta el paso 1 y en la pantalla de inicio toca **Probar demo**: entra al servidor de demostración con datos ficticios, sin contraseña ni Tailscale.

1. **Levanta tu backend con HTTPS.** La app solo acepta direcciones `https://`. La forma más sencilla es Docker más Tailscale Serve, como se explica en [docs/despliegue.md](docs/despliegue.md); instala Tailscale también en el iPhone. Fija tu contraseña con `python manage.py set-password` y no cargues `seed` si vas a usar tus datos reales.
2. **Abre `ios/Organizador.xcodeproj`** y selecciona el target *Organizador* → *Signing & Capabilities*.
3. **En *Team* elige tu Apple ID**, y cambia el *Bundle Identifier* `com.gallebot.organizador` por uno tuyo, por ejemplo `com.tunombre.organizador`. El original ya está registrado en otra cuenta, así que Xcode no te dejará firmar con él.
4. Conecta el iPhone, actívale el **Modo de desarrollador** (Ajustes → Privacidad y seguridad) y dale *Run*. La primera vez confía en tu certificado en Ajustes → General → VPN y gestión de dispositivos.
5. En la app escribe la dirección de tu servidor (por ejemplo `https://tu-servidor.tu-tailnet.ts.net`) y tu contraseña.

Con una cuenta gratuita la app deja de abrir a los 7 días y hay que volver a darle *Run* desde Xcode; tus datos siguen en el servidor. Puedes tener hasta 3 apps instaladas así. Requiere iOS 17 o posterior.

## Pruebas

```sh
cd backend && python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/pytest
swift test --package-path ios/OrganizadorCore     # en macOS
```

La app se abre con `ios/Organizador.xcodeproj` (iOS 17+). Para instalarla en un iPhone, sigue [Instalar en tu iPhone](#instalar-en-tu-iphone).

MIT
