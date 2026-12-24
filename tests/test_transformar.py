# SPDX-FileCopyrightText: 2026 Genaro Aurelio Antonio Pacheco (Gaap72)
# SPDX-License-Identifier: MIT
# https://github.com/Gaap72/gasolina-mx · gaap72-fp-df4968c30e
"""Pruebas de transformación en streaming, descartes de calidad y estadísticas."""

from __future__ import annotations

import gzip
from pathlib import Path

import pytest

from gasolina.ciudades import NACIONAL, RESTO_DEL_PAIS
from gasolina.transformar import (
    BOM_UTF8,
    calcular_percentil,
    calcular_resumen,
    transformar_archivos,
)

RUTA_DATOS = Path(__file__).parent / "datos"


def test_percentiles_y_mediana_exactos() -> None:
    # Lista de 5 elementos: [20, 22, 24, 26, 28]
    r = calcular_resumen("2026-05-01", NACIONAL, "regular", [28.0, 20.0, 24.0, 26.0, 22.0])
    assert r.estaciones == 5
    assert r.minimo == 20.0
    assert r.p25 == 22.0
    assert r.mediana == 24.0
    assert r.p75 == 26.0
    assert r.maximo == 28.0
    assert r.promedio == 24.0

    # Lista par: [21, 23, 25, 29] -> p25=22.5, mediana=24.0, p75=26.0, prom=24.5
    r_par = calcular_resumen("2026-05-01", "Mérida", "regular", [29.0, 21.0, 25.0, 23.0])
    assert r_par.p25 == pytest.approx(22.5)
    assert r_par.mediana == pytest.approx(24.0)
    assert r_par.p75 == pytest.approx(26.0)
    assert r_par.promedio == pytest.approx(24.5)

    # Un solo elemento
    r_uno = calcular_resumen("2026-05-01", "Mérida", "diesel", [25.5])
    assert r_uno.minimo == r_uno.p25 == r_uno.mediana == r_uno.p75 == r_uno.maximo == 25.5

    with pytest.raises(ValueError):
        calcular_percentil([], 0.5)


def test_transformar_muestra_real_con_bom() -> None:
    ruta_places = RUTA_DATOS / "places_muestra.xml"
    ruta_prices = RUTA_DATOS / "prices_muestra.xml"
    assert ruta_places.read_bytes().startswith(BOM_UTF8)
    assert ruta_prices.read_bytes().startswith(BOM_UTF8)

    res = transformar_archivos(ruta_places, ruta_prices, "2026-05-01")
    cal = res.calidad

    assert cal.estaciones_leidas == 300
    assert cal.estaciones_validas == 300
    assert cal.sin_ubicacion == 0
    assert cal.coordenadas_fuera == 0

    # 5 estaciones en prices no existen en places (12 registros de precio)
    assert cal.estaciones_sin_catalogo == 5
    assert cal.sin_estacion == 12
    # 0.01 (regular) y 89.89 (premium)
    assert cal.precio_fuera_rango == 2
    assert cal.tipo_desconocido == 0
    assert cal.precios_leidos == 735
    assert cal.precios_validos == 735 - 12 - 2

    # Verificar que existen resúmenes nacionales para los tres combustibles
    tipos_nac = {r.tipo for r in res.resumenes if r.ciudad == NACIONAL}
    assert tipos_nac == {"regular", "premium", "diesel"}

    # Ningún precio fuera del rango [15, 40] debe colarse
    assert all(15.0 <= p.precio <= 40.0 for p in res.precios)


