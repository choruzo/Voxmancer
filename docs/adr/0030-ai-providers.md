# ADR 0030 — Proveedores de análisis por grabación

**Estado** Accepted
**Fecha** 2026-12-14
**Alcance** M8, FR-92..FR-97, NFR-01, NFR-02 y NFR-20.

## Contexto

El propietario autorizó M8 para usar servicios compatibles con OpenAI y modelos
locales desde una misma instalación. La transcripción de audio sigue siendo local.
Un cambio de proveedor durante la espera de un análisis podría enviar texto a
un destino distinto del que vio el usuario.

## Decisión

Se amplían los puntos 2, 4 y 5 del [ADR 0021](0021-llm-integration.md).
El proveedor de entorno sigue disponible como `environment`. Un administrador
puede guardar una configuración por proveedor y consultar su catálogo con una
acción explícita. Los clientes usan el mismo transporte, sin SDK nuevos,
redirecciones ni proxies implícitos. Los destinos personalizados requieren
HTTPS salvo loopback y el puente de Docker `host.docker.internal`.

La clave del proveedor es una credencial de salida recuperable. El administrador
puede sustituirla o eliminar el proveedor. La API nunca devuelve el valor.
La clave de entorno permanece en el entorno. Los perfiles de la web se guardan
por sustitución atómica en `secrets/llm.json` bajo el directorio de datos, con
modo 0600 en POSIX. El fichero contiene secretos en claro. Se excluye del backup
integrado. Proteger volumen, cuenta del servicio y copias externas. Usar HTTPS
para administrar Voxmancer a distancia. Las claves de acceso a Voxmancer siguen
almacenadas como hashes.

Se exige `VOXMANCER_LLM_ALLOW_REMOTE=true` para destinos externos y para proxy,
además de consentimiento por análisis ligado a la revisión del proveedor.
La revisión incluye el esquema, host y puerto efectivo del proxy, sin credenciales,
tanto para el proveedor de entorno como para los guardados. Cambiar el proxy,
el modelo o guardar la configuración invalida la selección anterior.
La cola conserva identificador, revisión y consentimiento, nunca la clave.
Se comprueba el destino al admitir y al ejecutar. Una petición ya enviada
no se puede retirar. Elegir otro predeterminado solo afecta a nuevas selecciones.

Los perfiles `study` y `chat` reutilizan el artefacto con citas y el ciclo de
vida del [ADR 0022](0022-analysis-job-lifecycle.md). El chat muestra únicamente
temas con citas válidas o una indicación de evidencia insuficiente. Puede usar
hasta cuatro turnos enlazados desde el seleccionado, de la misma grabación y
revisión del proveedor, con un máximo por turno de 300 caracteres de pregunta
y 700 de respuesta. Una respuesta de chat
no sustituye al último resumen en las plantillas.

El estado de cada tarea pertenece al análisis compartido. Se conserva en su
configuración, separado de la salida inmutable del modelo, y expira con el
artefacto. La escritura condicional evita perder marcas concurrentes. Los plazos
relativos se guardan como texto citado, sin deducir una fecha del calendario.

## Consecuencias

Los usuarios con permiso de escritura pueden consumir créditos de la instalación.
El proveedor recibe el texto efectivo, índices, marcas de tiempo, etiquetas de
hablante cuando existen y las instrucciones y el contexto elegidos. Puede conservar
esos datos según sus propias condiciones. El borrado local no implica borrado en
el proveedor. Un endpoint local puede a su vez reenviar peticiones. El operador
debe revisar su configuración. La existencia de una cita no garantiza fidelidad
semántica. D-10 y D-13 continúan abiertas.
