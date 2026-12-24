# SPDX-FileCopyrightText: 2026 Genaro Aurelio Antonio Pacheco (Gaap72)
# SPDX-License-Identifier: MIT
# https://github.com/Gaap72/gasolina-mx · gaap72-fp-df4968c30e
"""Pruebas de generación del tablero HTML/JSON/CSV, escapado XSS y CLI."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path

import pytest

from gasolina.cargar import actualizar_historico_csv
from gasolina.ciudades import NACIONAL, RESTO_DEL_PAIS
from gasolina.cli import ejecutar_pipeline
from gasolina.cli import main as cli_main
from gasolina.tablero import (
    PALETA_MAPA,
    TZ_MERIDA,
    _calcular_cambios_nacionales,
    _calcular_tramos_mapa,
    _construir_lista_extremos_html,
    _generar_svg_historico,
    _generar_svg_mapa,
    _json_seguro_en_html,
    generar_tablero,
)
from gasolina.transformar import (
    Estacion,
    PrecioValido,
    calcular_resumen,
    transformar_archivos,
)

RUTA_DATOS = Path(__file__).parent / "datos"
PLACES = RUTA_DATOS / "places_muestra.xml"
PRICES = RUTA_DATOS / "prices_muestra.xml"


class _RecolectorRecursos(HTMLParser):
    """Reúne las URL que el navegador cargaría solo (los enlaces <a> no cuentan)."""

    def __init__(self) -> None:
        super().__init__()
        self.recursos: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for nombre, valor in attrs:
            carga_sola = nombre in {"src", "srcset", "data", "poster", "xlink:href"} or (
                nombre == "href" and tag != "a"
            )
            # Un recurso incrustado (data:) no sale de la página: no cuenta como externo.
            if carga_sola and not (valor or "").startswith("data:"):
                self.recursos.append(f"{tag}: {valor}")


def test_tablero_no_publica_nombres_ni_carga_recursos_externos(tmp_path: Path) -> None:
    places_xml = """<?xml version="1.0" encoding="utf-8"?>
<places>
  <place place_id="1">
    <name>&lt;script&gt;alert("xss")&lt;/script&gt; &lt;/script&gt;&lt;img src=x onerror=alert(1)&gt;</name>
    <cre_id>PL/XSS/1</cre_id>
    <location><x>-89.624</x><y>20.967</y></location>
  </place>
</places>
"""
    prices_xml = """<?xml version="1.0" encoding="utf-8"?>
<places>
  <place place_id="1">
    <gas_price type="regular">23.99</gas_price>
    <gas_price type="premium">26.49</gas_price>
    <gas_price type="diesel">25.99</gas_price>
  </place>
