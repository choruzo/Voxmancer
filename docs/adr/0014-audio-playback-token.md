# ADR 0014 — Token de reproducción de audio de corta duración

- **Estado:** Aceptado
- **Fecha:** 2026-12-11
- **Decisores:** propietario del proyecto
- **Relacionado:** ADR 0008 (API keys), ADR 0007 (retención), ADR 0011
  (extensiones web), `docs/m3_review.md` (M3-R01, M3-R03), `docs/m4_plan.md` §10,
  `docs/architecture.md`, `docs/openapi.json`

## Contexto

El visor web reproduce el audio original de un trabajo. Hasta M3 el reproductor
descargaba el fichero completo como `Blob` mediante `fetch` con la cabecera
`Authorization: Bearer <api key>`, lo que obligaba a mantener el audio entero en
memoria del navegador y renunciaba al streaming con `Range` (M3-R01). Un elemento
`<audio>` no puede enviar cabeceras personalizadas, así que la única vía de
reproducir de forma progresiva y saltar a un instante es darle una URL que el
navegador pueda pedir por sí mismo y que siga autenticada.

El servicio es de un solo proceso por directorio de datos (lock de instancia), la
API escucha en loopback por defecto, y el audio caduca por retención (24 h por
defecto, ADR 0007). No hay usuarios ni sesiones: el único factor de autenticación
son las API keys y los scopes de ADR 0008.

## Decisión

1. **Endpoints**
   - `POST /api/v1/jobs/{id}/audio-token` exige la autenticación normal (scope
     `read`) y devuelve un token, su caducidad y una URL relativa de reproducción.
   - `GET /api/v1/jobs/{id}/audio` acepta **o** la cabecera habitual
     (`Authorization` / `X-API-Key`) **o** un token de reproducción válido en el
     parámetro `token`. Mantiene `Accept-Ranges: bytes`, `206` parciales, `416`
     para rangos insatisfacibles y `410 audio_expired` cuando el audio ya no
     existe.
2. **Token**: `secrets.token_urlsafe(32)` (256 bits de entropía), aleatorio
   criptográficamente seguro, **ligado a un único `job_id`** y solo para lectura de
   su audio. No concede ningún otro scope.
3. **Vigencia: 60 s**, impuesta en el servidor. No hay renovación implícita: un
   token caducado devuelve `401 playback_token_invalid` y el cliente puede pedir
   otro con la API key. Se rechaza explícitamente cualquier token con más de 512
   caracteres.
4. **Almacenamiento**: solo en memoria del proceso, como **SHA-256 del token**.
   No se persiste en SQLite, no se escribe en logs y no se puede recuperar. Un
   reinicio invalida las URLs vigentes (el reproductor pide un token nuevo).
5. **Comparación en tiempo constante** con `hmac.compare_digest` tras localizar la
   entrada por su digest; el `job_id` se compara con la misma primitiva.
6. **Redacción de logs**: la ruta reescribe el `query_string` del scope ASGI antes
   de devolver la respuesta, de modo que el *access log* de Uvicorn registra
   `token=<redacted>`. La API key nunca viaja en la URL, ni en query, ni en logs.
7. **Sin cambios en CORS**: el navegador consume la URL relativa en el mismo
   origen que sirve el frontend. No se habilita ningún origen adicional.
8. **Carrera con la retención (M3-R03)**: cada respuesta de audio adquiere un
   *lease* en memoria con recuento de referencias y fecha límite de seguridad
   (6 h); el barrido omite rutas con lease activo y activos accedidos en los
   últimos 600 s (`last_accessed_at`). El `DELETE` manual de un trabajo cuyo audio
   se está sirviendo responde `409 audio_in_use`.

## Modelo de amenaza

| Amenaza | Mitigación |
|---|---|
| Adivinar un token | 256 bits aleatorios de `secrets`; espacio inviable. |
| Reutilizar un token en otro trabajo | El token se resuelve contra el `job_id` de la ruta; si no coincide → `401`. |
| Usar un token para escribir o borrar | El token solo autoriza `GET .../audio`; el resto de endpoints siguen exigiendo la API key y su scope. |
| Robar el token de logs | No se registra: redacción del query en el scope ASGI; tampoco se persiste. |
| Robo por `Referer` desde otro sitio | El token caduca en 60 s, es de un solo trabajo y solo permite leer audio; no concede acceso a transcripciones. |
| Fuerza bruta contra el endpoint | La emisión exige la API key (Argon2id, ADR 0008); el token se compara en tiempo constante y se purga al caducar. |
| URL filtrada en el historial del navegador | TTL de 60 s y alcance de un único audio; el frontend no la comparte ni la introduce en la navegación. |
| Borrado del fichero durante la reproducción | Lease + `last_accessed_at`; si el fichero desaparece antes de enviar, `410` (nunca `500` ni corte silencioso). |
| Fuga del token por un proxy inverso | **Riesgo residual** documentado abajo. |

