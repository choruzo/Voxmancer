# ADR 0029 — Asistente local para la instalación con Docker

**Estado** Accepted
**Fecha** 2026-12-14
**Alcance** Ampliación de distribución tras M7 solicitada por el propietario.
NFR-01, NFR-06 y NFR-15.

## Contexto

La instalación manual exige obtener un motor y sus bibliotecas, comprobar los
pesos, construir la imagen y preparar la base y las credenciales en orden.
Windows puede ejecutar la misma imagen Linux con Docker Desktop.

## Decisión

Los lanzadores del usuario invocan el mismo programa con la biblioteca estándar
de Python. El asistente local usa un puerto aleatorio en 127.0.0.1, una sesión
temporal con token aleatorio, verificación de Host y origen, y una lista cerrada
de ficheros. Solo admite puerto, hilos y dos identificadores de modelo.
`--cli` ejecuta la misma secuencia en primer plano. El cliente Docker local
recibe argumentos separados y el motor de voz se ejecuta en el contenedor.

La instalación usa las fuentes de aplicación del commit elegido al construir el
paquete, el Dockerfile del proyecto y la configuración Compose con un nombre de
proyecto e imagen independientes. Cada descarga tiene tamaño y SHA-256 fijados.
La clave se crea antes de arrancar la API, que exige autenticación. Se entrega
una sola vez y queda fuera de los archivos de configuración. No se toca una
carpeta de despliegue existente de otra sesión.

### Arranque por URL en Linux

El propietario pidió poder invocar `install.sh` mediante `curl`. Si se lee
desde la entrada estándar, el lanzador del repositorio descarga por HTTPS
un commit fijado y comprueba su contenido antes de importar el asistente.
El paquete de distribución incluye además un lanzador autocontenido que
verifica su archivo integrado. Ambos usan temporales privados y conservan
los argumentos de la CLI. El archivo inicial debe proceder de una fuente de
confianza. La comprobación de los componentes no autentica el propio script.

## Consecuencias y alternativas

Se evitan dos implementaciones de la instalación, un servicio web permanente y
un contenedor auxiliar con acceso al socket Docker. El equipo debe tener
Docker con Compose y acceso a Internet. Un cliente remoto no es compatible con
los montajes locales. El asistente cubre instalaciones nuevas. Las migraciones
de instalaciones existentes siguen el procedimiento de recuperación.

El único recurso auxiliar cuando falta Python es CPython portátil de
[python-build-standalone de Astral](https://github.com/astral-sh/python-build-standalone/releases/tag/20261201),
3.12.16 para x64, con licencia PSF y avisos de los componentes incluidos en
la distribución del proveedor. Ocupa unos 35 MB comprimido para Linux y
22 MB para Windows. Se descarga bajo demanda, se comprueba y se retira al
salir. Al cambiar de versión se revisan procedencia, licencias y hashes. No se
redistribuyen los binarios de Python, FFmpeg, CrispASR ni los pesos.

## Verificación

[Guía de instalación](../installers.md), pruebas en `tests/unit/test_installer.py`,
`web/e2e/installer.spec.ts` y `tools/verify_installer.py`. La validación
del lanzador en Windows y la prueba con Docker Desktop se registran por
separado en [estado](../project_status.md).