</places>
"""
    ruta_places = tmp_path / "places.xml"
    ruta_prices = tmp_path / "prices.xml"
    ruta_places.write_text(places_xml, encoding="utf-8")
    ruta_prices.write_text(prices_xml, encoding="utf-8")

    res = transformar_archivos(ruta_places, ruta_prices, "2026-05-01")
    historico = actualizar_historico_csv(res.resumenes, "2026-05-01", tmp_path / "resumen.csv")
    ruta_html, ruta_json, ruta_csv = generar_tablero(
        res,
        historico,
        tmp_path / "sitio",
        actualizado_utc=datetime(2026, 5, 1, 13, 0, tzinfo=UTC),
        modo_demo=False,
    )

    contenido = ruta_html.read_text(encoding="utf-8")
    assert ruta_json.exists() and ruta_csv.exists()

    # El nombre de la fuente (aquí, malicioso) no llega a ningún archivo publicado
    for ruta in (ruta_html, ruta_json, ruta_csv):
        assert "onerror" not in ruta.read_text(encoding="utf-8")
        assert "xss" not in ruta.read_text(encoding="utf-8").lower()

    # Sin recursos externos: ni etiquetas que carguen archivos ni CSS remoto
    recolector = _RecolectorRecursos()
    recolector.feed(contenido)
    assert recolector.recursos == []
    assert "@import" not in contenido
    assert "url(" not in contenido

    # Metadatos obligatorios: hora UTC, hora Mérida, aviso no oficial
    assert "2026-05-01 13:00 UTC" in contenido
    assert "2026-05-01 07:00 UTC−6" in contenido
    assert "Datos de la CRE; este sitio no es oficial." in contenido


def test_tablero_con_un_dia_y_con_varios_dias_de_historico(tmp_path: Path) -> None:
    res = transformar_archivos(
        RUTA_DATOS / "places_muestra.xml",
        RUTA_DATOS / "prices_muestra.xml",
        "2026-05-31",
    )

    # Caso 1: un solo día en el histórico
    hist_1 = actualizar_historico_csv(res.resumenes, "2026-05-31", tmp_path / "h1.csv")
    html_1, json_1, _ = generar_tablero(
        res,
        hist_1,
        tmp_path / "sitio_1",
        actualizado_utc=datetime(2026, 5, 31, 13, 0, tzinfo=UTC),
        modo_demo=True,
    )
    txt_1 = html_1.read_text(encoding="utf-8")
    datos_1 = json.loads(json_1.read_text(encoding="utf-8"))

    assert 'class="aviso-demo"' in txt_1
    assert "con una muestra de 300 estaciones" in txt_1
    assert "Actualmente hay un único día en el histórico" in txt_1
    assert datos_1["nacional"]["regular"]["cambio_1d"] is None
    assert datos_1["nacional"]["regular"]["cambio_30d"] is None

    # Caso 2: histórico con 30 días y día previo -> calcula ambos cambios y dibuja polyline
    hist_multi = [
        {
            "fecha": "2026-05-01",
            "ciudad": NACIONAL,
            "tipo": "regular",
            "estaciones": "250",
            "p25": "22.5000",
            "mediana": "23.0000",
            "p75": "24.0000",
            "promedio": "23.1000",
        },
        {
            "fecha": "2026-05-30",
            "ciudad": NACIONAL,
            "tipo": "regular",
            "estaciones": "250",
            "p25": "23.0000",
            "mediana": "23.5000",
            "p75": "24.2000",
            "promedio": "23.6000",
        },
    ] + hist_1

    html_m, json_m, _ = generar_tablero(
        res,
        hist_multi,
        tmp_path / "sitio_multi",
        actualizado_utc=datetime(2026, 5, 31, 13, 0, tzinfo=UTC),
        modo_demo=False,
    )
    txt_m = html_m.read_text(encoding="utf-8")
    datos_m = json.loads(json_m.read_text(encoding="utf-8"))

    med_actual = datos_m["nacional"]["regular"]["mediana"]
    assert datos_m["nacional"]["regular"]["cambio_1d"] == round(med_actual - 23.5, 4)
    assert datos_m["nacional"]["regular"]["cambio_30d"] == round(med_actual - 23.0, 4)
    assert "<polyline" in txt_m
    assert 'class="aviso-demo"' not in txt_m


def test_cli_ejecutar_local_y_demo(tmp_path: Path) -> None:
    salida_ej = tmp_path / "sitio_ej"
    ruta_hist = tmp_path / "hist.csv"
    ruta_bd = tmp_path / "local.db"

    codigo = cli_main(
        [
            "ejecutar",
            "--fecha",
            "2026-05-15",
            "--places",
            str(RUTA_DATOS / "places_muestra.xml"),
            "--prices",
            str(RUTA_DATOS / "prices_muestra.xml"),
            "--historico",
            str(ruta_hist),
            "--bd",
            str(ruta_bd),
            "--salida",
            str(salida_ej),
        ]
    )
    assert codigo == 0
    assert (salida_ej / "index.html").exists()
    assert (salida_ej / "resumen.json").exists()
    assert (salida_ej / "historico.csv").exists()
    assert ruta_bd.exists()
    assert ruta_hist.exists()

    salida_demo = tmp_path / "docs_demo"
    codigo_demo = cli_main(["demo", "--fecha", "2026-05-15", "--salida", str(salida_demo)])
    assert codigo_demo == 0
    assert "con una muestra de 300 estaciones" in (salida_demo / "index.html").read_text(
        encoding="utf-8"
    )


def test_cli_rechaza_parametros_incompletos_o_archivos_inexistentes(tmp_path: Path) -> None:
    # Solo --places sin --prices
    assert cli_main(["ejecutar", "--places", str(RUTA_DATOS / "places_muestra.xml")]) == 2

    # Archivo inexistente
    assert (
        cli_main(
            [
                "ejecutar",
                "--places",
                str(tmp_path / "no_existe_places.xml"),
                "--prices",
                str(RUTA_DATOS / "prices_muestra.xml"),
            ]
        )
        == 1
    )


def test_json_embebido_no_puede_cerrar_el_script() -> None:
    malicioso = {"ciudad": "</script><img src=x onerror=alert(1)>&"}
    seguro = _json_seguro_en_html(malicioso)
    assert not set("<>&") & set(seguro)
    assert json.loads(seguro) == malicioso


def _fila_nacional(fecha: str, mediana: float) -> dict[str, str]:
    return {"fecha": fecha, "ciudad": NACIONAL, "tipo": "regular", "mediana": str(mediana)}


@pytest.mark.parametrize(
    ("dias", "hay_1d", "hay_30d"),
    [
        (1, True, False),
        (2, False, False),
        (24, False, False),
        (25, False, True),
        (35, False, True),
        (36, False, False),
        (350, False, False),
    ],
)
def test_cambios_solo_con_fechas_comparables(dias: int, hay_1d: bool, hay_30d: bool) -> None:
    hoy = date(2026, 5, 31)
    previa = (hoy - timedelta(days=dias)).isoformat()
    nacional = {"regular": calcular_resumen(hoy.isoformat(), NACIONAL, "regular", [24.0])}

    cambio = _calcular_cambios_nacionales(
        hoy.isoformat(), nacional, [_fila_nacional(previa, 23.0)]
    )["regular"]

    assert cambio["cambio_1d"] == (1.0 if hay_1d else None)
    assert cambio["cambio_30d"] == (1.0 if hay_30d else None)


def test_leyenda_del_mapa_sin_tramos_repetidos_ni_vacios() -> None:
    # Muchos precios iguales: varios percentiles coinciden
    precios = sorted([22.5] * 2 + [23.99] * 30 + [24.5] * 5)
    cortes, colores, leyenda = _calcular_tramos_mapa(precios)
    etiquetas = [etiqueta for _, etiqueta, _ in leyenda]

    assert len(cortes) == len(set(cortes))
    assert len(colores) == len(leyenda) == len(cortes) + 1
    assert len(etiquetas) == len(set(etiquetas))
    assert "$23.99 – $23.99" not in etiquetas

    # Con un único precio hay un único tramo
    assert _calcular_tramos_mapa([23.99] * 10)[2] == [(PALETA_MAPA[2], "$23.99", None)]


def test_paleta_del_mapa_tiene_luminosidad_creciente() -> None:
    def luminancia(color: str) -> float:
        canales = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in canales)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    valores = [luminancia(c) for c in PALETA_MAPA]
    assert valores == sorted(set(valores))


def test_eje_x_del_historico_es_proporcional_a_las_fechas() -> None:
    serie = [
        {"fecha": f, "regular": 23.0, "premium": None, "diesel": None}
        for f in ("2026-05-01", "2026-05-02", "2026-05-11")
    ]
    x = [float(v) for v in re.findall(r'<circle cx="([\d.]+)"', _generar_svg_historico(serie))]
    assert len(x) == 3
    assert (x[1] - x[0]) / (x[2] - x[0]) == pytest.approx(0.1, abs=0.001)


def test_ranking_exige_un_minimo_de_estaciones() -> None:
    def ciudad(nombre: str, estaciones: int) -> dict[str, object]:
        return {"ciudad": nombre, "estado": "", "mediana": 20.0, "estaciones": estaciones}

    lista = _construir_lista_extremos_html(
        [ciudad("Colima", 4), ciudad("Mérida", 5), ciudad(RESTO_DEL_PAIS, 90)], mas_caras=False
    )
    assert "Mérida" in lista
    assert "Colima" not in lista
    assert RESTO_DEL_PAIS not in lista


def test_mapa_con_15000_estaciones_es_ligero() -> None:
    res = transformar_archivos(PLACES, PRICES, "2026-05-01")
    res.estaciones = {
        str(i): Estacion(str(i), "PL/0", 20.0 + i / 5000, -100.0 - i / 5000, "Mérida", "Yucatán", 1.0)
        for i in range(15_000)
    }
    res.precios = [
        PrecioValido(str(i), tipo, 23.0 + i % 7)
        for i in range(15_000)
        for tipo in ("regular", "premium", "diesel")
    ]
    svg, _, _ = _generar_svg_mapa(res)
    assert svg.count("<circle") == 15_000
    assert len(svg.encode("utf-8")) < 1_500_000


def test_textos_traducibles_existen_en_ambos_idiomas(tmp_path: Path) -> None:
    assert cli_main(["demo", "--salida", str(tmp_path)]) == 0
    contenido = (tmp_path / "index.html").read_text(encoding="utf-8")
    bloque_es, bloque_en = contenido.split("const traducciones = {")[1].split("        en: {")
    bloque_en = bloque_en.split("let idioma")[0]
    claves_es = set(re.findall(r"^ {10}(\w+):", bloque_es, re.MULTILINE))
    claves_en = set(re.findall(r"^ {10}(\w+):", bloque_en, re.MULTILINE))
    usadas = set(re.findall(r'data-i18n(?:-aria|-tpl)?="(\w+)"', contenido))

    assert claves_es == claves_en
    assert usadas and usadas <= claves_es


def test_tablero_muestra_el_rango_de_precios_usado(tmp_path: Path) -> None:
    opciones = ["--places", str(PLACES), "--prices", str(PRICES), "--salida", str(tmp_path / "s")]
    opciones += ["--historico", str(tmp_path / "h.csv"), "--bd", str(tmp_path / "b.db")]
    assert cli_main(["ejecutar", *opciones, "--precio-min", "10", "--precio-max", "90"]) == 0
    contenido = (tmp_path / "s" / "index.html").read_text(encoding="utf-8")
    assert "10–90 MXN/l" in contenido
    assert "15–40 MXN/l" not in contenido


def test_cli_rechaza_limites_de_precio_invalidos() -> None:
    locales = ["ejecutar", "--places", str(PLACES), "--prices", str(PRICES)]
    for minimo, maximo in (("40", "15"), ("20", "20"), ("-1", "40"), ("nan", "40")):
        assert cli_main([*locales, f"--precio-min={minimo}", f"--precio-max={maximo}"]) == 2


def _opciones_pipeline(carpeta: Path) -> dict[str, Path]:
    return {
        "ruta_historico": carpeta / "h.csv",
        "ruta_bd": carpeta / "b.db",
        "directorio_crudos": carpeta / "crudos",
        "directorio_salida": carpeta / "sitio",
    }


@pytest.mark.parametrize(
    "precios",
    ["", '<gas_price type="regular">23</gas_price><gas_price type="premium">26</gas_price>'],
    ids=["sin precios", "sin diésel"],
)
def test_si_falta_un_combustible_no_se_toca_nada(tmp_path: Path, precios: str) -> None:
    ruta_prices = tmp_path / "prices.xml"
    place_id = re.search(r'place_id="(\w+)"', PLACES.read_text(encoding="utf-8-sig")).group(1)
    ruta_prices.write_text(
        f'<places><place place_id="{place_id}">{precios}</place></places>', encoding="utf-8"
    )
    opciones = _opciones_pipeline(tmp_path)
    opciones["ruta_historico"].write_text("histórico previo", encoding="utf-8")

    codigo = ejecutar_pipeline(
        fecha="2026-05-01", ruta_places=PLACES, ruta_prices=ruta_prices, **opciones
    )

    assert codigo == 1
    assert opciones["ruta_historico"].read_text(encoding="utf-8") == "histórico previo"
    assert not opciones["ruta_bd"].exists()
    assert not opciones["directorio_salida"].exists()


def test_descarga_con_pocos_datos_falla_sin_publicar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("gasolina.cli.extraer_dia", lambda *_a, **_k: (PLACES, PRICES))
    opciones = _opciones_pipeline(tmp_path)
    descarga = {
        "fecha": datetime.now(TZ_MERIDA).date().isoformat(),
        "ruta_places": None,
        "ruta_prices": None,
        **opciones,
    }

    # Las 300 estaciones de la muestra no alcanzan el mínimo de una descarga real
    assert ejecutar_pipeline(**descarga) == 1
    assert not opciones["ruta_historico"].exists()
    assert not opciones["directorio_salida"].exists()

    assert (
        ejecutar_pipeline(**descarga, min_estaciones_descarga=300, min_precios_descarga=700) == 0
    )
    assert opciones["ruta_historico"].exists()


def test_descarga_rechaza_una_fecha_distinta_de_hoy(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_descargar(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("no debe descargar")

    monkeypatch.setattr("gasolina.cli.extraer_dia", no_descargar)
    assert cli_main(["ejecutar", "--fecha", "2020-01-01"]) == 2
