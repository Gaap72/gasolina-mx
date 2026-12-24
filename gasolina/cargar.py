# SPDX-FileCopyrightText: 2026 Genaro Aurelio Antonio Pacheco (Gaap72)
# SPDX-License-Identifier: MIT
# https://github.com/Gaap72/gasolina-mx · gaap72-fp-df4968c30e
"""Carga idempotente en SQLite y mantenimiento del histórico compacto en CSV."""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

from gasolina.ciudades import NACIONAL, RESTO_DEL_PAIS
from gasolina.transformar import TIPOS_VALIDOS, ResultadoTransformacion, ResumenGrupo

COLUMNAS_HISTORICO: tuple[str, ...] = (
    "fecha",
    "ciudad",
    "tipo",
    "estaciones",
    "p25",
    "mediana",
    "p75",
    "promedio",
)

ESQUEMA_SQL = """
CREATE TABLE IF NOT EXISTS estaciones (
    place_id TEXT PRIMARY KEY,
    cre_id TEXT NOT NULL,
    latitud REAL NOT NULL,
    longitud REAL NOT NULL,
    ciudad TEXT NOT NULL,
    estado TEXT NOT NULL,
    distancia_km REAL
);

CREATE TABLE IF NOT EXISTS precios_diarios (
    fecha TEXT NOT NULL,
    place_id TEXT NOT NULL,
    tipo TEXT NOT NULL,
    precio REAL NOT NULL,
    PRIMARY KEY (fecha, place_id, tipo),
    FOREIGN KEY (place_id) REFERENCES estaciones(place_id)
);

CREATE TABLE IF NOT EXISTS resumen_diario (
    fecha TEXT NOT NULL,
    ciudad TEXT NOT NULL,
    tipo TEXT NOT NULL,
    estaciones INTEGER NOT NULL,
    minimo REAL NOT NULL,
    p25 REAL NOT NULL,
    mediana REAL NOT NULL,
    p75 REAL NOT NULL,
    maximo REAL NOT NULL,
    promedio REAL NOT NULL,
    PRIMARY KEY (fecha, ciudad, tipo)
);

CREATE TABLE IF NOT EXISTS calidad_diaria (
    fecha TEXT PRIMARY KEY,
    estaciones_leidas INTEGER NOT NULL,
    estaciones_validas INTEGER NOT NULL,
    precios_leidos INTEGER NOT NULL,
    precios_validos INTEGER NOT NULL,
    sin_ubicacion INTEGER NOT NULL,
    coordenadas_fuera INTEGER NOT NULL,
    sin_estacion INTEGER NOT NULL,
    precio_fuera_rango INTEGER NOT NULL,
    tipo_desconocido INTEGER NOT NULL,
    estaciones_sin_catalogo INTEGER NOT NULL,
    estaciones_duplicadas INTEGER NOT NULL DEFAULT 0,
    precios_duplicados INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_estaciones_ciudad
    ON estaciones (ciudad);
CREATE INDEX IF NOT EXISTS idx_precios_diarios_fecha_tipo
    ON precios_diarios (fecha, tipo);
"""


def inicializar_bd(conexion: sqlite3.Connection) -> None:
    """Crea el esquema y los índices en la base SQLite si no existen."""
    conexion.execute("PRAGMA foreign_keys = ON;")
    conexion.executescript(ESQUEMA_SQL)


