# Grafana (opcional)

`voxmancer.json` es un dashboard **importable** para Grafana 10+ (schemaVersion 39)
que consulta Prometheus. Ni Grafana ni Prometheus son dependencias de despliegue de
Voxmancer: la API funciona sin ellos y expone las métricas en `GET /metrics` para
quien quiera recolectarlas.

## Arranque

El perfil `observability` **no arranca sin una contraseña explícita**:

```bash
export VOXMANCER_GRAFANA_PASSWORD='<contraseña larga y única>'
docker compose --profile observability up -d prometheus grafana
```

El entrypoint de Grafana rechaza `change-me` y cualquier valor vacío. La
contraseña se pasa por entorno porque Grafana la consume así; en Docker Compose
los secretos montados como fichero son bind mounts, no un almacén cifrado. No se
commitea ni se deja en `compose.yaml`.

## Token de Prometheus

- Crea una clave con **solo** el scope `metrics`:

  ```bash
  docker compose run --rm voxmancer keys create --name prometheus --scopes metrics
  printf '%s' '<clave>' > deploy/prometheus/token
  chmod 644 deploy/prometheus/token   # el contenedor corre como nobody (65534)
  ```

- Con Compose el fichero se monta en `/run/secrets/metrics_token`. Un montaje de
  solo lectura **no** está cifrado: protege el fichero del contenedor, no del
  anfitrión ni de root. `deploy/prometheus/token` está en `.gitignore` y en
  `.dockerignore`.
- Si prefieres permisos más estrictos, ejecuta Prometheus con un UID/GID propio
  y usa `chown <uid>:<gid>` + `chmod 0440` sobre el fichero. El usuario por
  defecto de la imagen es `nobody` (65534).

## Importar el dashboard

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
