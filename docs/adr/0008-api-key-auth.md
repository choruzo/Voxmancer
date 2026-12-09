# ADR 0008 — Autenticación y autorización por API keys

- **Estado:** Aceptado
- **Fecha:** 2026-12-09
- **Decisores:** propietario del proyecto
- **Relacionado:** ADR 0002, `docs/requirements.md` (Q-09)

## Contexto

El MVP se ejecuta en un host local y puede exponerse en una red doméstica o de
laboratorio. Necesita un control de acceso simple, sin usuarios, OIDC ni RBAC
complejo, que no filtre credenciales en logs y que no estorbe en loopback.

## Decisión

1. **API keys** con scopes:
   - `read`: consultar estado, resultados, historial, exports y sistema.
   - `write`: crear subidas/jobs, cancelar y editar transcripciones.
   - `admin`: gestionar claves, motores y configuración expuesta.
2. Almacenamiento con **Argon2id** (hash + salt por clave). Nunca se guarda la clave
   completa ni se puede recuperar.
3. La clave completa se muestra **una sola vez**, en la respuesta de creación.
4. Se puede **revocar** y **rotar**: rotar crea una clave nueva y marca la anterior
   como revocada; no reescribe el hash.
5. **Sin autenticación solo en loopback** (`127.0.0.1`/`::1`) y si
   `VOXMANCER_AUTH_REQUIRED=false` (default en loopback).
6. Si el bind no es loopback, el arranque **exige** auth: sin claves configuradas o
   con `auth_required=false`, el servicio se niega a arrancar (fail closed).
7. Las claves se envían en `Authorization: Bearer <key>` o `X-API-Key`. Comparación
   de hashes en tiempo constante; `last_used_at` se actualiza sin bloquear.
8. **Nunca** se registran claves, hashes, cabeceras `Authorization` ni cuerpos de
   creación de claves. Los errores devuelven 401/403 sin detalles sensibles.
9. Las operaciones Argon2 se ejecutan fuera del event loop (`asyncio.to_thread`).
10. Cuando la autenticación está activa, `/metrics` exige scope `read`; `/health` y
    `/ready` siguen siendo públicos para sondas.
9. No se implementan usuarios, OIDC ni RBAC por recurso en M2.

## Consecuencias

### Positivas

- Control de acceso suficiente para un servicio personal o de equipo pequeño.
- Sin dependencia de un proveedor de identidad.
- Un despliegue accidental en red no queda abierto por defecto.

### Negativas

- La gestión de claves es manual; no hay autoservicio.
- Los scopes son globales, no por job.
- Argon2id añade una dependencia (`argon2-cffi`) y coste de CPU por verificación
  (aceptable con caché de verificaciones recientes).

## Verificación

- Tests: sin clave en loopback → 200; sin clave en red → 401; scope insuficiente →
  403; clave revocada → 401; clave válida → 200.
- Test de arranque: bind a `0.0.0.0` sin auth → el proceso no arranca.
- Test de logs: ninguna clave ni hash aparece en la salida de un job.
- Test de rotación: la clave anterior deja de funcionar, la nueva funciona.
