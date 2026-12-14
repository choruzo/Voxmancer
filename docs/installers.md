# Instalar Voxmancer con Docker

Los instaladores preparan una **instalación nueva y local** en Linux x86_64 o
Windows x64. La aplicación, FFmpeg y el motor de voz se ejecutan en un
contenedor Linux. El asistente se cierra al terminar y Voxmancer sigue en
marcha. Windows requiere Docker Desktop con contenedores Linux. La validación
completa en un equipo Windows sigue pendiente.

## Antes de empezar

- CPU x86_64 con AVX2. El perfil de Compose limita el contenedor a dos CPU y
  3 GiB de RAM. Reserva espacio para las imágenes, la compilación, el modelo
  y tus grabaciones. No se necesita GPU.
- [Docker Engine en Linux](https://docs.docker.com/engine/install/) con el
  complemento Compose 2.24 o posterior, o [Docker Desktop en Windows](https://docs.docker.com/desktop/setup/install/windows-install/)
  con el motor Linux local en marcha. Comprueba que `docker info` y
  `docker compose version` funcionan con tu usuario.
- Conexión a Internet para las descargas iniciales. El asistente no instala
  Docker, no requiere permisos de administrador y no modifica los servicios
  del sistema. No hace falta instalar Git, Node ni Python para usar los paquetes.
- Si utilizas un archivo comprimido, extráelo en una carpeta nueva. Si recibes `SHA256SUMS`
  con la distribución, compara el hash de tu archivo antes de abrirlo.

## Linux

### Instalación por URL

Elige una fuente de confianza. Al usar `curl | sh` ejecutas el código de la
URL con los permisos de tu usuario. La verificación del contenido posterior
no sustituye la comprobación del propio lanzador.

En Linux x86_64 con glibc puedes abrir el asistente desde cualquier
directorio con un solo comando.

```sh
curl -fsSL https://raw.githubusercontent.com/choruzo/Voxmancer/main/install.sh | sh
```

Para instalar directamente en la terminal, pasa los argumentos después de
`sh -s --`. Esta variante autoriza las descargas sin otra confirmación.

```sh
curl -fsSL https://raw.githubusercontent.com/choruzo/Voxmancer/main/install.sh | sh -s -- --cli --port 8080 --threads 4 --model q4_k
```

El lanzador obtiene de GitHub el código de una revisión fija, comprueba el
SHA-256 del listado de archivos y ejecuta el asistente en un directorio
temporal. Usa las utilidades GNU `tar`, `gzip`, `find`, `sort`, `xargs`,
`sha256sum` y `mktemp`. No clona el repositorio ni importa código del
directorio desde el que se lanza. La configuración y los datos permanecen
en el equipo tras eliminar el directorio temporal.

### Archivo único para distribuir o probar antes de publicar

El proceso de empaquetado genera también `dist/installers/install.sh` con
el paquete Linux integrado. Puedes servir ese archivo por HTTPS con la
misma sintaxis de `curl`. Necesita `base64` para extraer el contenido y
comprueba el SHA-256 del paquete antes de abrirlo. Esta variante evita
la descarga del código desde GitHub. Las descargas de Python si falta,
el motor, el modelo y las dependencias de Docker se mantienen.

Para generar y probar el archivo desde la raíz de una copia del repositorio
con Git y `uv`, ejecuta estos comandos.

```sh
uv run python tools/build_installers.py
curl -fsSL "file://$PWD/dist/installers/install.sh" | sh
```

Si prefieres revisar el script primero, descárgalo a un archivo, comprueba
su suma con la del distribuidor, léelo y después ejecútalo con `sh install.sh`.

### Instalación desde el paquete comprimido

Desde la carpeta de descarga:

```sh
sha256sum Voxmancer-Linux-x64.tar.gz
tar -xzf Voxmancer-Linux-x64.tar.gz
cd Voxmancer
./install.sh
```

El lanzador usa Python 3.11 o posterior si ya está disponible. Si falta,
necesita `curl`, `tar`, `gzip` y `sha256sum` para preparar Python temporalmente.

## Windows

Puedes [descargar el código de GitHub en ZIP](https://github.com/choruzo/Voxmancer/archive/refs/heads/main.zip),
extraerlo y abrir `install.cmd` en la carpeta `Voxmancer-main`.

Si tienes el paquete `Voxmancer-Windows-x64.zip` generado por el proceso de
empaquetado, comprueba su suma en PowerShell y extrae el contenido.

```powershell
Get-FileHash .\Voxmancer-Windows-x64.zip -Algorithm SHA256
Expand-Archive .\Voxmancer-Windows-x64.zip -DestinationPath .
cd Voxmancer
.\install.cmd
```

También puedes usar **Extraer todo** y hacer doble clic en `install.cmd`.
Mantén la consola abierta mientras usas el asistente. Si no está disponible
`py -3.12`, el lanzador usa las herramientas de Windows `curl.exe`, `tar.exe`
y Windows PowerShell para preparar Python temporalmente.

## Asistente

1. El navegador abre un enlace privado en 127.0.0.1 con un puerto temporal.
   Si no se abre, copia la URL completa de la consola en el mismo equipo.
   No compartas ese enlace. Puedes usar `--no-browser` para abrirlo tú.
2. Elige el puerto de la aplicación (8080 por defecto), los hilos del motor
   (1 a 8) y la variante de Cohere Transcribe 2 Nano. Q4_K ocupa unos 284 MB
   y Q8_0 unos 504 MB. El número de hilos no cambia la cuota de CPU de Docker.
3. Revisa las descargas y confirma. El asistente comprueba el equipo, descarga
   y verifica el motor y los pesos, construye la imagen, migra la base de
   datos, genera la primera clave y espera la respuesta de `/ready`.
4. Pulsa **Obtener la clave**, guárdala en un gestor de contraseñas y confirma
   que la has guardado. Se entrega una sola vez. Abre Voxmancer e introduce la
   clave. El acceso predeterminado es <http://127.0.0.1:8080/>.
5. Pulsa **Terminar asistente**. También se apaga a los 15 minutos de abrirlo
   sin instalar, o 15 minutos después del éxito o del error. Este límite no
   corta una instalación en curso.

## Instalación directa en terminal

`--cli` autoriza las mismas descargas y omite el navegador y la confirmación.
Muestra las etapas y la clave al terminar. No redirijas la salida a un log.

```sh
./install.sh --cli --port 8080 --threads 4 --model q4_k
```

```powershell
.\install.cmd --cli --port 8080 --threads 4 --model q4_k
```

## Dónde queda instalado

- En Linux se usa `$XDG_DATA_HOME/voxmancer/docker`, normalmente
  `~/.local/share/voxmancer/docker`.
- En Windows se usa `%LOCALAPPDATA%\Voxmancer\docker`.

Esa carpeta contiene Compose, la configuración, CrispASR y el modelo.
Conserva la carpeta. La base de datos, los audios y los resultados están en
un volumen de Docker independiente. Puedes borrar la carpeta del instalador
extraído tras cerrar el asistente. Desde la carpeta de instalación puedes
comprobar, detener y volver a iniciar el servicio.

```sh
docker compose ps
docker compose stop voxmancer
docker compose up -d --no-build --wait voxmancer
```

No uses `down -v` si quieres conservar tus datos. Si pierdes la clave, crea
otra en esa misma carpeta. Esto no revoca la anterior.

```sh
docker compose run --rm voxmancer keys create --name recovery --scopes read,write,admin
```

## Si algo falla

| Código | Acción |
|---|---|
| `docker_unavailable`, `compose_unavailable` | Arranca Docker local, revisa los permisos y la versión de Compose. |
| `unsupported_platform` | Comprueba AVX2, x64 y contenedores Linux. |
| `port_busy`, `invalid_settings` | Elige un puerto libre entre 1024 y 65535 y revisa los hilos y el modelo. |
| `download_failed`, `checksum_mismatch` | Comprueba la red. Una descarga alterada se descarta. Nunca omitas la verificación. |
| `build_failed` | Comprueba el espacio y el acceso a registros y repositorios. Para diagnosticar, ejecuta `docker build -f deploy/docker/Dockerfile .` desde el paquete extraído. |
| `io_error`, `database_failed`, `key_failed`, `start_failed` | Revisa espacio, permisos de carpetas compartidas con Docker y `docker compose logs --tail 50 voxmancer` en la instalación. Reintenta en la misma pestaña. |
| `already_installed` | La carpeta de instalación ya existe. Puede contener una instalación parcial. No se modifica. Consulta la recuperación de abajo. |
| `install_busy` | La instalación está en curso. Espera al resultado. |
| `unauthorized`, `key_unavailable` | Usa el enlace privado original. Si la clave ya se entregó o la sesión expiró, genera otra desde la terminal. |

Si falla la comprobación final de `/ready`, pulsa **Reintentar** en la misma
pestaña. Con los mismos ajustes, el asistente repite el arranque y conserva
la clave pendiente sin volver a descargar el modelo. Si el puerto está en
uso, solo continúa cuando Compose confirma que lo publica el contenedor
de esa sesión. Si otro servicio ocupa el puerto, elige otro en los ajustes.

Si cierras la consola tras un error y ya hay una carpeta de instalación,
inspecciona su configuración antes de continuar. Si el servicio nunca llegó
a arrancar, desde esa carpeta puedes repetir `docker compose run --rm voxmancer db upgrade`,
crear la clave de recuperación y arrancar con el comando anterior. Si faltan
archivos, conserva la carpeta y el volumen antes de preparar otra instalación.
Los lanzadores no actualizan despliegues existentes.

## Privacidad y procedencia

El lanzador puede descargar [Python portátil 3.12.16](https://github.com/astral-sh/python-build-standalone/releases/tag/20261201)
antes de abrir la interfaz. Comprueba su SHA-256, lo extrae en un directorio
temporal y lo retira al salir normalmente. La instalación confirmada descarga
[CrispASR 0.8.57](https://github.com/CrispStrobe/CrispASR/releases/tag/v0.8.57)
y [Cohere Nano](https://huggingface.co/cstr/cohere-transcribe-2.0-nano-GGUF)
con revisión y SHA-256 fijados. La construcción Docker usa las bases y
dependencias del Dockerfile, incluidos FFmpeg, los repositorios Debian,
PyPI y npm. No se envían archivos de audio ni transcripciones. El asistente no
monta el socket de Docker ni deja un servidor adicional en ejecución.