def cargar_sqlite(resultado: ResultadoTransformacion, ruta_bd: Path) -> None:
    """Carga un día completo en SQLite de forma idempotente (reemplaza la fecha)."""
    ruta_bd.parent.mkdir(parents=True, exist_ok=True)
    conexion = sqlite3.connect(ruta_bd)
    try:
        inicializar_bd(conexion)
        with conexion:
            conexion.executemany(
                """
                INSERT INTO estaciones (
                    place_id, cre_id, latitud, longitud, ciudad, estado, distancia_km
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(place_id) DO UPDATE SET
                    cre_id = excluded.cre_id,
                    latitud = excluded.latitud,
                    longitud = excluded.longitud,
                    ciudad = excluded.ciudad,
                    estado = excluded.estado,
                    distancia_km = excluded.distancia_km
                """,
                [
                    (
                        est.place_id,
                        est.cre_id,
                        est.latitud,
                        est.longitud,
                        est.ciudad,
                        est.estado,
                        est.distancia_km,
                    )
                    for est in resultado.estaciones.values()
                ],
            )

            # Reemplazo idempotente de los datos de la fecha indicada
            conexion.execute("DELETE FROM precios_diarios WHERE fecha = ?", (resultado.fecha,))
            conexion.execute("DELETE FROM resumen_diario WHERE fecha = ?", (resultado.fecha,))
            conexion.execute("DELETE FROM calidad_diaria WHERE fecha = ?", (resultado.fecha,))

            conexion.executemany(
                """
                INSERT INTO precios_diarios (fecha, place_id, tipo, precio)
                VALUES (?, ?, ?, ?)
                """,
                [(resultado.fecha, p.place_id, p.tipo, p.precio) for p in resultado.precios],
            )

            conexion.executemany(
                """
                INSERT INTO resumen_diario (
                    fecha, ciudad, tipo, estaciones, minimo, p25, mediana, p75, maximo, promedio
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r.fecha,
                        r.ciudad,
                        r.tipo,
                        r.estaciones,
                        r.minimo,
                        r.p25,
                        r.mediana,
                        r.p75,
                        r.maximo,
                        r.promedio,
                    )
                    for r in resultado.resumenes
                ],
            )

            c = resultado.calidad
            conexion.execute(
                """
                INSERT INTO calidad_diaria (
                    fecha, estaciones_leidas, estaciones_validas,
                    precios_leidos, precios_validos,
                    sin_ubicacion, coordenadas_fuera, sin_estacion,
                    precio_fuera_rango, tipo_desconocido, estaciones_sin_catalogo,
                    estaciones_duplicadas, precios_duplicados
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    c.fecha,
                    c.estaciones_leidas,
                    c.estaciones_validas,
                    c.precios_leidos,
                    c.precios_validos,
                    c.sin_ubicacion,
                    c.coordenadas_fuera,
                    c.sin_estacion,
                    c.precio_fuera_rango,
                    c.tipo_desconocido,
                    c.estaciones_sin_catalogo,
                    c.estaciones_duplicadas,
                    c.precios_duplicados,
                ),
            )
    finally:
        conexion.close()


def _clave_orden_fila(fila: dict[str, str]) -> tuple[str, int, str, int]:
    ciudad = fila["ciudad"]
    if ciudad == NACIONAL:
        prio_ciudad = 0
    elif ciudad == RESTO_DEL_PAIS:
        prio_ciudad = 2
    else:
        prio_ciudad = 1
    tipo = fila["tipo"]
    prio_tipo = TIPOS_VALIDOS.index(tipo) if tipo in TIPOS_VALIDOS else len(TIPOS_VALIDOS)
    return (fila["fecha"], prio_ciudad, ciudad.casefold(), prio_tipo)


def leer_historico_csv(ruta_csv: Path) -> list[dict[str, str]]:
    """Lee el CSV histórico de resúmenes si existe."""
    if not ruta_csv.exists():
        return []
    with ruta_csv.open("r", encoding="utf-8", newline="") as archivo:
        lector = csv.DictReader(archivo)
        return [
            {col: (fila.get(col) or "").strip() for col in COLUMNAS_HISTORICO}
            for fila in lector
            if (fila.get("fecha") or "").strip()
        ]


def actualizar_historico_csv(
    resumenes: list[ResumenGrupo],
    fecha: str,
    ruta_csv: Path,
) -> list[dict[str, str]]:
    """Actualiza el CSV histórico reemplazando cualquier fila previa de ``fecha``."""
    existentes = [fila for fila in leer_historico_csv(ruta_csv) if fila["fecha"] != fecha]

    nuevas = [
        {
            "fecha": r.fecha,
            "ciudad": r.ciudad,
            "tipo": r.tipo,
            "estaciones": str(r.estaciones),
            "p25": f"{r.p25:.4f}",
            "mediana": f"{r.mediana:.4f}",
            "p75": f"{r.p75:.4f}",
            "promedio": f"{r.promedio:.4f}",
        }
        for r in resumenes
    ]

    todas = existentes + nuevas
    todas.sort(key=_clave_orden_fila)

    ruta_csv.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta_csv.with_suffix(ruta_csv.suffix + ".tmp")
    with temporal.open("w", encoding="utf-8", newline="") as archivo:
        escritor = csv.DictWriter(archivo, fieldnames=COLUMNAS_HISTORICO)
        escritor.writeheader()
        escritor.writerows(todas)
    temporal.replace(ruta_csv)

    return todas
