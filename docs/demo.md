# Demo pública en Render

La demo de Organizador usa datos ficticios compartidos y un asistente simulado. Entra con el usuario `demo` y la contraseña `demo1234`. Los datos se restauran al arrancar y cada seis horas.

Render duerme el servicio gratuito después de 15 minutos sin uso. Si estaba dormido, la primera visita puede tardar ~1 min.

## Probar en local

Ejecuta estos comandos desde la raíz del repo.

```sh
docker build -f deploy/demo/Dockerfile -t organizador:demo backend
docker run --rm -p 127.0.0.1:7860:7860 organizador:demo
```

Abre http://127.0.0.1:7860 e inicia sesión.

## Desplegar en Render

En el panel de Render, selecciona **New > Blueprint** y elige el repo. Confirma el Blueprint de `render.yaml` para crear el servicio gratuito. Cuando esté listo, abre https://organizador-demo-b937.onrender.com.
