# ADR 0009 — Límites de entrada y control de admisión

- **Estado:** Aceptado
- **Fecha:** 2026-12-09
- **Decisores:** propietario del proyecto
- **Relacionado:** ADR 0002, `docs/requirements.md` (Q-10), `docs/architecture.md`

## Contexto

Un servicio de transcripción acepta ficheros grandes y trabajos costosos. Sin límites,
una subida puede agotar disco, RAM o la cola, y un cliente puede bloquear el servicio.
Los límites deben ser configurables y validarse antes de gastar recursos.

## Decisión

| Límite | Valor por defecto | Configurable |
|---|---:|---|
| Tamaño por fichero | 1 GB | Sí |
| Duración | 4 horas | Sí |
| Trabajos concurrentes | 1 (CPU) / N por motor | Sí |
| Trabajos pendientes | 32 | Sí |
| Subida en memoria | Nunca el fichero completo | — |

Procedimiento:

1. **Validación temprana** con `Content-Length` si está presente: un middleware ASGI
   rechaza con 413 antes de que el parser multipart lea el cuerpo.
2. **Conteo real durante la recepción**: se escribe a un fichero temporal en streaming y
   se aborta al superar el límite, aunque no haya `Content-Length` o mienta. El
   middleware cubre la cabecera; el conteo cubre el cuerpo real.
3. **Validación de contenido** con `ffprobe`: pista de audio, códec, duración y
   canales. Un fichero sin audio o ilegible devuelve 422 `invalid_audio`.
4. **Procesamiento sin cargar el fichero en RAM**: `ffmpeg` lee del disco y escribe PCM
   en streaming a un fichero temporal.
5. **Limpieza garantizada** de parciales ante error, desconexión, timeout o
   cancelación (`finally` + barrido de huérfanos al arrancar).
6. **Admisión**: si la cola supera el máximo, 429 con `Retry-After`; no se aceptan
   trabajos que no se puedan atender.
7. Los límites se validan al arrancar; valores inválidos impiden el arranque.

## Consecuencias

### Positivas

- Un cliente no puede agotar el disco ni la cola con una sola petición.
- El rechazo temprano ahorra ancho de banda y CPU.
- El streaming mantiene el RSS acotado.

### Negativas

- Un fichero de 4 h puede tardar mucho en preprocesar; el timeout debe cubrirlo.
- Los límites por defecto pueden quedarse cortos para algunos usuarios; son
  configurables.
- La validación con `ffprobe` añade una lectura adicional del fichero.

## Verificación

- Tests: `Content-Length` excedido → 413 sin escribir; cuerpo mayor que el límite sin
  cabecera → 413 y temporal borrado; duración excedida → 422; sin audio → 422.
- Test de RSS: subir un fichero de 100 MB no eleva el RSS del proceso por encima del
  umbral configurado.
- Test de desconexión: el parcial se borra y el trabajador queda libre.
- Test de cola llena → 429 con `Retry-After`.