## Por qué no la API key en la URL o en un query param

La API key es un secreto de larga duración con scopes `read`, `write` y `admin`.
Ponerla en una URL la expone a logs de acceso, historial del navegador, cabecera
`Referer`, capturas y proxies; además no se puede revocar sin rotar la clave y no
está limitada a un trabajo. El token es lo contrario: un secreto efímero, de un
solo uso funcional y de 60 s, cuya filtración no compromete la administración del
servicio. El endpoint de emisión sí exige la API key, de modo que solo un cliente
ya autenticado puede pedir un token.

## Por qué no una cookie

Una cookie es una credencial **ambiental**: el navegador la adjunta a cualquier
petición que encaje con su dominio y ruta, y su seguridad depende de
`SameSite`/`Path`/`HttpOnly` y de la ausencia de CSRF. Introducir cookies obligaría
a mantener estado de sesión, política de CSRF y una segunda forma de autenticar el
mismo recurso. El token explícito en la URL es más fácil de razonar, no se envía
por defecto a peticiones que no lo piden y desaparece solo. Se descarta también
`Set-Cookie` para el audio: añadiría un mecanismo de autenticación paralelo al
modelo de API keys sin necesidad.

## Riesgo residual

El token viaja en el query string porque `<audio>` no permite cabeceras. La
aplicación lo redacta del scope que consume el *access log* de Uvicorn, pero un
**proxy inverso o un CDN delante de Voxmancer podría registrar la URL completa**
antes de que la aplicación la vea. Mitigaciones: (a) desplegar en loopback o tras
un proxy propio que no registre query strings sensibles; (b) el token caduca en
60 s y solo permite leer un audio concreto; (c) el audio caduca por retención.
No se declara resuelto: queda como limitación conocida en la documentación de
despliegue.

## Alternativas consideradas

- **API key en la URL**: rechazada por exposición y por no estar acotada a un
  recurso (ver arriba).
- **Cookie de sesión para el audio**: rechazada por credencial ambiental, CSRF y
  estado adicional.
- **`fetch` con `Range` y MediaSource Extensions**: conserva la cabecera, pero no
  soporta WAV en los navegadores principales y complica el reproductor; el audio
  de entrada puede ser WAV, MP3, OGG o M4A.
- **Blob completo con la cabecera** (comportamiento de M3): sigue disponible en el
  cliente para pruebas, pero no es reproducción progresiva y no escala con audios
  grandes; el reproductor ya no lo usa.
- **URL firmada persistida en base de datos**: más estado, migraciones y limpieza
  para una ventaja dudosa en un servicio de un solo proceso. Se prefiere un store
  en memoria.
- **Servir el audio sin autenticación en una ruta oscura**: rechazada; oscurecer
  la ruta no es autenticación.

## Consecuencias

### Positivas

- Reproducción progresiva real con `Range`, sin cargar el fichero entero en
  memoria, y navegación por segmentos/palabras fiable.
- La API key nunca aparece en una URL.
- El modelo de autenticación principal no cambia; el token es una capacidad
  adicional, acotada y de corta vida.
- La carrera acceso/borrado deja de producir `500` o cortes silenciosos.

### Negativas

- El token en el query string es un riesgo residual ante proxies que registren
  URLs.
- Un reinicio invalida los tokens vigentes; el reproductor debe pedir otro.
- Un token de 60 s obliga al cliente a renovarlo durante audios largos.

## Verificación

- `tests/api/test_audio_playback.py`: emisión con/sin auth y scopes, GET solo con
  token, `401` por token caducado y por trabajo distinto, `206`/`416`, `410` con
  el audio eliminado, barrido durante reproducción, `409 audio_in_use` y
  redacción del query.
- `tests/api/test_m4_aggregates.py`: agregados históricos idempotentes.
- `tests/integration/test_migrations.py` y `alembic check` cubren la migración.
