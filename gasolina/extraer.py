# SPDX-FileCopyrightText: 2026 Genaro Aurelio Antonio Pacheco (Gaap72)
# SPDX-License-Identifier: MIT
# https://github.com/Gaap72/gasolina-mx · gaap72-fp-df4968c30e
"""Extracción robusta de los archivos XML públicos de la CRE."""

from __future__ import annotations

import gzip
import http.client
import io
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path
from typing import Any

from gasolina import __version__

URL_PLACES = "https://publicacionexterna.azurewebsites.net/publicaciones/places"
URL_PRICES = "https://publicacionexterna.azurewebsites.net/publicaciones/prices"
USER_AGENT = f"gasolina-mx/{__version__} (+https://github.com/Gaap72/gasolina-mx)"

TIMEOUT_SEGUNDOS = 30.0
REINTENTOS_DEFECTO = 3
ESPERA_BASE_SEGUNDOS = 2.0
TAMANO_MINIMO_BYTES = 500 * 1024
BOM_UTF8 = b"\xef\xbb\xbf"


class ErrorExtraccion(RuntimeError):
    """Error al descargar o validar los XML publicados por la CRE."""


def validar_xml_cre(contenido: bytes, tamano_minimo: int = TAMANO_MINIMO_BYTES) -> None:
    """Comprueba tamaño mínimo y que el contenido sea XML de la CRE bien formado."""
    if not contenido:
        raise ErrorExtraccion("La respuesta de la fuente está vacía (0 bytes).")

    if len(contenido) < tamano_minimo:
        raise ErrorExtraccion(
            f"La respuesta pesa {len(contenido)} bytes, por debajo del mínimo esperado "
            f"({tamano_minimo} bytes)."
        )

    # Los XML de la CRE suelen incluir BOM UTF-8 aunque el Content-Type sea text/html.
    limpio = contenido[len(BOM_UTF8) :] if contenido.startswith(BOM_UTF8) else contenido

    raiz: ET.Element | None = None
    lugares_encontrados = 0

    try:
        for evento, elem in ET.iterparse(io.BytesIO(limpio), events=("start", "end")):
            if evento == "start" and raiz is None:
                raiz = elem
                if raiz.tag != "places":
                    raise ErrorExtraccion(
                        f"Raíz XML inesperada: <{raiz.tag}> (se esperaba <places>)."
                    )
            elif evento == "end" and elem.tag == "place":
                lugares_encontrados += 1
                elem.clear()
                if raiz is not None:
                    raiz.clear()
    except ET.ParseError as exc:
        raise ErrorExtraccion(f"El contenido descargado no es XML válido: {exc}") from exc

    if raiz is None or lugares_encontrados == 0:
        raise ErrorExtraccion("El XML no contiene ningún elemento <place>.")


def descargar_xml(
    url: str,
    *,
    timeout: float = TIMEOUT_SEGUNDOS,
    reintentos: int = REINTENTOS_DEFECTO,
    espera_base: float = ESPERA_BASE_SEGUNDOS,
    tamano_minimo: int = TAMANO_MINIMO_BYTES,
    dormir: Callable[[float], Any] = time.sleep,
    abrir_url: Callable[..., Any] = urllib.request.urlopen,
) -> bytes:
    """Descarga un XML de la CRE con reintentos exponenciales y validación de contenido.

    Realiza 1 intento inicial más hasta ``reintentos`` reintentos con espera creciente
    (``espera_base * 2**i``). Acepta cualquier ``Content-Type`` porque el servidor de la
    CRE responde ``text/html`` para archivos XML.
    """
    solicitud = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/xml, text/xml, */*",
        },
    )

    ultimo_error: Exception | None = None
    total_intentos = max(1, reintentos + 1)

    for intento in range(total_intentos):
        try:
            with abrir_url(solicitud, timeout=timeout) as respuesta:
                estado = getattr(respuesta, "status", None)
                if estado is not None and not (200 <= int(estado) < 300):
                    raise ErrorExtraccion(f"Respuesta HTTP inesperada ({estado}) desde {url}.")
                contenido: bytes = respuesta.read()

            validar_xml_cre(contenido, tamano_minimo=tamano_minimo)
            return contenido
        except (
            urllib.error.URLError,
            http.client.HTTPException,
            TimeoutError,
            OSError,
            ErrorExtraccion,
        ) as exc:
            ultimo_error = exc
            if intento < reintentos:
                espera = espera_base * (2**intento)
                if espera > 0:
                    dormir(espera)

    raise ErrorExtraccion(
        f"No se pudo obtener XML válido desde {url} tras {total_intentos} intento(s). "
        f"Último error: {ultimo_error}"
    ) from ultimo_error


def guardar_gzip(contenido: bytes, ruta_destino: Path) -> Path:
    """Guarda el contenido crudo comprimido con gzip en la ruta indicada."""
    ruta_destino.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(ruta_destino, "wb") as archivo:
        archivo.write(contenido)
    return ruta_destino


def extraer_dia(
    fecha: str,
    directorio_crudos: Path = Path("datos/crudos"),
    *,
    url_places: str = URL_PLACES,
    url_prices: str = URL_PRICES,
    timeout: float = TIMEOUT_SEGUNDOS,
    reintentos: int = REINTENTOS_DEFECTO,
    espera_base: float = ESPERA_BASE_SEGUNDOS,
    tamano_minimo: int = TAMANO_MINIMO_BYTES,
    dormir: Callable[[float], Any] = time.sleep,
    abrir_url: Callable[..., Any] = urllib.request.urlopen,
) -> tuple[Path, Path]:
    """Descarga places y prices de la CRE y los guarda comprimidos por fecha.

    Primero valida ambas descargas en memoria; si alguna falla lanza ``ErrorExtraccion``
    sin escribir archivos parciales en disco.
    """
    datos_places = descargar_xml(
        url_places,
        timeout=timeout,
        reintentos=reintentos,
        espera_base=espera_base,
        tamano_minimo=tamano_minimo,
        dormir=dormir,
        abrir_url=abrir_url,
    )
    datos_prices = descargar_xml(
        url_prices,
        timeout=timeout,
        reintentos=reintentos,
        espera_base=espera_base,
        tamano_minimo=tamano_minimo,
        dormir=dormir,
        abrir_url=abrir_url,
    )

    carpeta_dia = directorio_crudos / fecha
    ruta_places = guardar_gzip(datos_places, carpeta_dia / "places.xml.gz")
    ruta_prices = guardar_gzip(datos_prices, carpeta_dia / "prices.xml.gz")
    return ruta_places, ruta_prices
