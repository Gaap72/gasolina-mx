# SPDX-FileCopyrightText: 2026 Genaro Aurelio Antonio Pacheco (Gaap72)
# SPDX-License-Identifier: MIT
# https://github.com/Gaap72/gasolina-mx · gaap72-fp-df4968c30e
"""Pruebas de extracción sin red (simulando urllib y validaciones de XML)."""

from __future__ import annotations

import gzip
import http.client
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from gasolina.extraer import (
    BOM_UTF8,
    TAMANO_MINIMO_BYTES,
    USER_AGENT,
    ErrorExtraccion,
    descargar_xml,
    extraer_dia,
    validar_xml_cre,
)

XML_VALIDO_MINIMO = (
    BOM_UTF8
    + b"<?xml version='1.0' encoding='utf-8'?>"
    + b"<places>"
    + b'<place place_id="1"><name>Estacion Demo</name><cre_id>PL/1</cre_id>'
    + b"<location><x>-89.624</x><y>20.967</y></location></place>"
    + b"</places>"
)


class _RespuestaFalsa:
    def __init__(self, contenido: bytes, status: int = 200) -> None:
        self._contenido = contenido
        self.status = status
        self.headers = {"Content-Type": "text/html; charset=utf-8"}

    def read(self) -> bytes:
        return self._contenido

    def __enter__(self) -> _RespuestaFalsa:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_validar_xml_cre_acepta_bom_y_rechaza_errores() -> None:
    validar_xml_cre(XML_VALIDO_MINIMO, tamano_minimo=50)

    with pytest.raises(ErrorExtraccion, match="vacía"):
        validar_xml_cre(b"", tamano_minimo=10)

    with pytest.raises(ErrorExtraccion, match="mínimo"):
        validar_xml_cre(b"<places/>", tamano_minimo=50)

    with pytest.raises(ErrorExtraccion, match="XML válido"):
        validar_xml_cre(b"<places><place><sin_cerrar>" + b" " * 60, tamano_minimo=50)

    with pytest.raises(ErrorExtraccion, match="Raíz XML inesperada"):
        validar_xml_cre(
            b"<html><body>Servicio no disponible temporalmente</body></html>" + b" " * 40,
            tamano_minimo=50,
        )

    with pytest.raises(ErrorExtraccion, match="ningún elemento <place>"):
        validar_xml_cre(b"<places>" + b" " * 60 + b"</places>", tamano_minimo=50)


def test_descargar_xml_reintenta_con_espera_creciente_y_envia_user_agent() -> None:
    intentos = 0
    esperas: list[float] = []
    cabeceras_vistas: list[str | None] = []

    def abrir_falso(solicitud: Any, timeout: float = 0.0) -> _RespuestaFalsa:
        nonlocal intentos
        intentos += 1
        cabeceras_vistas.append(solicitud.get_header("User-agent"))
        if intentos == 1:
            raise urllib.error.URLError("tiempo agotado")
        if intentos == 2:
            return _RespuestaFalsa(b"<html>Error 502</html>" + b" " * 80)
        return _RespuestaFalsa(XML_VALIDO_MINIMO)

    datos = descargar_xml(
        "https://ejemplo.local/places",
        reintentos=3,
        espera_base=1.5,
        tamano_minimo=50,
        dormir=esperas.append,
        abrir_url=abrir_falso,
    )

    assert datos == XML_VALIDO_MINIMO
    assert intentos == 3
    assert esperas == [1.5, 3.0]
    assert all(ua == USER_AGENT for ua in cabeceras_vistas)


def test_descargar_xml_reintenta_si_la_descarga_se_corta() -> None:
    class _RespuestaCortada(_RespuestaFalsa):
        def read(self) -> bytes:
            raise http.client.IncompleteRead(b"<places>", 1000)

    respuestas = [_RespuestaCortada(b""), _RespuestaFalsa(XML_VALIDO_MINIMO)]
    datos = descargar_xml(
        "https://ejemplo.local/places",
        tamano_minimo=50,
        dormir=lambda _: None,
        abrir_url=lambda *_args, **_kwargs: respuestas.pop(0),
    )
    assert datos == XML_VALIDO_MINIMO
    assert respuestas == []


def test_tamano_minimo_por_defecto_rechaza_archivos_truncados() -> None:
    assert TAMANO_MINIMO_BYTES >= 500_000
    with pytest.raises(ErrorExtraccion, match="mínimo"):
        validar_xml_cre(XML_VALIDO_MINIMO)


def test_descargar_xml_falla_tras_agotar_reintentos() -> None:
    esperas: list[float] = []

    def abrir_roto(solicitud: Any, timeout: float = 0.0) -> _RespuestaFalsa:
        raise urllib.error.URLError("sin conexión")

    with pytest.raises(ErrorExtraccion, match="4 intento"):
        descargar_xml(
            "https://ejemplo.local/prices",
            reintentos=3,
            espera_base=2.0,
            tamano_minimo=50,
            dormir=esperas.append,
            abrir_url=abrir_roto,
        )

    assert esperas == [2.0, 4.0, 8.0]


def test_extraer_dia_guarda_gzip_y_no_deja_parciales_si_falla(tmp_path: Path) -> None:
    # Si prices falla, no debe crear ni siquiera places.xml.gz
    def abrir_falla_prices(solicitud: Any, timeout: float = 0.0) -> _RespuestaFalsa:
        if solicitud.full_url.endswith("places"):
            return _RespuestaFalsa(XML_VALIDO_MINIMO)
        return _RespuestaFalsa(b"")

    with pytest.raises(ErrorExtraccion):
        extraer_dia(
            "2026-05-01",
            directorio_crudos=tmp_path / "crudos",
            url_places="https://ejemplo.local/places",
            url_prices="https://ejemplo.local/prices",
            reintentos=1,
            espera_base=0.0,
            tamano_minimo=50,
            abrir_url=abrir_falla_prices,
        )
    assert not (tmp_path / "crudos" / "2026-05-01").exists()

    # Si ambos responden bien, guarda .xml.gz válidos
    xml_prices = (
        BOM_UTF8
        + b'<places><place place_id="1"><gas_price type="regular">23.50</gas_price></place>'
        + b" " * 40
        + b"</places>"
    )

    def abrir_ok(solicitud: Any, timeout: float = 0.0) -> _RespuestaFalsa:
        if solicitud.full_url.endswith("places"):
            return _RespuestaFalsa(XML_VALIDO_MINIMO)
        return _RespuestaFalsa(xml_prices)

    ruta_places, ruta_prices = extraer_dia(
        "2026-05-01",
        directorio_crudos=tmp_path / "crudos",
        url_places="https://ejemplo.local/places",
        url_prices="https://ejemplo.local/prices",
        reintentos=0,
        espera_base=0.0,
        tamano_minimo=50,
        abrir_url=abrir_ok,
    )

    assert ruta_places.exists() and ruta_prices.exists()
    with gzip.open(ruta_places, "rb") as f:
        assert f.read() == XML_VALIDO_MINIMO
    with gzip.open(ruta_prices, "rb") as f:
        assert f.read() == xml_prices
