# SPDX-FileCopyrightText: 2026 Genaro Aurelio Antonio Pacheco (Gaap72)
# SPDX-License-Identifier: MIT
# https://github.com/Gaap72/gasolina-mx · gaap72-fp-df4968c30e
"""Transformación en streaming, validación de calidad y agregación de precios."""

from __future__ import annotations

import gzip
import io
import math
import statistics
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from gasolina.ciudades import (
    NACIONAL,
    RADIO_CIUDAD_KM,
    RESTO_DEL_PAIS,
    asignar_ciudad,
)

TIPOS_VALIDOS: tuple[str, ...] = ("regular", "premium", "diesel")

# Límites geográficos aproximados del territorio mexicano
LAT_MIN = 14.0
LAT_MAX = 33.0
LON_MIN = -119.0
LON_MAX = -86.0

# Rango plausible de precios de combustible en pesos mexicanos por litro
PRECIO_MIN_DEFECTO = 15.0
PRECIO_MAX_DEFECTO = 40.0

BOM_UTF8 = b"\xef\xbb\xbf"


@dataclass(frozen=True, slots=True)
class Estacion:
    """Estación validada y asignada a una ciudad de referencia.

    El nombre de la fuente se omite a propósito: a veces es el de una persona física.
    """

    place_id: str
    cre_id: str
    latitud: float
    longitud: float
    ciudad: str
    estado: str
    distancia_km: float | None


@dataclass(frozen=True, slots=True)
class PrecioValido:
    """Registro de precio limpio asociado a una estación válida."""

    place_id: str
    tipo: str
    precio: float


@dataclass(frozen=True, slots=True)
class ResumenGrupo:
    """Estadísticos agregados por fecha, ciudad (o Nacional) y tipo de combustible."""

    fecha: str
    ciudad: str
    tipo: str
    estaciones: int
    minimo: float
    p25: float
    mediana: float
    p75: float
    maximo: float
    promedio: float


@dataclass(frozen=True, slots=True)
class CalidadDiaria:
    """Conteo de registros leídos, válidos y descartados por motivo."""

    fecha: str
    estaciones_leidas: int
    estaciones_validas: int
    precios_leidos: int
    precios_validos: int
    sin_ubicacion: int
    coordenadas_fuera: int
    sin_estacion: int
    precio_fuera_rango: int
    tipo_desconocido: int
    estaciones_sin_catalogo: int = 0
    estaciones_duplicadas: int = 0
    precios_duplicados: int = 0


@dataclass(slots=True)
class ResultadoTransformacion:
    """Resultado completo de transformar los XML de un día."""

    fecha: str
    estaciones: dict[str, Estacion]
    precios: list[PrecioValido]
    resumenes: list[ResumenGrupo]
    calidad: CalidadDiaria
    precio_min: float = PRECIO_MIN_DEFECTO
    precio_max: float = PRECIO_MAX_DEFECTO


class _FlujoSinBOM(io.RawIOBase):
    """Envoltorio ligero que omite el BOM UTF-8 al inicio sin cargar todo el archivo."""

    def __init__(self, flujo: BinaryIO) -> None:
        self._flujo = flujo
        self._inicio = True

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        if not self._inicio:
            return self._flujo.read(size)
        self._inicio = False
        cabecera = self._flujo.read(len(BOM_UTF8))
        if cabecera == BOM_UTF8:
            return self._flujo.read(size)
        if size is None or size < 0:
            return cabecera + self._flujo.read()
        restante = size - len(cabecera)
        if restante <= 0:
            return cabecera[:size]
        return cabecera + self._flujo.read(restante)


@contextmanager
def _abrir_xml_streaming(ruta: Path) -> Iterator[_FlujoSinBOM]:
    """Abre un archivo .xml o .xml.gz en modo binario omitiendo BOM UTF-8."""
    if ruta.suffix.lower() == ".gz":
        with gzip.open(ruta, "rb") as archivo:
            yield _FlujoSinBOM(archivo)  # type: ignore[arg-type]
    else:
        with ruta.open("rb") as archivo:
            yield _FlujoSinBOM(archivo)


def _parsear_float(texto: str | None) -> float | None:
    """Convierte texto a float finito o devuelve None si no es válido."""
    if texto is None:
        return None
    limpio = texto.strip()
    if not limpio:
        return None
    try:
        valor = float(limpio)
    except ValueError:
        return None
    return valor if math.isfinite(valor) else None


