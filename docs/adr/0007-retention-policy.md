# ADR 0007 — Política de retención de datos

- **Estado:** Aceptado
- **Fecha:** 2026-12-09
- **Decisores:** propietario del proyecto
- **Relacionado:** ADR 0002, ADR 0010, `docs/requirements.md` (Q-08)

## Contexto

Voxmancer procesa audio potencialmente sensible. El MVP necesita conservar lo
suficiente para mostrar el historial y los exports, pero no debe acumular audio
indefinidamente. La política debe sobrevivir a reinicios y no borrar ficheros de
trabajos activos.

## Decisión

| Tipo de dato | Retención por defecto | Configurable |
|---|---:|---|
| Audio original | 24 horas | Sí |
| Transcripción (texto y segmentos) | 30 días | Sí |
| Artefactos derivados (normalizado, exports cacheados) | 7 días | Sí |
| Ficheros temporales | Se eliminan al terminar el trabajo, incluso si falla | No (política fija) |

Reglas:

1. Todos los periodos se configuran por entorno (`VOXMANCER_RETENTION_*`) y se
   validan al arrancar.
2. La retención se basa en timestamps persistidos en SQLite, no en el estado en
   memoria, para que funcione tras reinicios.
3. Un job en estado `queued`, `preprocessing`, `running`, `postprocessing` o
   `cancelling` está **activo**: no se borran sus ficheros, aunque hayan superado el
   TTL. El barrido vuelve a evaluarlos cuando terminan.
4. El borrado manual (`DELETE /api/v1/jobs/{id}`) es inmediato y elimina audio,
   transcripción y artefactos, salvo que el job esté activo (409).
5. El barrido es idempotente y tolera ficheros ya ausentes.
6. Los ficheros temporales de subida/preprocesado se eliminan en `finally` y en el
   arranque del servicio (huérfanos de un crash).
7. **TTL=0 significa expiración inmediata**, no retención infinita. Valores negativos
   son inválidos.
8. Los artefactos de un trabajo activo están exentos, igual que el audio. El WAV
   normalizado caduca como máximo al mismo tiempo que el audio original.
9. Una eliminación física fallida conserva la referencia y se reintenta en el
   siguiente barrido; nunca se olvida un fichero que sigue en disco.
7. No se registran rutas de usuario ni contenido en logs de retención; solo IDs y
   recuentos.

## Consecuencias

### Positivas

- Privacidad por defecto sin impedir el historial.
- Comportamiento predecible tras reinicios.
- El borrado manual sigue siendo posible en cualquier momento.

### Negativas

- Hay que implementar un barrido periódico y coordinarlo con los jobs activos.
- El audio de trabajos largos puede superar las 24 h de retención antes de que el
  usuario lo descargue; es una decisión de privacidad deliberada.
- Los exports cacheados caducan a los 7 días y se regeneran.

## Verificación

- Tests con reloj controlado: audio/transcripción/artefacto caducados se borran.
- Test de job activo: no se borra aunque el TTL esté vencido.
- Test de reinicio: la política se aplica tras reconstruir el estado desde SQLite.
- Test de borrado manual y de ficheros ya ausentes.
