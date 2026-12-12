# Grafana (opcional)

`voxmancer.json` es un dashboard **importable** para Grafana 10+ (schemaVersion 39)
que consulta Prometheus. Ni Grafana ni Prometheus son dependencias de despliegue de
Voxmancer: la API funciona sin ellos y expone las métricas en `GET /metrics` para
quien quiera recolectarlas.

## Importar

- Una clave con scope `read` en `deploy/prometheus/token`, legible por el
  usuario del contenedor de Prometheus (`nobody`), por lo que el fichero debe
  tener modo `0644`; no se versiona. Con Compose se monta como secreto en
  `/run/secrets/metrics_token` y el puerto queda en loopback.
- Perfil opcional listo para `docker compose --profile observability up`
  (Prometheus hace scrape de `voxmancer:8080/metrics` y Grafana provisiona la
  fuente y este dashboard).
2. En Grafana: **Dashboards → Import → Upload JSON**.
3. Selecciona la fuente de datos Prometheus en la variable `DS_PROMETHEUS` que pide
   el importador.

## Notas

- Los paneles usan solo etiquetas acotadas (`status`, `phase`, `engine`, `model`,
  `kind`, `vendor`, `device`); no hay IDs de trabajo, rutas ni nombres de fichero.
- `voxmancer_jobs_total` es un counter acumulado por proceso: si la API se reinicia,
  los `rate()` muestran un salto, no una pérdida de datos.
- La GPU solo emite series numéricas cuando hay un snapshot real. Sin colector
  validado el panel muestra «No disponible», nunca un cero inventado.
- Fuente de verdad de las métricas y sus límites: `docs/observability.md`.
