# AGENTS.md — Reglas de trabajo

Este fichero define cómo deben trabajar los agentes de desarrollo (humanos o IA) en
Voxmancer. Si una instrucción de este documento entra en conflicto con una petición
puntual del propietario del proyecto, gana la petición puntual, pero debe quedar
registrada y este documento debe actualizarse.

## 1. Principios no negociables

1. **Privacidad primero.** Ningún flujo de transcripción puede enviar audio,
   transcripciones ni metadatos a servicios externos por defecto. Cualquier llamada
   saliente debe ser explícita, configurable y documentada.
2. **Evidencia antes que afirmaciones.** No se marca nada como completado sin una
   prueba reproducible: test, medición o documento fuente.
3. **No inventar resultados.** Nunca inventar benchmarks, WER, RTF, latencias ni
   cifras de memoria. Las cifras de terceros se citan como tales, con hardware y
   versión; las nuestras solo existen si están en `docs/` o en el histórico del
   benchmark.
4. **Alcance cerrado.** No se implementan funcionalidades fuera del hito actual
   (ver `docs/roadmap.md`). M0 debe aprobarse antes de empezar M1.
   El 2026-12-14 el propietario autorizó la ampliación de distribución tras M7
   para los instaladores Docker de Linux y Windows, el asistente web temporal
   y las pruebas correspondientes. También autorizó los commits, el PR y su
   integración en `main`. La publicación de una nueva versión queda pendiente.
5. **Sin cambios destructivos silenciosos.** No se borran ficheros, ramas ni datos
   que no hayan sido creados por el propio agente sin investigarlos antes.

## 2. Permisos y operaciones prohibidas

Sin autorización explícita del propietario **no** se debe:

- Hacer `git commit`, `git push`, abrir PRs ni reescribir historia.
- Instalar dependencias globales (`apt install`, `pip install` fuera de un venv,
  `npm -g`, `cargo install`), ni modificar el sistema anfitrión (drivers, kernel,
  gobernadores de CPU/GPU, configuración de ROCm/oneAPI, servicios systemd).
- Descargar modelos de decenas de GB o datasets completos.
- Ejecutar comandos con `sudo`.
- Cambiar la configuración de las GPUs, reservar VRAM de forma persistente o
  modificar servicios de inferencia ajenos a Voxmancer.
- Publicar audio, transcripciones o datos personales, aunque sean de prueba.

Sí está permitido, dentro del repo y sin tocar el sistema: crear un entorno virtual
con `uv`, instalar dependencias del proyecto, ejecutar tests y benchmarks locales,
crear ficheros de prueba sintéticos y levantar procesos en primer plano.

Los subagentes trabajan sin prompts de permiso gracias a
`.opencode/opencode.jsonc`, que permite lectura/edición/ejecución pero **deniega**
`sudo`, instalaciones globales y `git push`. Ese fichero no sustituye a estas reglas:
si una operación está prohibida aquí, sigue prohibida aunque el permiso técnico exista.

## 3. Entorno de desarrollo

- Python **3.12**. `uv` como gestor de entorno y dependencias. No usar `pip` global.
  Los motores de inferencia son procesos separados y pueden usar otra versión de
  Python o un contenedor; la aplicación no los importa.
- Formato y lint: `ruff format` + `ruff check`. Tipado: `mypy` en modo estricto sobre
  `src/voxmancer/core` y `src/voxmancer/api`; el resto, tipado gradual.
- Tests: `pytest`. Los tests que descargan modelos o necesitan GPU se marcan
  `@pytest.mark.integration` / `@pytest.mark.gpu` y no se ejecutan en CI por defecto.
- Frontend (cuando exista): Node LTS fijado en `.nvmrc`, TypeScript estricto.
- `ffmpeg`/`ffprobe` del sistema, con versión mínima documentada en
  `docs/architecture.md`. No redistribuir binarios de ffmpeg sin revisar su licencia.

## 4. Reglas de código

- Monolito modular: los límites entre módulos se respetan mediante interfaces, no
  mediante imports cruzados arbitrarios. Ver `docs/architecture.md`.
- Toda integración con un motor de inferencia implementa el protocolo `Transcriber`
  y declara sus capacidades. No se añaden `if engine == ...` fuera de la capa de
  adaptadores.
