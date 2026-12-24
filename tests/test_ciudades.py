# SPDX-FileCopyrightText: 2026 Genaro Aurelio Antonio Pacheco (Gaap72)
# SPDX-License-Identifier: MIT
# https://github.com/Gaap72/gasolina-mx · gaap72-fp-df4968c30e
"""Pruebas de cálculo haversine y asignación de ciudades."""

from __future__ import annotations

import math

import pytest

from gasolina.ciudades import (
    CIUDADES,
    RADIO_CIUDAD_KM,
    RESTO_DEL_PAIS,
    asignar_ciudad,
    distancia_haversine,
    estado_de_ciudad,
)


def test_catalogo_tiene_40_ciudades_unicas() -> None:
    assert len(CIUDADES) == 40
    nombres = [c.nombre for c in CIUDADES]
    assert len(set(nombres)) == 40
    assert estado_de_ciudad("Mérida") == "Yucatán"
    assert estado_de_ciudad("Ciudad inexistente") == ""


def test_haversine_distancias_conocidas() -> None:
    # Mismo punto
    assert distancia_haversine(20.967, -89.624, 20.967, -89.624) == pytest.approx(0.0, abs=1e-9)

    # 1 grado de latitud en un mismo meridiano ≈ 111.195 km
    d_grado = distancia_haversine(20.0, -99.0, 21.0, -99.0)
    assert d_grado == pytest.approx(111.195, abs=0.2)

    # CDMX a Guadalajara ≈ 460 km
    d_cdmx_gdl = distancia_haversine(19.433, -99.133, 20.677, -103.347)
    assert 455.0 <= d_cdmx_gdl <= 466.0

    # CDMX a Mérida ≈ 1005 km
    d_cdmx_mid = distancia_haversine(19.433, -99.133, 20.967, -89.624)
    assert 1000.0 <= d_cdmx_mid <= 1012.0


def test_asignar_ciudad_dentro_en_limite_y_fuera() -> None:
    # Centro exacto de Mérida
    ciudad, estado, dist = asignar_ciudad(20.967, -89.624)
    assert ciudad == "Mérida"
    assert estado == "Yucatán"
    assert dist == 0.0

    # Aproximadamente 14.9 km al norte de Mérida (dentro del límite de 15 km)
    delta_lat_14_9 = 14.9 / (math.pi * 6371.0088 / 180.0)
    ciudad_dentro, _, dist_dentro = asignar_ciudad(20.967 + delta_lat_14_9, -89.624)
    assert ciudad_dentro == "Mérida"
    assert dist_dentro is not None and dist_dentro <= RADIO_CIUDAD_KM

    # A un metro del límite por defecto, a cada lado
    grados_por_km = 180.0 / (math.pi * 6371.0088)
    assert asignar_ciudad(20.967 + 14.999 * grados_por_km, -89.624)[0] == "Mérida"
    assert asignar_ciudad(20.967 + 15.001 * grados_por_km, -89.624)[0] == RESTO_DEL_PAIS

    # El límite es inclusivo: vale con un radio igual a la distancia, no con uno menor
    lat_limite = 21.10
    dist_exacta = distancia_haversine(lat_limite, -89.624, 20.967, -89.624)
    ciudad_lim, _, _ = asignar_ciudad(lat_limite, -89.624, radio_km=dist_exacta)
    assert ciudad_lim == "Mérida"
    assert asignar_ciudad(lat_limite, -89.624, radio_km=dist_exacta - 1e-6)[0] == RESTO_DEL_PAIS

    # Apenas fuera del límite (> 15 km)
    delta_lat_15_2 = 15.2 / (math.pi * 6371.0088 / 180.0)
    ciudad_fuera, estado_fuera, dist_fuera = asignar_ciudad(20.967 + delta_lat_15_2, -89.624)
    assert ciudad_fuera == RESTO_DEL_PAIS
    assert estado_fuera == ""
    assert dist_fuera is None
