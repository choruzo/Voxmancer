# M7.5 — Backup, restauración, actualización y recuperación

**Estado:** implementado y validado el 2026-12-12 sobre instalaciones y bases
**temporales**. No se restauró sobre ninguna instalación real ni se sobrescribió
una base de producción.

## 1. Copia consistente (servicio detenido)

La modalidad por defecto de la alpha es **servicio detenido**. `voxmancer
backup create` adquiere el `InstanceLock` del directorio de datos; si el
planificador está en marcha, **rechaza** la operación en lugar de copiar una
base en caliente.

```bash
systemctl --user stop voxmancer            # o el servicio de sistema
voxmancer backup create \
  --data-dir ~/.local/share/voxmancer/data \
  --output /backups/voxmancer-$(date +%Y%m%dT%H%M%S).tar.gz \
  --config ~/.config/voxmancer/env
voxmancer backup verify /backups/voxmancer-....tar.gz
```

El archivo contiene:

- `voxmancer.db` copiada con la **API de backup de SQLite** (incluye WAL; no se
  copia el `.db` a mano).
- `audio/`, `artifacts/` y `work/` (audio, transcripciones derivadas y WAV
  normalizados). `tmp/` y `.scheduler.lock` se excluyen.
- `preferences/` cuando existe. Incluye el plazo de inactividad guardado
  desde Ajustes, que al restaurar vuelve a tener prioridad sobre el entorno.
- `config/` solo si se pasa `--config`; ese fichero puede contener secretos.
- `manifest.json` con versión del paquete, revisión de esquema, fecha, ruta de
  origen, lista de ficheros, tamaño y SHA-256 de cada uno.
- Los modelos **no** se incluyen: se recuperan desde los manifiestos de
  `deploy/models/manifests`.
- Los sidecars `voxmancer.db-wal`/`-shm` que SQLite crea al leer la revisión de
  esquema se eliminan tras el checkpoint: un backup válido no los contiene.
- Cancelar o fallar un trabajo borra primero la fila `normalized_wav` y después
  el fichero; un backup no debe contener referencias a ficheros ya eliminados.

El archivo se crea con modo `0600` y sin seguir symlinks. Los **metadatos
del TAR están normalizados** (uid/gid 0, mtime 0, orden estable), pero el
archivo **no es reproducible byte a byte entre ejecuciones independientes**:
`manifest.json` incluye `created_at`, `source_data_dir` y la versión del
paquete, y esos valores cambian. Lo que sí es verificable es la **integridad**
del contenido: `verify` comprueba el manifiesto, el tamaño y el SHA-256 de cada
miembro, rechaza duplicados (de miembro o de entrada del manifiesto), rutas no
canónicas o equivalentes tras normalización, tipos de miembro distintos de
fichero regular y directorio, ficheros no listados y rutas con `..` o
absolutas. No se elimina `created_at` para forzar hashes idénticos: la fecha es
parte del registro de la copia.

> Un backup es información sensible: contiene transcripciones, audio y hashes de
> claves de API. No se publica ni se sube a un servicio externo. Un montaje de
> solo lectura no lo cifra.

### Copia en caliente

No se ofrece como procedimiento de la alpha. La API de backup de SQLite
garantiza coherencia de la base, **no** de los ficheros de audio/artefactos que
se escriben en paralelo. Cualquier modalidad en caliente futura deberá demostrar
la coherencia entre SQLite y esos ficheros; no se asume.

## 2. Restauración

```bash
voxmancer backup restore /backups/voxmancer-....tar.gz \
  --target /tmp/restore-voxmancer
voxmancer backup verify /backups/voxmancer-....tar.gz
```

`restore`:

1. Exige un directorio destino inexistente o vacío; nunca sobrescribe.
2. Abre el archivo **una sola vez**, valida la estructura y extrae a un
   directorio temporal calculando el SHA-256 de los bytes que escribe. Así una
   sustitución del archivo entre una verificación separada y la extracción no
   puede restaurar contenido distinto del verificado.
3. Comprueba `PRAGMA integrity_check`, `PRAGMA foreign_key_check`, la revisión
   de esquema y, si existe, la integridad del índice FTS5.
4. Reescribe las rutas almacenadas al nuevo directorio con comparación **por
   componentes**, no por prefijo de cadena: una ruta absoluta debe estar bajo el
   origen registrado o bajo el destino, y una ruta relativa no puede contener
   `..`. Una ruta externa aborta la restauración antes de modificar la base.
5. Rebase las rutas relativas al directorio de trabajo (por ejemplo
   `data/audio/x.wav` con el `data_dir` por defecto) al nuevo directorio de
   datos, comparando por componentes.
6. Comprueba que **todos** los ficheros referenciados existen.
7. Publica el resultado con `rename(2)` atómico, también cuando el destino era
   un directorio vacío preexistente. Un fallo antes del renombrado deja el
   destino como estaba y elimina el temporal; nunca queda una restauración
   parcial.

Después:

```bash
voxmancer db current          # debe coincidir con la revisión del manifiesto
voxmancer serve               # /health, /ready
voxmancer transcribe --audio prueba.wav --language es --format json
```

## 3. Actualización y rollback probados

Secuencia ejecutada en `/tmp/opencode/m75` (fuera del repositorio):

1. **Instalación M6:** wheel construido desde `main` (`a4f2b27`, versión
   `0.0.0`), instalado en un venv con el lock actual; esquema migrado a
   `c4d8f1a2b3e5`.
2. **Datos M6:** audio, transcripción, evento, artefacto de diarización y clave
   de API insertados con el esquema de M6; FTS5 con 1 documento.