def calcular_percentil(valores_ordenados: list[float], proporcion: float) -> float:
    """Calcula un percentil con interpolación lineal (método R-7).

    Requiere una lista no vacía ya ordenada. Coincide con ``statistics.median`` para 0.5
    y funciona también cuando hay una sola observación.
    """
    if not valores_ordenados:
        raise ValueError("Se requiere al menos un valor para calcular percentiles.")
    if not (0.0 <= proporcion <= 1.0):
        raise ValueError("La proporción del percentil debe estar entre 0 y 1.")

    n = len(valores_ordenados)
    if n == 1:
        return valores_ordenados[0]

    posicion = (n - 1) * proporcion
    inferior = math.floor(posicion)
    superior = math.ceil(posicion)
    if inferior == superior:
        return valores_ordenados[inferior]

    peso = posicion - inferior
    return valores_ordenados[inferior] + peso * (
        valores_ordenados[superior] - valores_ordenados[inferior]
    )


def calcular_resumen(fecha: str, ciudad: str, tipo: str, valores: list[float]) -> ResumenGrupo:
    """Calcula estadísticas de resumen para un grupo de precios."""
    ordenados = sorted(valores)
    return ResumenGrupo(
        fecha=fecha,
        ciudad=ciudad,
        tipo=tipo,
        estaciones=len(ordenados),
        minimo=round(ordenados[0], 4),
        p25=round(calcular_percentil(ordenados, 0.25), 4),
        mediana=round(statistics.median(ordenados), 4),
        p75=round(calcular_percentil(ordenados, 0.75), 4),
        maximo=round(ordenados[-1], 4),
        promedio=round(statistics.fmean(ordenados), 4),
    )


def _clave_orden_ciudad(ciudad: str) -> tuple[int, str]:
    if ciudad == NACIONAL:
        return (0, "")
    if ciudad == RESTO_DEL_PAIS:
        return (2, ciudad.casefold())
    return (1, ciudad.casefold())


def _clave_orden_tipo(tipo: str) -> int:
    try:
        return TIPOS_VALIDOS.index(tipo)
    except ValueError:
        return len(TIPOS_VALIDOS)


def leer_estaciones_streaming(
    ruta_places: Path,
    *,
    lat_min: float = LAT_MIN,
    lat_max: float = LAT_MAX,
    lon_min: float = LON_MIN,
    lon_max: float = LON_MAX,
    radio_km: float = RADIO_CIUDAD_KM,
) -> tuple[dict[str, Estacion], int, int, int, int]:
    """Lee places.xml en streaming, valida coordenadas y asigna ciudad.

    Devuelve ``(estaciones_validas, leidas, sin_ubicacion, coordenadas_fuera, duplicadas)``.
    """
    estaciones: dict[str, Estacion] = {}
    leidas = 0
    sin_ubicacion = 0
    coordenadas_fuera = 0
    duplicadas = 0

    with _abrir_xml_streaming(ruta_places) as flujo:
        raiz: ET.Element | None = None
        for evento, elem in ET.iterparse(flujo, events=("start", "end")):
            if evento == "start" and raiz is None:
                raiz = elem
                continue
            if evento == "end" and elem.tag == "place":
                leidas += 1
                place_id = (elem.attrib.get("place_id") or "").strip()
                ubicacion = elem.find("location")
                lon = _parsear_float(ubicacion.findtext("x") if ubicacion is not None else None)
                lat = _parsear_float(ubicacion.findtext("y") if ubicacion is not None else None)

                if not place_id or lat is None or lon is None:
                    sin_ubicacion += 1
                elif not (lat_min <= lat <= lat_max and lon_min <= lon <= lon_max):
                    coordenadas_fuera += 1
                else:
                    if place_id in estaciones:
                        duplicadas += 1
                    cre_id = (elem.findtext("cre_id") or "").strip()
                    ciudad, estado, distancia_km = asignar_ciudad(lat, lon, radio_km=radio_km)
                    estaciones[place_id] = Estacion(
                        place_id=place_id,
                        cre_id=cre_id,
                        latitud=lat,
                        longitud=lon,
                        ciudad=ciudad,
                        estado=estado,
                        distancia_km=distancia_km,
                    )

                elem.clear()
                if raiz is not None:
                    raiz.clear()

    return estaciones, leidas, sin_ubicacion, coordenadas_fuera, duplicadas


