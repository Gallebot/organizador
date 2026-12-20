# Contrato API: Proyectos, tickets y estados de cuenta con el asistente

Todo bajo `/api/v1`, con `Authorization: Bearer <token>`. Las escrituras marcadas **(M)** exigen `Idempotency-Key`
(16–128 caracteres `[A-Za-z0-9_-]`, p. ej. un UUID) como el resto de la API; un reintento con la misma clave devuelve
la misma respuesta. No usan `If-Match`. Errores: `{"error": {"code", "message"}}` (422 validación, 404, 409).
Importes en centavos (enteros). Fechas `AAAA-MM-DD`.

## Proyecto (respuesta común `Project`)

```json
{
  "id": 1, "name": "Viaje a Puerto Lucero", "start_date": "2026-11-01", "end_date": null,
  "budget_c": 500000, "status": "activo", "notes": null,
  "people": [{"id": 3, "name": "Persona A"}],
  "items": [{
    "id": 7, "description": "Hospedaje", "date": "2026-11-02", "category": "Hotel", "notes": null,
    "split": [0, 3], "has_receipt": true, "total_c": 35500,
    "payments": [
      {"id": 1, "method": "tarjeta", "amount_c": 25500, "card_id": 2, "card_alias": "Oro", "person_id": null, "person_name": null},
      {"id": 2, "method": "efectivo", "amount_c": 10000, "card_id": null, "card_alias": null, "person_id": null, "person_name": null}
    ]
  }],
  "settlements": [{"id": 1, "person_id": 3, "name": "Persona A", "amount_c": 5000, "date": "2026-11-05", "notes": null}],
  "summary": {
    "total_c": 35500, "paid_by_me_c": 35500, "my_share_c": 17750, "budget_left_c": 482250,
    "cash_c": 10000, "others_c": 0,
    "by_card": [{"name": "Oro", "amount_c": 25500}],
    "by_category": [{"name": "Hotel", "amount_c": 35500}],
    "balances": [{"person_id": 3, "name": "Persona A", "paid_c": 0, "share_c": 17750, "settled_c": 5000, "net_c": -12750}]
  }
}
```

- `split`: participantes del reparto en partes iguales; `0` = tú, otros = `people[].id`.
- `method`: `efectivo`, `tarjeta` (con `card_id`; crea el cargo en esa tarjeta) o `persona` (con `person_id`: lo pagó otra persona).
- `balances[].net_c` > 0: le debes a esa persona; < 0: esa persona te debe; 0: a mano.
- `settlements[].amount_c` > 0: la persona te pagó; < 0: tú le pagaste.
- `budget_left_c`: presupuesto − tu parte (`null` sin presupuesto; negativo = te pasaste).

## Endpoints

| Método y ruta | Cuerpo | Respuesta |
|---|---|---|
| `GET /projects` | — | `{"items": [Project]}` |
| `GET /projects/{id}` | — | `Project` |
| `POST /projects` (M) | `{name, start_date?, end_date?, budget_c?, status?, notes?, people?: ["Persona A"]}` | 201 `Project` |
| `PATCH /projects/{id}` (M) | mismos campos menos `people` (parcial) | `Project` |
| `DELETE /projects/{id}` (M) | — | `{"ok": true}` (los cargos a tarjeta se conservan en Gastos) |
| `POST /projects/{id}/people` (M) | `{name}` | 201 `Project` |
| `DELETE /projects/{id}/people/{person_id}` (M) | — | `Project` (409 si esa persona pagó algún gasto) |
| `POST /projects/{id}/items` (M) | `{description, date, category?, notes?, split: [0,3], payments: [{method, amount_c, card_id?, person_id?}]}` | 201 `Project` |
| `PATCH /projects/{id}/items/{item_id}` (M) | igual que crear (completo) | `Project` |
| `DELETE /projects/{id}/items/{item_id}` (M) | — | `Project` (borra también sus cargos a tarjeta) |
| `POST /projects/{id}/settlements` (M) | `{person_id, amount_c (con signo), date, notes?}` | 201 `Project` |
| `DELETE /projects/{id}/settlements/{sid}` (M) | — | `Project` |
| `PUT /projects/{id}/items/{item_id}/receipt` | bytes de la foto (`Content-Type: image/jpeg`), máx. 10 MB | `Project` |
| `GET /projects/{id}/items/{item_id}/receipt` | — | bytes de la imagen |

