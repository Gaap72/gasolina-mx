# SPDX-FileCopyrightText: 2026 Genaro Aurelio Antonio Pacheco (Gaap72)
# SPDX-License-Identifier: MIT
# https://github.com/Gaap72/gasolina-mx · gaap72-fp-df4968c30e
"""Interfaz de línea de comandos para ejecutar el pipeline ETL o generar la demo."""

from __future__ import annotations

import argparse
import math
import sys
import tempfile
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path

from gasolina.cargar import actualizar_historico_csv, cargar_sqlite
from gasolina.ciudades import NACIONAL
from gasolina.extraer import ErrorExtraccion, extraer_dia
from gasolina.tablero import TZ_MERIDA, generar_tablero
from gasolina.transformar import (
    PRECIO_MAX_DEFECTO,
    PRECIO_MIN_DEFECTO,
    TIPOS_VALIDOS,
    transformar_archivos,
)

MIN_ESTACIONES_DESCARGA = 5000
MIN_PRECIOS_DESCARGA = 5000


def _validar_fecha(texto: str) -> str:
    """Valida que la fecha tenga formato ISO AAAA-MM-DD."""
    try:
        return date.fromisoformat(texto).isoformat()
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Fecha inválida '{texto}'. Usa el formato AAAA-MM-DD."
        ) from exc


def _fecha_hoy_merida() -> str:
    return datetime.now(TZ_MERIDA).date().isoformat()


def _localizar_muestra() -> tuple[Path, Path]:
    """Localiza los archivos XML reales de muestra en tests/datos/."""
    candidatos = [
        Path.cwd() / "tests" / "datos",
        Path(__file__).resolve().parent.parent / "tests" / "datos",
    ]
    for carpeta in candidatos:
        places = carpeta / "places_muestra.xml"
        prices = carpeta / "prices_muestra.xml"
        if places.exists() and prices.exists():
            return places, prices
    raise FileNotFoundError(
        "No se encontró la muestra en tests/datos/ (places_muestra.xml y prices_muestra.xml)."
    )


def ejecutar_pipeline(
    *,
    fecha: str,
    ruta_places: Path | None,
    ruta_prices: Path | None,
    ruta_historico: Path,
    ruta_bd: Path,
    directorio_crudos: Path,
    directorio_salida: Path,
    precio_min: float = PRECIO_MIN_DEFECTO,
    precio_max: float = PRECIO_MAX_DEFECTO,
    modo_demo: bool = False,
    min_estaciones_descarga: int = MIN_ESTACIONES_DESCARGA,
    min_precios_descarga: int = MIN_PRECIOS_DESCARGA,
) -> int:
    """Ejecuta el flujo completo extraer -> transformar -> cargar -> publicar."""
    if (
        not math.isfinite(precio_min)
        or not math.isfinite(precio_max)
        or precio_min <= 0
        or precio_max <= 0
        or precio_min >= precio_max
    ):
        print(
            f"Error: rango de precios inválido (--precio-min {precio_min}, "
            f"--precio-max {precio_max}). Ambos deben ser positivos y cumplir min < max.",
            file=sys.stderr,
        )
        return 2

    if (ruta_places is None) != (ruta_prices is None):
        print(
            "Error: debes indicar tanto --places como --prices, o ninguno de los dos.",
            file=sys.stderr,
        )
        return 2

    es_descarga_real = ruta_places is None and ruta_prices is None
    if es_descarga_real:
        hoy = _fecha_hoy_merida()
        if fecha != hoy:
            print(
                f"Error: --fecha ({fecha}) no puede diferir de hoy ({hoy}) al descargar "
                "datos en vivo; proporciona --places y --prices para procesar otra fecha.",
                file=sys.stderr,
            )
            return 2
        try:
            places_efectivo, prices_efectivo = extraer_dia(
                fecha,
                directorio_crudos=directorio_crudos,
            )
        except ErrorExtraccion as exc:
            print(f"Error de extracción: {exc}", file=sys.stderr)
            return 1
    else:
        assert ruta_places is not None and ruta_prices is not None
        places_efectivo, prices_efectivo = ruta_places, ruta_prices
        if not places_efectivo.exists():
            print(f"Error: no existe el archivo de estaciones: {places_efectivo}", file=sys.stderr)
            return 1
        if not prices_efectivo.exists():
            print(f"Error: no existe el archivo de precios: {prices_efectivo}", file=sys.stderr)
            return 1

    resultado = transformar_archivos(
        places_efectivo,
        prices_efectivo,
        fecha,
        precio_min=precio_min,
        precio_max=precio_max,
    )

    tipos_nacionales = {r.tipo for r in resultado.resumenes if r.ciudad == NACIONAL}
    faltantes = [t for t in TIPOS_VALIDOS if t not in tipos_nacionales]
    if faltantes:
        print(
            "Error de integridad: faltan precios nacionales válidos para: "
            f"{', '.join(faltantes)}. No se actualizó el histórico ni el tablero.",
            file=sys.stderr,
        )
        return 1

    c = resultado.calidad
    if es_descarga_real and (
        c.estaciones_validas < min_estaciones_descarga or c.precios_validos < min_precios_descarga
    ):
        print(
            f"Error de integridad: la descarga devolvió muy pocos datos válidos "
            f"({c.estaciones_validas} estaciones, {c.precios_validos} precios; mínimo esperado "
            f"{min_estaciones_descarga} estaciones y {min_precios_descarga} precios). "
            "No se actualizó el histórico ni el tablero.",
            file=sys.stderr,
        )
        return 1

    cargar_sqlite(resultado, ruta_bd)
    historico = actualizar_historico_csv(resultado.resumenes, fecha, ruta_historico)
    ruta_html, ruta_json, ruta_csv = generar_tablero(
        resultado,
        historico,
        directorio_salida,
        actualizado_utc=datetime.now(UTC),
        modo_demo=modo_demo,
    )

    print(
        f"ETL completado ({fecha}): {c.estaciones_validas}/{c.estaciones_leidas} estaciones "
        f"válidas, {c.precios_validos}/{c.precios_leidos} precios válidos."
    )
    print(f"Tablero generado en: {ruta_html}, {ruta_json}, {ruta_csv}")
    return 0