3. **Backup pre-upgrade:** 6 ficheros, 339 599 B, revisión `c4d8f1a2b3e5`,
   SHA-256 `23a27bc0…87e65`.
4. **Actualización a la alpha:** wheel `0.1.0a0` en un venv nuevo;
   `voxmancer db upgrade` no aplica migraciones nuevas (la alpha mantiene
   `c4d8f1a2b3e5`) y `db current` confirma el head.
5. **Arranque alpha:** `/health` 200; la clave de M6 sigue siendo válida; el
   historial y la transcripción antigua se sirven; se sube y completa un trabajo
   nuevo con CrispASR real.
6. **Rollback de versión:** se restaura el backup pre-upgrade en
   `restored-m6`; `rewritten_paths=2`; el servidor M6 (`0.0.0`) arranca contra
   esa base, sirve el historial (1 trabajo, sin el trabajo creado por la alpha)
   y devuelve la transcripción original.
7. **Transcripción posterior:** sobre el directorio restaurado, la alpha arranca,
   autentica con la clave restaurada (401 sin clave), sube otro audio, lo
   completa y la búsqueda FTS5 devuelve 2 coincidencias.

No se modificó `main`, no se migró una base de producción y no se ejecutó
`sudo`.

## 4. Procesos, cancelación y recuperación

### Capacidad de ejecución tras el periodo de gracia

`AnalysisManager` ya no libera el slot cuando expira `_WORKER_EXIT_GRACE_S` si el
worker bloqueante sigue vivo:

- `_await_worker_exit` pide la terminación y espera la gracia.
- Si el worker no termina, la tarea queda registrada como *lingering* y el
  semáforo **no** se libera.
- La liberación ocurre en un `done callback` cuando la tarea termina de verdad.
- Cancelar la corrutina, terminar el proceso hijo y liberar el recurso son
  eventos distintos; el código no los confunde.

Pruebas:

| Caso | Resultado |
|---|---|
| Worker que ignora el evento de cancelación | el slot sigue ocupado tras la gracia; se libera solo al terminar la tarea |
| Worker que termina dentro de la gracia | se libera al terminar, sin lingering |
| Hijo que ignora `SIGTERM` | `run_controlled` escala a `SIGKILL`, espera y lo recolecta (`ProcessCancelled`) |
| Análisis `running` al arrancar | pasa a `failed` con `worker_restart` |

### Temporales y artefactos abandonados

- `SubprocessDiarizer` usa un `TemporaryDirectory` por ejecución; si el proceso
  principal muere, el arranque elimina `work/voxmancer-diar-*`.
- Los WAV de análisis (`work/analysis-*.wav`) y los temporales de escritura
  atómica de artefactos (`artifacts/.<32hex>.<32hex>.tmp`) se eliminan en el
  arranque.
- Los artefactos sin fila en la base se eliminan; los que tienen fila pero cuyo
  fichero falta se detectan en la restauración (falla en lugar de fingir éxito).
- Los trabajos interrumpidos se reconcilian con el estado persistido
  (`worker_restart`), no con un scheduler nuevo.

### Caída abrupta del proceso principal

Las pruebas de ciclo de vida existentes (`tests/api/test_lifecycle.py`) cubren
un trabajo `running` que pasa a `failed/worker_restart` al reiniciar. En M7.5 se
añaden la recuperación de análisis y los directorios de diarización. No se
introduce un scheduler adicional.

## 5. systemd en ejecución

Se ejecutó una unidad **transitoria** de usuario con `systemd-run --user`
(mismas propiedades que la plantilla, sin instalar nada):

- Inicio correcto, `/health` 200, auth 401 sin clave y 200 con clave.
- `SIGKILL` al proceso principal: systemd lo reinicia (`NRestarts=1`) y el
  servicio vuelve a estar sano.
- `SIGTERM`: estado `inactive`, `Result=success`, sin procesos residuales.
- `systemd-analyze verify`: RC 0 para las unidades de usuario y de sistema
  (copias con rutas existentes).

Limitación explícita: como usuario sin privilegios no se pudieron materializar
`ReadOnlyPaths`/`ProtectHome` en esta sesión `systemd --user`; los permisos de
fichero siguen siendo el control efectivo. La unidad de sistema (PID 1) no se
ejecutó por la prohibición de `sudo`; solo se verificó su sintaxis.

## 6. Comandos corregidos

`docs/m7_install.md` ya no usa `uv pip install <python> "paquete[extra]"`. Los
extras se instalan con su lock con hashes:

```bash
uv pip install --python "$VOXMANCER_HOME/venv/bin/python" \
  --require-hashes -r deploy/requirements/release-silero.lock
```

Las unidades ya no declaran un `Documentation=file://...` inexistente. La
unidad de usuario y la de sistema comparten `Type=exec`, `Restart=on-failure`,
`KillMode=mixed`, `TimeoutStopSec=45s` y `SuccessExitStatus=SIGTERM`.

## 7. Limitaciones

- El backup es de servicio detenido; no hay backup en caliente.
- El archivo no está cifrado por la herramienta: el operador debe protegerlo
  (permisos, disco cifrado, política de retención).
- La restauración reescribe rutas absolutas; si una fila contiene una ruta
  relativa, se resuelve contra el destino.
- Los modelos no se copian; sin los ficheros y sus hashes, una restauración no
  puede transcribir.
- La unidad de sistema no se ejecutó; su sandbox completo queda pendiente de una
  prueba con privilegios.
- D-09, D-10, D-13, diarización de una hora, Q-14/Q-15, M5-AC11 y M4-B siguen
  abiertos.