Para `DELETE` con `Idempotency-Key` se puede enviar sin cuerpo. Crear y editar un gasto devuelven además
`saved_item_id` (id del gasto guardado) para subir su ticket.

## Asistente

`POST /assistant/interpret` (ya existente) ahora también entiende gastos de proyectos y crear proyectos. Nuevos `actions[].type`:
- `proyecto_gasto`: gasto en un proyecto (p. ej. «agrega al viaje a Puerto Lucero 355 de hospedaje, 255 con la Oro y 100 en efectivo»).
- `proyecto_nuevo`: crear un proyecto («nuevo viaje a Villa Bruma con presupuesto de 8000, voy con Persona A y Persona B»).
- `estado_cuenta`: estado de cuenta leído de un archivo (ver abajo).

La forma de `AssistantAction` no cambia (`summary` describe todo); campos extra que pueden venir: `project_name` (string|null)
y, en `estado_cuenta`, `statement` (objeto, abajo). `missing` puede incluir además `proyecto`, `forma de pago`, `fecha de corte`.

### Leer un estado de cuenta (PDF o foto)

`POST /assistant/statement?card_id=<opcional>&filename=<opcional>` con el archivo como cuerpo crudo
(`Content-Type: application/pdf`, `image/jpeg`, `image/png` o `image/heic`), máx. 15 MB. Puede tardar hasta ~90 s.
Responde un `AssistantReply` normal (`kind: "acciones"`) con una acción `estado_cuenta`:

```json
{"type": "estado_cuenta", "summary": "Estado de cuenta · Oro · corte 15 oct · saldo $8,450.00 · 23 movimientos (18 nuevos)",
 "card_id": 2, "card_alias": "Oro", "description": "Estado de cuenta", "amount_c": 845000, "date": "2026-10-15",
 "status": null, "category": null, "payment_type": null, "installments": null, "installment_c": null,
 "missing": [], "ready": true,
 "statement": {"cut_date": "2026-10-15", "due_date": "2026-11-04", "balance_c": 845000, "pay_no_interest_c": 845000,
               "min_payment_c": 42000, "n_txns": 23, "n_new": 18, "n_matched": 4, "n_review": 1}}
```

Si no se identificó la tarjeta, `missing_card: true` y se elige con el mismo `confirm` (`card_id`).
`POST /assistant/drafts/{id}/confirm` (M) guarda el estado de cuenta: si no hay movimientos dudosos agrega los nuevos y
actualiza saldo/fechas del corte; si hay dudosos lo deja para revisar en la web. La confirmación puede traer
`review_path` (string, p. ej. `"/documentos/12"`, relativo al servidor) para abrir la revisión en Safari.

## Cargos que ya están en Gastos (evitar duplicados)

- `payments[]` con `method: "tarjeta"` acepta `movement_id` (un gasto que ya existe en Gastos, p. ej. del Atajo). El proyecto
  usa ese cargo en vez de crear otro (`card_id` se toma del cargo; puede omitirse). Si `amount_c` difiere, el cargo se ajusta.
  Un cargo sólo puede estar en un proyecto (409 si ya está en otro).
- Crear/editar gasto acepta `on_duplicate`: `"create"` (predeterminado, compatible) o `"ask"`. Con `"ask"`, si un pago nuevo
  con tarjeta coincide (misma tarjeta, mismo importe, fecha a ±3 días) con un gasto sin proyecto, responde
  `409 {"error": {"code": "possible_duplicate", "message": "...", "candidates": [{"id", "card_id", "card_alias",
  "description", "amount_c", "date"}]}}` y no guarda nada. El cliente reenvía con `movement_id` (usar ese cargo) o con
  `on_duplicate: "create"` (es otra compra).
- `GET /movements` y `GET /movements/{id}`: cada gasto trae `project_id` y `project_name` (null si no está en un proyecto).
- Al quitar un pago o borrar un gasto del proyecto, los cargos creados por el proyecto se borran; los vinculados con
  `movement_id` (ya existían en Gastos) se conservan.
