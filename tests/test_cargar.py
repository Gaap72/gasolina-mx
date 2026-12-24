# SPDX-FileCopyrightText: 2026 Genaro Aurelio Antonio Pacheco (Gaap72)
# SPDX-License-Identifier: MIT
# https://github.com/Gaap72/gasolina-mx · gaap72-fp-df4968c30e
"""Pruebas de carga idempotente en SQLite e histórico compacto en CSV."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from gasolina.cargar import (
    actualizar_historico_csv,
    cargar_sqlite,
    leer_historico_csv,
)
from gasolina.ciudades import NACIONAL
from gasolina.transformar import transformar_archivos

RUTA_DATOS = Path(__file__).parent / "datos"


def test_cargar_sqlite_es_idempotente_y_crea_indices(tmp_path: Path) -> None:
    ruta_bd = tmp_path / "gasolina.db"
    res1 = transformar_archivos(
        RUTA_DATOS / "places_muestra.xml",
        RUTA_DATOS / "prices_muestra.xml",
        "2026-05-01",
    )

    cargar_sqlite(res1, ruta_bd)
    # Cargar exactamente la misma fecha de nuevo no debe duplicar registros
    cargar_sqlite(res1, ruta_bd)

    conn = sqlite3.connect(ruta_bd)
    try:
        n_est = conn.execute("SELECT COUNT(*) FROM estaciones").fetchone()[0]
        n_pre = conn.execute("SELECT COUNT(*) FROM precios_diarios").fetchone()[0]
        n_res = conn.execute("SELECT COUNT(*) FROM resumen_diario").fetchone()[0]
        n_cal = conn.execute("SELECT COUNT(*) FROM calidad_diaria").fetchone()[0]

        assert n_est == res1.calidad.estaciones_validas
        assert n_pre == res1.calidad.precios_validos
        assert n_res == len(res1.resumenes)
        assert n_cal == 1

        # Verificar que los índices se crearon
        indices = {
            fila[0]
            for fila in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        }
        assert "idx_estaciones_ciudad" in indices
        assert "idx_precios_diarios_fecha_tipo" in indices

        # El nombre de la estación puede ser el de una persona física: no se guarda
        columnas = {fila[1] for fila in conn.execute("PRAGMA table_info(estaciones)")}
        assert "nombre" not in columnas
        assert "cre_id" in columnas
    finally:
        conn.close()

    # Cargar una segunda fecha acumula días sin alterar el primero
    res2 = transformar_archivos(
        RUTA_DATOS / "places_muestra.xml",
        RUTA_DATOS / "prices_muestra.xml",
        "2026-05-02",
    )
    cargar_sqlite(res2, ruta_bd)

    conn = sqlite3.connect(ruta_bd)
    try:
        fechas = [
            fila[0]
            for fila in conn.execute("SELECT fecha FROM calidad_diaria ORDER BY fecha").fetchall()
        ]
        assert fechas == ["2026-05-01", "2026-05-02"]
    finally:
        conn.close()


def test_historico_csv_reemplaza_fecha_sin_duplicar(tmp_path: Path) -> None:
    ruta_csv = tmp_path / "historico" / "resumen.csv"
    res1 = transformar_archivos(
        RUTA_DATOS / "places_muestra.xml",
        RUTA_DATOS / "prices_muestra.xml",
        "2026-05-01",
    )
    res2 = transformar_archivos(
        RUTA_DATOS / "places_muestra.xml",
        RUTA_DATOS / "prices_muestra.xml",
        "2026-05-02",
    )

    actualizar_historico_csv(res1.resumenes, "2026-05-01", ruta_csv)
    filas_1 = leer_historico_csv(ruta_csv)

    # Re-ejecutar la misma fecha no duplica filas
    actualizar_historico_csv(res1.resumenes, "2026-05-01", ruta_csv)
    filas_1_rep = leer_historico_csv(ruta_csv)
    assert len(filas_1_rep) == len(filas_1)

    # Agregar el día 2 suma sus filas manteniendo orden por fecha
    actualizar_historico_csv(res2.resumenes, "2026-05-02", ruta_csv)
    filas_2 = leer_historico_csv(ruta_csv)
    assert len(filas_2) == len(filas_1) + len(res2.resumenes)

    claves = [(f["fecha"], f["ciudad"], f["tipo"]) for f in filas_2]
    assert len(claves) == len(set(claves))
    assert filas_2[0]["fecha"] == "2026-05-01"
    assert filas_2[0]["ciudad"] == NACIONAL
