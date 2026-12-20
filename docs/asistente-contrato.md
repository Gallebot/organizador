# Contrato API del asistente de registro

Todas las rutas requieren `Authorization: Bearer <token>`. Importes en centavos enteros, fechas `AAAA-MM-DD`.
Errores con el formato habitual `{ "error": { "code": "...", "message": "..." } }`.

## POST /api/v1/assistant/interpret

Interpreta una petición en lenguaje natural y guarda un **borrador** (no modifica saldos).

Petición:

```json
{ "text": "hice una compra de 6000 a 6 MSI con la Oro en Almacén Sol de Tinta", "previous_draft_id": 12 }
```

- `text` obligatorio, 1–500 caracteres.
- `previous_draft_id` opcional: borrador anterior que el usuario está corrigiendo ("no, con la Cuarzo").

Respuesta 200:

```json
{
  "draft_id": 13,
  "kind": "acciones",
  "message": "Plan MSI: $6,000.00 a 6 meses en Oro (Almacén Sol de Tinta), hoy. ¿Lo guardo?",
  "ready": true,
  "missing_card": false,
  "actions": [
    {
      "type": "msi",
      "summary": "MSI · $6,000.00 en 6 cuotas de $1,000.00 · Oro · Almacén Sol de Tinta · 12 oct 2026",
      "card_id": 3,
      "card_alias": "Oro",
      "description": "Almacén Sol de Tinta",
      "amount_c": 600000,
      "date": "2026-10-12",
      "status": "activo",
      "category": null,
      "payment_type": null,
      "installments": 6,
      "installment_c": 100000,
      "missing": [],
      "ready": true
    }
  ]
}
```

- `kind`:
  - `"acciones"`: hay `actions` (1–5) y `draft_id`. Se confirma con la ruta de abajo.
  - `"respuesta"`: era una pregunta ("¿cuánto debo en la Oro?"); `message` trae la respuesta, `actions` vacío, `draft_id` null.
  - `"aclaracion"`: no se entendió; `message` trae una pregunta para el usuario, `actions` vacío, `draft_id` null.
- `type` de acción: `"gasto"`, `"pago"`, `"msi"` o `"reembolso"`.
  - gasto: `status` `confirmado`/`pendiente`, `category` opcional.
  - pago: `status` `realizado`/`programado`, `payment_type` `no_intereses`/`minimo`/`parcial`/`otro`.
  - msi: `status` `activo`, `installments` (2–60) e `installment_c`.
  - reembolso: `status` `confirmado`, `amount_c` positivo. Al confirmar se guarda como movimiento `ajuste` con importe negativo y descripción «Reembolso <comercio>»; en `created` aparece con `type` `"reembolso"`.
- `missing`: campos que faltan (`"tarjeta"`, `"monto"`, `"descripcion"`, `"meses"`). `ready` es false si falta algo.
- `ready` (raíz): todas las acciones están listas.
- `missing_card` (raíz): lo único que falta es la tarjeta en al menos una acción; el cliente puede pedir elegirla y mandarla en `card_id` al confirmar.

Errores: `503 ai_unavailable` (IA desactivada, sin clave o Gemini falló; `message` explica), `422 invalid_field`.

## POST /api/v1/assistant/drafts/{id}/confirm

Requiere `Idempotency-Key`. Cuerpo `{}` o `{ "card_id": 3 }` (se aplica solo a acciones sin tarjeta).

Respuesta 201:

```json
{
  "message": "Listo: guardé el plan MSI de $6,000.00 en Oro.",
  "created": [ { "type": "msi", "id": 41 } ]
}
```

Errores: `404 not_found`, `409 draft_used` (ya confirmado/descartado), `409 draft_expired` (más de 30 min), `422 draft_incomplete` (faltan datos), `422 invalid_field` (tarjeta inexistente).

## POST /api/v1/assistant/drafts/{id}/discard

Requiere `Idempotency-Key`. Cuerpo `{}`. Respuesta 200 `{ "ok": true }`.

## Proyectos y estados de cuenta

Los tipos `proyecto_gasto`, `proyecto_nuevo` y `estado_cuenta`, y `POST /assistant/statement`, están en `docs/proyectos-contrato.md`.