- Nada de abstracciones "por si acaso". Una abstracción se introduce cuando hay al
  menos dos implementaciones reales o un requisito explícito.
- Errores: códigos estables y documentados; nunca se propaga un stack trace al
  cliente. No se registran rutas de audio ni textos transcritos en logs.
- Configuración por variables de entorno con prefijo `VOXMANCER_`, validada con
  Pydantic Settings al arrancar. Secretos solo por entorno o fichero de secretos;
  nunca en el repo ni en `docker-compose.yml`.
- Dependencias nuevas: justificar en el PR/nota (qué problema resuelve, licencia,
  tamaño, mantenimiento). Preferir la biblioteca estándar y dependencias ya
  presentes.
- Formatos de exportación (TXT, JSON, SRT, VTT, Markdown) se generan desde el modelo
  interno de segmentos/palabras, no desde texto plano.

## 5. Documentación

- Cada cambio de comportamiento actualiza el documento correspondiente en `docs/`.
- Toda decisión arquitectónica relevante se registra como ADR en `docs/adr/`, con
  estado `Proposed` / `Accepted` / `Superseded` y fecha. Plantilla al final de
  `docs/adr/0001-project-scope.md`.
- `docs/project_status.md` es la fuente de verdad del estado: hitos, evidencias,
  bloqueos y siguiente puerta de aprobación. Se actualiza al cerrar cada tarea.
- Los requisitos usan IDs (`FR-xx`, `NFR-xx`) y los riesgos `R-xx`; los tests y los
  commits deben referenciarlos cuando aplique.
- Los documentos de producto están en español; el código, nombres de ficheros,
  identificadores y mensajes de API en inglés. Ver [Q-01](docs/open_questions.md).

## 6. Pruebas y verificación

- Todo bug corregido lleva un test que falla antes del arreglo.
- Los adaptadores de motor se prueban contra un servidor falso (fixtures HTTP), sin
  necesitar GPU ni modelos.
- Los tests de contrato de la API OpenAI-compatible comparan campos y códigos de
  error contra el subconjunto documentado en `docs/architecture.md`.
- Los benchmarks se ejecutan con el protocolo de `docs/benchmark_protocol.md`; no se
  aceptan mediciones ad hoc presentadas como resultados oficiales.
- Antes de declarar un hito cerrado: `ruff check`, `ruff format --check`, `mypy`,
  `pytest` en verde, y evidencia adjunta en `docs/project_status.md`.

## 7. Seguridad

- Validar siempre: tipo MIME real (no solo extensión), tamaño máximo, duración
  máxima, y que el fichero decodifica con `ffprobe` antes de procesarlo.
- Los ficheros subidos se guardan con nombres generados, nunca con el nombre
  original, y en un directorio fuera del árbol servido estáticamente.
- Limpieza de temporales por TTL y al cancelar/fallar un job.
- La API escucha en `127.0.0.1` por defecto. Si se expone en red, exigir API key.
- Comparaciones de credenciales en tiempo constante; claves hasheadas en reposo.
- No habilitar CORS abierto en producción; lista explícita de orígenes.
- Revisar licencias de modelos, motores, datasets y códecs antes de distribuirlos.

## 8. Git y revisión

- Ramas: `feat/…`, `fix/…`, `docs/…`, `chore/…`.
- Commits pequeños y con intención; mensaje en inglés, imperativo
  (`add job cancellation endpoint`). No se commitea sin autorización.
- No se hace `force-push` a `main` ni se reescriben commits ajenos.
- Un cambio no se considera terminado si deja el repo sin poder ejecutar los tests
  o si rompe el contrato de API documentado.

## 9. Checklist de entrega

Antes de entregar trabajo a revisión:

- [ ] El cambio está dentro del hito actual y referenciado a un requisito.
- [ ] Tests añadidos/actualizados; suite relevante en verde.
- [ ] `ruff` y `mypy` limpios en lo tocado.
- [ ] Documentación y ADR actualizados si cambia una decisión.
- [ ] Sin secretos, audio, transcripciones ni rutas personales en el diff.
- [ ] Sin dependencias nuevas sin justificar.
- [ ] Evidencia de rendimiento (si aplica) generada con el protocolo oficial.
- [ ] `docs/project_status.md` actualizado.