def transformar_archivos(
    ruta_places: Path,
    ruta_prices: Path,
    fecha: str,
    *,
    precio_min: float = PRECIO_MIN_DEFECTO,
    precio_max: float = PRECIO_MAX_DEFECTO,
    lat_min: float = LAT_MIN,
    lat_max: float = LAT_MAX,
    lon_min: float = LON_MIN,
    lon_max: float = LON_MAX,
    radio_km: float = RADIO_CIUDAD_KM,
) -> ResultadoTransformacion:
    """Ejecuta la transformación completa de places y prices en streaming."""
    (
        estaciones,
        estaciones_leidas,
        sin_ubicacion,
        coordenadas_fuera,
        estaciones_duplicadas,
    ) = leer_estaciones_streaming(
        ruta_places,
        lat_min=lat_min,
        lat_max=lat_max,
        lon_min=lon_min,
        lon_max=lon_max,
        radio_km=radio_km,
    )

    precios_por_clave: dict[tuple[str, str], float] = {}
    precios_leidos = 0
    sin_estacion = 0
    precio_fuera_rango = 0
    tipo_desconocido = 0
    precios_duplicados = 0
    ids_sin_catalogo: set[str] = set()

    with _abrir_xml_streaming(ruta_prices) as flujo:
        raiz: ET.Element | None = None
        for evento, elem in ET.iterparse(flujo, events=("start", "end")):
            if evento == "start" and raiz is None:
                raiz = elem
                continue
            if evento == "end" and elem.tag == "place":
                place_id = (elem.attrib.get("place_id") or "").strip()
                tiene_estacion = place_id in estaciones
                nodos_precio = elem.findall("gas_price")

                if not tiene_estacion and nodos_precio:
                    ids_sin_catalogo.add(place_id)

                for nodo_precio in nodos_precio:
                    precios_leidos += 1
                    if not tiene_estacion:
                        sin_estacion += 1
                        continue

                    tipo = (nodo_precio.attrib.get("type") or "").strip().lower()
                    if tipo not in TIPOS_VALIDOS:
                        tipo_desconocido += 1
                        continue

                    valor = _parsear_float(nodo_precio.text)
                    if valor is None or not (precio_min <= valor <= precio_max):
                        precio_fuera_rango += 1
                        continue

                    clave = (place_id, tipo)
                    if clave in precios_por_clave:
                        precios_duplicados += 1
                    precios_por_clave[clave] = round(valor, 4)

                elem.clear()
                if raiz is not None:
                    raiz.clear()

    precios_validos = [
        PrecioValido(place_id=pid, tipo=tipo, precio=precio)
        for (pid, tipo), precio in sorted(precios_por_clave.items())
    ]

    # Agrupación por ciudad y a nivel nacional
    valores_por_grupo: dict[tuple[str, str], list[float]] = defaultdict(list)
    valores_nacionales: dict[str, list[float]] = defaultdict(list)

    for registro in precios_validos:
        ciudad = estaciones[registro.place_id].ciudad
        valores_por_grupo[(ciudad, registro.tipo)].append(registro.precio)
        valores_nacionales[registro.tipo].append(registro.precio)

    resumenes: list[ResumenGrupo] = []
    for tipo, valores in valores_nacionales.items():
        resumenes.append(calcular_resumen(fecha, NACIONAL, tipo, valores))

    for (ciudad, tipo), valores in valores_por_grupo.items():
        resumenes.append(calcular_resumen(fecha, ciudad, tipo, valores))

    resumenes.sort(key=lambda r: (_clave_orden_ciudad(r.ciudad), _clave_orden_tipo(r.tipo)))

    calidad = CalidadDiaria(
        fecha=fecha,
        estaciones_leidas=estaciones_leidas,
        estaciones_validas=len(estaciones),
        precios_leidos=precios_leidos,
        precios_validos=len(precios_validos),
        sin_ubicacion=sin_ubicacion,
        coordenadas_fuera=coordenadas_fuera,
        sin_estacion=sin_estacion,
        precio_fuera_rango=precio_fuera_rango,
        tipo_desconocido=tipo_desconocido,
        estaciones_sin_catalogo=len(ids_sin_catalogo),
        estaciones_duplicadas=estaciones_duplicadas,
        precios_duplicados=precios_duplicados,
    )

    return ResultadoTransformacion(
        fecha=fecha,
        estaciones=estaciones,
        precios=precios_validos,
        resumenes=resumenes,
        calidad=calidad,
        precio_min=precio_min,
        precio_max=precio_max,
    )
