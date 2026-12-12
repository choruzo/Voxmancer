# Docker

La imagen CPU-first y `compose.yaml` se documentan en
[docs/m7_docker.md](../../docs/m7_docker.md).

Resumen:

```bash
cp deploy/docker/voxmancer.env.example .env
docker compose build voxmancer
docker compose run --rm voxmancer db upgrade
docker compose run --rm voxmancer keys create --name admin --scopes read,write,admin
docker compose up -d voxmancer
```

Los modelos y el binario CrispASR se montan en solo lectura en `/models` y
`/opt/crispasr`; nunca se copian a la imagen. La migración y la creación de
claves son pasos explícitos.