def construir_parser() -> argparse.ArgumentParser:
    """Construye el parser CLI de gasolina-mx."""
    parser = argparse.ArgumentParser(
        prog="python -m gasolina",
        description="Pipeline ETL de precios de gasolina en México con datos abiertos de la CRE.",
    )
    subparsers = parser.add_subparsers(dest="comando", required=True)

    p_ej = subparsers.add_parser(
        "ejecutar",
        help="Ejecuta el pipeline ETL completo (descarga CRE o archivos locales).",
    )
    p_ej.add_argument(
        "--fecha",
        type=_validar_fecha,
        default=None,
        help="Fecha del corte en formato AAAA-MM-DD (por defecto, hoy en hora de Mérida).",
    )
    p_ej.add_argument(
        "--places",
        type=Path,
        default=None,
        help="Ruta local a places.xml (o .xml.gz). Si se omite, descarga de la CRE.",
    )
    p_ej.add_argument(
        "--prices",
        type=Path,
        default=None,
        help="Ruta local a prices.xml (o .xml.gz). Si se omite, descarga de la CRE.",
    )
    p_ej.add_argument(
        "--historico",
        type=Path,
        default=Path("historico/resumen.csv"),
        help="Ruta del archivo CSV histórico (por defecto: historico/resumen.csv).",
    )
    p_ej.add_argument(
        "--bd",
        type=Path,
        default=Path("datos/gasolina.db"),
        help="Ruta de la base SQLite del día (por defecto: datos/gasolina.db).",
    )
    p_ej.add_argument(
        "--crudos",
        type=Path,
        default=Path("datos/crudos"),
        help="Directorio para guardar los XML crudos comprimidos (por defecto: datos/crudos).",
    )
    p_ej.add_argument(
        "--salida",
        type=Path,
        default=Path("sitio"),
        help="Directorio donde escribir el tablero estático (por defecto: sitio/).",
    )
    p_ej.add_argument(
        "--precio-min",
        type=float,
        default=PRECIO_MIN_DEFECTO,
        help=f"Precio mínimo plausible en MXN/l (por defecto: {PRECIO_MIN_DEFECTO}).",
    )
    p_ej.add_argument(
        "--precio-max",
        type=float,
        default=PRECIO_MAX_DEFECTO,
        help=f"Precio máximo plausible en MXN/l (por defecto: {PRECIO_MAX_DEFECTO}).",
    )

    p_demo = subparsers.add_parser(
        "demo",
        help="Genera el tablero de demostración en docs/ usando la muestra de tests/datos/.",
    )
    p_demo.add_argument(
        "--fecha",
        type=_validar_fecha,
        default=None,
        help="Fecha de generación asignada al corte de demostración (por defecto, hoy en Mérida).",
    )
    p_demo.add_argument(
        "--salida",
        type=Path,
        default=Path("docs"),
        help="Directorio de salida para la demostración (por defecto: docs/).",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada principal de la CLI."""
    parser = construir_parser()
    args = parser.parse_args(argv)
    fecha = args.fecha or _fecha_hoy_merida()

    if args.comando == "ejecutar":
        return ejecutar_pipeline(
            fecha=fecha,
            ruta_places=args.places,
            ruta_prices=args.prices,
            ruta_historico=args.historico,
            ruta_bd=args.bd,
            directorio_crudos=args.crudos,
            directorio_salida=args.salida,
            precio_min=args.precio_min,
            precio_max=args.precio_max,
            modo_demo=False,
        )

    if args.comando == "demo":
        try:
            ruta_places, ruta_prices = _localizar_muestra()
        except FileNotFoundError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        with tempfile.TemporaryDirectory(prefix="gasolina_demo_") as tmp:
            carpeta_tmp = Path(tmp)
            return ejecutar_pipeline(
                fecha=fecha,
                ruta_places=ruta_places,
                ruta_prices=ruta_prices,
                ruta_historico=carpeta_tmp / "resumen.csv",
                ruta_bd=carpeta_tmp / "demo.db",
                directorio_crudos=carpeta_tmp / "crudos",
                directorio_salida=args.salida,
                modo_demo=True,
            )

    return 2
