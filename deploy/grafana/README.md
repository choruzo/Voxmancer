# Grafana (opcional)

`voxmancer.json` es un dashboard **importable** para Grafana 10+ (schemaVersion 39)
que consulta Prometheus. Ni Grafana ni Prometheus son dependencias de despliegue de
Voxmancer: la API funciona sin ellos y expone las métricas en `GET /metrics` para
quien quiera recolectarlas.

## Importar

1. Arranca Voxmancer y un Prometheus que haga scrape de `GET /metrics`
   (requiere una clave con scope `read` si la autenticación está activa).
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
