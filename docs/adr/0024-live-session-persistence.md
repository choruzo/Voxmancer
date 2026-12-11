# ADR 0024 — Persistencia explícita de sesiones Live

- **Estado:** Propuesto (pendiente de aprobación del propietario)
- **Fecha:** 2026-12-11
- **Decisores:** propietario del proyecto
- **Relacionado:** `docs/m6_plan.md` §6, ADR 0016 (protocolo), ADR 0019
  (integridad), Q-28, M5-R02

## Contexto

M5 no persiste sesiones live: el resultado vive en el cliente y se exporta desde el
navegador. Eso es coherente con la privacidad, pero impide buscar, resumir,
diarizar o conservar una reunión transcrita en directo. La pregunta Q-28 dejó la
decisión abierta.

Opciones:

1. **Persistir siempre**: pierde la garantía de «nada se guarda» y convierte una
   conversación privada en un dato retenido sin que el usuario lo pida.
2. **No persistir nunca**: mantiene M5, pero bloquea los casos de uso de M6.
3. **Persistencia explícita opt-in** al iniciar la sesión: conserva la privacidad por
   defecto y habilita el flujo completo cuando el usuario lo decide.

## Decisión

1. La persistencia es una **decisión explícita del cliente** en el `hello`:
   `config.persist=false` por defecto. La UI `/live` muestra una casilla
   desactivada y explica qué se guarda y por cuánto tiempo.
2. Al recibir `stop` (o al finalizar por timeout con integridad registrada), si
   `persist=true`, el servidor **materializa un job** en la tabla `jobs` con:
   - `source="live"`, `status` terminal (`completed` o `failed`),
   - `audio_id=NULL` (el audio nunca se sube; la grabación es local si el usuario la
     activó),
   - motor/modelo/idioma y configuración efectiva,
   - duración y texto completo,
   - segmentos finales y palabras con timestamps globales,
   - `integrity_json` con intervalos `sequence_gap`, `paused` y `lost`, y el estado
     `complete`/`completed_incomplete`.
3. El resultado materializado conserva el **texto original del ASR**, sus timestamps
   y la revisión de la sesión. La edición posterior usa el mismo mecanismo de M3
   (`text_edited` separado de `text_raw`).
4. **Una sesión incompleta se marca como tal** en `integrity_json`, en el resultado y
   en cualquier artefacto derivado: los resúmenes y actas incluyen la advertencia y
   no pueden presentarse como acta completa de una reunión.
5. La retención es la de transcripciones para el texto y la de artefactos para los
   derivados. El borrado del job materializado elimina segmentos, palabras,
   derivados y artefactos; no hay audio que borrar.
6. Si la materialización falla, el cliente recibe un error no fatal y el resultado
   sigue disponible en su memoria; no se pierde el texto por un fallo de disco.
7. No se persisten sesiones sin `persist=true`, ni siquiera parcialmente. No existe
   un endpoint para «recuperar» una sesión no persistida.

## Consecuencias

### Positivas

- Privacidad por defecto intacta: sin marcar la casilla no queda nada.
- Reutiliza todo el pipeline de M2–M5 (búsqueda, exportación, diarización, LLM).
- La integridad de M5 se conserva y se expone sin ambigüedad.
- No se duplica el modelo de datos ni se añade una tabla específica de sesiones.

### Negativas

- `jobs.audio_id` pasa a ser nullable; hay que revisar todos los consumidores.
- Un job sin audio no puede reproducirse; la UI debe decirlo y ocultar el player.
- El texto de una sesión larga puede ser grande; se aplican los mismos límites que
  a una transcripción de archivo.

### Neutras

- La grabación local del navegador sigue siendo independiente y opt-in.
- El job materializado se comporta como cualquier otro job para derivados y
  retención.

## Verificación

- Test de que `persist=false` no crea filas.
- Test de que `persist=true` conserva texto, timestamps, configuración, modelo,
  integridad y segmentos perdidos.
- Test de sesión incompleta → `integrity_json` y advertencia en el derivado.
- Test de borrado en cascada y de que no queda audio.
- Test de fallo de materialización sin perder la respuesta al cliente.
