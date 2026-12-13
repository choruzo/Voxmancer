# ADR 0027 — Procesamiento local de audio en Docker

**Estado** Accepted
**Fecha** 2026-12-13
**Alcance** M7, FR-02, imagen Linux x86_64. Decisión solicitada por el propietario.

## Contexto

En Debian 13, el paquete completo de FFmpeg enlaza con libxml2 y con librist,
que carga libmbedcrypto16. Trivy detectó tres CVE críticas en esas bibliotecas.
El flujo de ficheros locales requiere sondeo, decodificación y normalización.

## Decisión

Compilar FFmpeg 7.1.6 desde el archivo oficial verificado por SHA-256 en una
etapa aislada. Mantener bibliotecas compartidas LGPL-2.1-or-later, aceleración
SIMD de CPU, solo protocolos file y pipe y salida WAV PCM de 16 bits. Desactivar
red y autodetección de bibliotecas. El paquete completo de Debian solo se usa
para generar entradas sintéticas en un destino de prueba independiente.

## Consecuencias

Se elimina el árbol de dependencias de RIST y XML. La lista explícita de
decodificadores limita los códecs dentro de cada contenedor. Cada ampliación
debe probarse con una entrada real del formato correspondiente. La instalación
nativa sigue usando las herramientas del sistema.

El equipo mantiene versión y hash, revisa [avisos de FFmpeg](https://ffmpeg.org/security.html)
y repite el ensayo de formatos, el análisis de Trivy y el inventario en cada
actualización. Trivy no cubre automáticamente el código compilado fuera de
dpkg. El SBOM añade la fuente explícitamente. Antes de redistribuir, acompañar
los binarios con el código fuente correspondiente y revisar las obligaciones de
[licencia de FFmpeg](https://ffmpeg.org/legal.html) y de los códecs.