def test_descartes_por_cada_motivo_y_archivo_gzip(tmp_path: Path) -> None:
    places_xml = BOM_UTF8 + (
        b"""<?xml version="1.0" encoding="utf-8"?>
<places>
  <place place_id="1">
    <name>Estacion Merida</name>
    <cre_id>PL/1/EXP/ES/2020</cre_id>
    <location><x>-89.624</x><y>20.967</y></location>
  </place>
  <place place_id="2">
    <name>Estacion Rural</name>
    <cre_id>PL/2/EXP/ES/2020</cre_id>
    <location><x>-100.000</x><y>23.000</y></location>
  </place>
  <place place_id="3">
    <name>Sin Ubicacion</name>
    <cre_id>PL/3</cre_id>
  </place>
  <place place_id="4">
    <name>Coordenadas No Numericas</name>
    <cre_id>PL/4</cre_id>
    <location><x>abc</x><y>20.0</y></location>
  </place>
  <place place_id="5">
    <name>Fuera de Mexico</name>
    <cre_id>PL/5</cre_id>
    <location><x>-3.703</x><y>40.416</y></location>
  </place>
</places>
"""
    )

    prices_xml = BOM_UTF8 + (
        b"""<?xml version="1.0" encoding="utf-8"?>
<places>
  <place place_id="1">
    <gas_price type="regular">23.00</gas_price>
    <gas_price type="premium">0.01</gas_price>
    <gas_price type="diesel">89.89</gas_price>
    <gas_price type="gas_lp">18.50</gas_price>
  </place>
  <place place_id="2">
    <gas_price type="regular">25.00</gas_price>
    <gas_price type="premium">15.00</gas_price>
    <gas_price type="diesel">40.00</gas_price>
  </place>
  <place place_id="999">
    <gas_price type="regular">24.00</gas_price>
    <gas_price type="premium">26.00</gas_price>
  </place>
  <place place_id="5">
    <gas_price type="regular">24.00</gas_price>
  </place>
</places>
"""
    )

    ruta_places = tmp_path / "places.xml.gz"
    ruta_prices = tmp_path / "prices.xml.gz"
    with gzip.open(ruta_places, "wb") as f:
        f.write(places_xml)
    with gzip.open(ruta_prices, "wb") as f:
        f.write(prices_xml)

    res = transformar_archivos(ruta_places, ruta_prices, "2026-05-02")
    cal = res.calidad

    assert cal.estaciones_leidas == 5
    assert cal.estaciones_validas == 2
    assert cal.sin_ubicacion == 2
    assert cal.coordenadas_fuera == 1

    assert cal.precios_leidos == 10
    assert cal.precios_validos == 4
    # 2 de place_id=999 + 1 de place_id=5 (descartada por coords fuera)
    assert cal.sin_estacion == 3
    assert cal.estaciones_sin_catalogo == 2
    assert cal.precio_fuera_rango == 2
    assert cal.tipo_desconocido == 1

    assert res.estaciones["1"].ciudad == "Mérida"
    assert res.estaciones["2"].ciudad == RESTO_DEL_PAIS

    resumen_nac_reg = next(
        r for r in res.resumenes if r.ciudad == NACIONAL and r.tipo == "regular"
    )
    assert resumen_nac_reg.estaciones == 2
    assert resumen_nac_reg.mediana == 24.0
    assert resumen_nac_reg.minimo == 23.0
    assert resumen_nac_reg.maximo == 25.0


def test_cuenta_estaciones_y_precios_duplicados(tmp_path: Path) -> None:
    ruta_places = tmp_path / "places.xml"
    ruta_prices = tmp_path / "prices.xml"
    lugar = '<place place_id="1"><location><x>-89.624</x><y>20.967</y></location></place>'
    ruta_places.write_text(f"<places>{lugar}{lugar}</places>", encoding="utf-8")
    ruta_prices.write_text(
        '<places><place place_id="1"><gas_price type="regular">23.00</gas_price></place>'
        '<place place_id="1"><gas_price type="regular">24.00</gas_price></place></places>',
        encoding="utf-8",
    )

    res = transformar_archivos(ruta_places, ruta_prices, "2026-05-01")

    assert res.calidad.estaciones_leidas == 2
    assert res.calidad.estaciones_validas == 1
    assert res.calidad.estaciones_duplicadas == 1
    assert res.calidad.precios_duplicados == 1
    # Se conserva el último valor
    assert [p.precio for p in res.precios] == [24.0]
