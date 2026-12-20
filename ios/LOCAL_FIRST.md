# Guardado local y sincronización

Cada escritura se confirma primero en `Application Support/outbox.json`. El mismo archivo conserva el snapshot del servidor, los UUID de entrega, los ids locales negativos y sus equivalencias, los rechazos y las respuestas/borradores del asistente. Una respuesta exitosa actualiza el snapshot, remapea las referencias posteriores y retira el pendiente en una sola escritura atómica. Un fallo de disco se informa antes de confirmar el guardado.

Las lecturas proyectan la cola sobre el snapshot, sin guardar esa proyección como si fuera información descargada. Los resúmenes y repartos de proyectos siguen siendo del servidor; el importe adicional cuenta sólo gastos nuevos aún no enviados, con sus ediciones locales y sin los eliminados. Las ediciones de gastos ya sincronizados llevan la marca de pendiente sin sumarse otra vez al resumen.

Se migran `offline-cache.json` y los textos del formato anterior de la cola. Los UUID de esos textos se asignan una sola vez. Cerrar sesión o recibir 401 conserva la información local. La cola queda vinculada al servidor para evitar enviarla accidentalmente a otra dirección.

Tickets y estados de cuenta se copian a `Application Support/outbox-files` antes de encolarse. Se borran después de confirmar la entrega o al descartar el cambio correspondiente. Gasto y ticket se encolan juntos. Crear un gasto usa `saved_item_id` para remapear su ticket y sus ediciones posteriores. Las confirmaciones y descartes del asistente también se encolan; interpretar un texto/archivo no confirma automáticamente su borrador.

No hay filtro por tipo de red: un GET corto a `/login` determina la alcanzabilidad; cualquier respuesta HTTP cuenta. NWPathMonitor dispara un intento, pero no decide si puede sincronizar. Se intenta al abrir/volver a primer plano, al cambiar de red, al guardar, cada 60 segundos en primer plano mientras haya pendientes o no responda el servidor, y mediante BGAppRefreshTask. Los Atajos guardan antes de intentar la entrega y cancelan su intento después de unos cuatro segundos.

La entrega es serial. Errores de red, 5xx, 408 y 429 conservan la cola para reintentar. Los 4xx de validación/conflicto se marcan para revisión y no bloquean operaciones independientes. Las dependencias locales sin su registro creador quedan marcadas para revisión. Reintentar conserva la clave de idempotencia. Un 401 solicita iniciar sesión y conserva la cola.

Los gastos muestran su proyecto. «Agregar a proyecto» reutiliza el cargo con `movement_id`, incluso si todavía tiene un id local: el proyecto espera al cargo y usa su id remapeado. Al guardar un gasto de proyecto, se buscan coincidencias en el snapshot y los pendientes por tarjeta, centavos y fecha a ±3 días. Se puede vincular una coincidencia o confirmar que es otra compra; sin coincidencias se envía `on_duplicate: "ask"`. Un 409 `possible_duplicate` conserva sus candidatos en la cola y se revisa desde Proyectos o Ajustes. Resolverlo modifica el mismo pendiente y mantiene su clave de idempotencia, su ticket y sus dependencias.

La proyección conserva los cargos vinculados al quitar el pago o borrar el gasto, y elimina los creados ahí. La procedencia conocida en este iPhone se guarda con el pago y se conserva al descargarlo otra vez. El contrato actual no publica esa procedencia en `Project.payments[]`: para pagos capturados en otro dispositivo o asociaciones ambiguas se conserva el cargo localmente hasta actualizar desde el servidor. Los cargos nuevos de proyectos aún sin id real se editan desde el proyecto y no se ofrecen como candidatos vinculables.

## Verificación

El scratch debe estar fuera de Documents. En este entorno fue necesario redirigir las cachés del compilador y usar `--disable-sandbox` en SwiftPM y `-disable-sandbox` en el compilador Swift de Xcode, porque el sandbox del entorno bloqueó las cachés predeterminadas y el proceso de macros. Son opciones de la ejecución de pruebas, no cambios de configuración del proyecto.

```sh
ORG_SCRATCH=/tmp/organizador-scratch
CLANG_MODULE_CACHE_PATH="$ORG_SCRATCH/clang-org" SWIFTPM_MODULECACHE_OVERRIDE="$ORG_SCRATCH/modules-org" swift test --disable-sandbox --package-path OrganizadorCore --scratch-path "$ORG_SCRATCH/swiftpm-org"
xcodebuild -project Organizador.xcodeproj -scheme Organizador -destination 'generic/platform=iOS Simulator' -derivedDataPath "$ORG_SCRATCH/dd-org" build CODE_SIGNING_ALLOWED=NO 'OTHER_SWIFT_FLAGS=$(inherited) -disable-sandbox'
```

La suite cubre persistencia, migración, proyecciones y totales locales, mapeo de referencias, archivos, entrega ordenada, captura concurrente, reintentos con la misma clave, rechazos, 401, 5xx y borradores persistentes. Se verificó que la prueba de 401 falla al introducir deliberadamente un manejo incorrecto y se restauró el código.

También cubre el 409 con candidatos, la búsqueda local con límites inclusivos de tres días, la resolución con el mismo UUID, la entrega de un cargo local antes de vincularlo y el borrado de pagos nuevos frente a vinculados. La prueba de fechas falla al cambiar deliberadamente el límite de tres días a exclusivo; después se restaura el código original.

La compilación no sustituye pruebas en hardware: falta ejecutar Atajos con el teléfono bloqueado, alternar datos/WiFi y disponibilidad del servidor, relanzar con pendientes y observar una tarea real de segundo plano. iOS decide cuándo permite ejecutar BGAppRefreshTask; el intervalo de 60 segundos sólo aplica mientras la app está en primer plano. No se modificó ni se expuso el servidor.

Referencias de plataforma: [registro de BGTaskScheduler antes de terminar el arranque](https://developer.apple.com/documentation/backgroundtasks/bgtaskscheduler/register(fortaskwithidentifier:using:launchhandler:)) y [earliestBeginDate](https://developer.apple.com/documentation/backgroundtasks/bgtaskrequest/earliestbegindate).
