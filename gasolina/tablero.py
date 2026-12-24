# SPDX-FileCopyrightText: 2026 Genaro Aurelio Antonio Pacheco (Gaap72)
# SPDX-License-Identifier: MIT
# https://github.com/Gaap72/gasolina-mx · gaap72-fp-df4968c30e
"""Generador de tablero estático autocontenido (HTML, JSON y CSV) para GitHub Pages."""

from __future__ import annotations

import csv
import html
import json
import math
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from gasolina.cargar import COLUMNAS_HISTORICO
from gasolina.ciudades import NACIONAL, RESTO_DEL_PAIS, estado_de_ciudad
from gasolina.transformar import (
    TIPOS_VALIDOS,
    ResultadoTransformacion,
    ResumenGrupo,
)

TZ_MERIDA = timezone(timedelta(hours=-6))

URL_CRE_PLACES = "https://publicacionexterna.azurewebsites.net/publicaciones/places"
URL_CRE_PRICES = "https://publicacionexterna.azurewebsites.net/publicaciones/prices"
URL_REPO = "https://github.com/Gaap72/gasolina-mx"

MIN_ESTACIONES_RANKING = 5

# Paleta secuencial de 5 niveles con luminosidad estrictamente creciente y apta para daltonismo
PALETA_MAPA: tuple[str, ...] = (
    "#1b3b6f",  # más bajo (azul marino)
    "#216699",  # bajo (azul medio)
    "#1f968b",  # intermedio (verde azulado)
    "#73bf57",  # alto (verde claro)
    "#e0c224",  # más alto (amarillo dorado)
)
COLOR_SIN_REGULAR = "#64748b"

COLORES_SERIES: dict[str, str] = {
    "regular": "#0f766e",
    "premium": "#c2410c",
    "diesel": "#4338ca",
}


def _formatear_limite(valor: float) -> str:
    """Formatea un límite numérico sin decimales innecesarios (15.0 -> '15', 15.5 -> '15.50')."""
    if float(valor).is_integer():
        return str(int(valor))
    return f"{valor:.2f}"


def _json_seguro_en_html(datos: Any) -> str:
    """Serializa JSON escapando caracteres que podrían cerrar un bloque <script>."""
    crudo = json.dumps(datos, ensure_ascii=False, separators=(",", ":"))
    return (
        crudo.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _calcular_cambios_nacionales(
    fecha_actual: str,
    resumenes_nacionales: dict[str, ResumenGrupo],
    historico: list[dict[str, str]],
) -> dict[str, dict[str, Any]]:
    """Calcula cambio respecto al día calendario anterior y a hace 25–35 días."""
    por_tipo: dict[str, dict[str, float]] = {t: {} for t in TIPOS_VALIDOS}
    for fila in historico:
        if fila.get("ciudad") != NACIONAL:
            continue
        tipo = fila.get("tipo", "")
        if tipo not in por_tipo:
            continue
        try:
            por_tipo[tipo][fila["fecha"]] = float(fila["mediana"])
        except (KeyError, ValueError):
            continue

    fecha_obj = date.fromisoformat(fecha_actual)
    fecha_ayer = (fecha_obj - timedelta(days=1)).isoformat()
    objetivo_30d = fecha_obj - timedelta(days=30)

    cambios: dict[str, dict[str, Any]] = {}
    for tipo in TIPOS_VALIDOS:
        actual = resumenes_nacionales.get(tipo)
        if actual is None:
            cambios[tipo] = {
                "cambio_1d": None,
                "fecha_1d": None,
                "cambio_30d": None,
                "fecha_30d": None,
            }
            continue

        # Cambio a 1 día solo si existe exactamente el día calendario anterior
        cambio_1d: float | None = None
        fecha_1d: str | None = None
        if fecha_ayer in por_tipo[tipo]:
            fecha_1d = fecha_ayer
            cambio_1d = round(actual.mediana - por_tipo[tipo][fecha_ayer], 4)

        # Cambio a 30 días solo si existe un corte en la ventana de 25 a 35 días previos
        cambio_30d: float | None = None
        fecha_30d: str | None = None
        candidatas_30 = [
            f
            for f in por_tipo[tipo]
            if f < fecha_actual and 25 <= (fecha_obj - date.fromisoformat(f)).days <= 35
        ]
        if candidatas_30:
            fecha_30d = min(
                candidatas_30,
                key=lambda f: (abs((date.fromisoformat(f) - objetivo_30d).days), f),
            )
            cambio_30d = round(actual.mediana - por_tipo[tipo][fecha_30d], 4)

        cambios[tipo] = {
            "cambio_1d": cambio_1d,
            "fecha_1d": fecha_1d,
            "cambio_30d": cambio_30d,
            "fecha_30d": fecha_30d,
        }

    return cambios


def _formatear_delta(valor: float | None) -> tuple[str, str]:
    """Devuelve (texto_delta, clase_css) para una variación de precio."""
    if valor is None:
        return ("—", "delta-neutro")
    if abs(valor) < 0.005:
        return ("$0.00", "delta-neutro")
    signo = "+" if valor > 0 else "−"
    clase = "delta-sube" if valor > 0 else "delta-baja"
    return (f"{signo}${abs(valor):.2f}", clase)


def _construir_serie_nacional(historico: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Agrupa la serie histórica nacional por fecha para la gráfica y tabla."""
    por_fecha: dict[str, dict[str, float]] = {}
    for fila in historico:
        if fila.get("ciudad") != NACIONAL:
            continue
        tipo = fila.get("tipo", "")
        if tipo not in TIPOS_VALIDOS:
            continue
        try:
            por_fecha.setdefault(fila["fecha"], {})[tipo] = float(fila["mediana"])
        except (KeyError, ValueError):
            continue

    return [
        {
            "fecha": f,
            "regular": vals.get("regular"),
            "premium": vals.get("premium"),
            "diesel": vals.get("diesel"),
        }
        for f, vals in sorted(por_fecha.items())
    ]


def _generar_svg_historico(serie: list[dict[str, Any]]) -> str:
    """Construye un gráfico SVG autocontenido con eje X proporcional a fechas reales."""
    ancho = 820
    alto = 300
    margen_izq = 58
    margen_der = 24
    margen_sup = 26
    margen_inf = 44
    area_w = ancho - margen_izq - margen_der
    area_h = alto - margen_sup - margen_inf

    todos_valores = [
        punto[t]
        for punto in serie
        for t in TIPOS_VALIDOS
        if isinstance(punto.get(t), (int, float))
    ]
    if not serie or not todos_valores:
        return (
            '<svg class="grafico-svg" viewBox="0 0 820 200" role="img" '
            'data-i18n-aria="svg_hist_sin_datos" aria-label="Sin datos históricos">'
            '<text x="410" y="100" text-anchor="middle" fill="currentColor" '
            'data-i18n="svg_hist_sin_datos_txt">'
            "Sin datos históricos disponibles</text></svg>"
        )

    v_min = min(todos_valores)
    v_max = max(todos_valores)
    if math.isclose(v_min, v_max):
        v_min -= 1.0
        v_max += 1.0
    else:
        holgura = max(0.35, (v_max - v_min) * 0.14)
        v_min = math.floor((v_min - holgura) * 2) / 2
        v_max = math.ceil((v_max + holgura) * 2) / 2

    def coord_y(valor: float) -> float:
        proporcion = (valor - v_min) / (v_max - v_min)
        return margen_sup + area_h - proporcion * area_h

    n = len(serie)
    ordinales = [date.fromisoformat(p["fecha"]).toordinal() for p in serie]
    ord_min = ordinales[0]
    ord_max = ordinales[-1]

    def coord_x(indice: int) -> float:
        if n == 1 or ord_max == ord_min:
            return margen_izq + area_w / 2
        return margen_izq + ((ordinales[indice] - ord_min) / (ord_max - ord_min)) * area_w

    partes: list[str] = [
        f'<svg class="grafico-svg" viewBox="0 0 {ancho} {alto}" role="img" '
        'aria-labelledby="titulo-svg-historico desc-svg-historico">',
        '<title id="titulo-svg-historico" data-i18n="svg_hist_titulo">'
        "Evolución histórica del precio mediano nacional</title>",
        f'<desc id="desc-svg-historico" data-i18n-tpl="svg_hist_desc" data-n="{n}">'
        f"Serie temporal con {n} fecha(s) para gasolina regular, "
        "premium y diésel en pesos mexicanos por litro.</desc>",
    ]

    # Líneas guía horizontales y etiquetas del eje Y
    pasos_y = 4
    for i in range(pasos_y + 1):
        val = v_min + (v_max - v_min) * (i / pasos_y)
        y = coord_y(val)
        partes.append(
            f'<line x1="{margen_izq}" y1="{y:.1f}" x2="{ancho - margen_der}" y2="{y:.1f}" '
            'class="svg-grid"/>'
        )
        partes.append(
            f'<text x="{margen_izq - 10}" y="{y + 4:.1f}" text-anchor="end" '
            f'class="svg-eje">${val:.2f}</text>'
        )

    # Etiquetas del eje X espaciadas según su posición real en píxeles para evitar traslapes
    if n == 1:
        indices_x = [0]
    else:
        indices_x = [0]
        ultimo_x = coord_x(0)
        x_final = coord_x(n - 1)
        separacion_min = 115.0
        for idx in range(1, n - 1):
            x_act = coord_x(idx)
            if x_act - ultimo_x >= separacion_min and x_final - x_act >= separacion_min:
                indices_x.append(idx)
                ultimo_x = x_act
        if x_final - ultimo_x >= 60.0:
            indices_x.append(n - 1)

    for idx in indices_x:
        x = coord_x(idx)
        etiqueta = html.escape(serie[idx]["fecha"])
        partes.append(
            f'<line x1="{x:.1f}" y1="{margen_sup + area_h}" '
            f'x2="{x:.1f}" y2="{margen_sup + area_h + 5}" class="svg-eje-linea"/>'
        )
        partes.append(
            f'<text x="{x:.1f}" y="{alto - 14}" text-anchor="middle" '
            f'class="svg-eje">{etiqueta}</text>'
        )

    # Series por tipo de combustible
    nombres_tipo = {"regular": "Regular", "premium": "Premium", "diesel": "Diésel"}
    for tipo in TIPOS_VALIDOS:
        color = COLORES_SERIES[tipo]
        puntos: list[tuple[float, float, str, float]] = []
        for idx, fila in enumerate(serie):
            val = fila.get(tipo)
            if isinstance(val, (int, float)):
                puntos.append((coord_x(idx), coord_y(float(val)), fila["fecha"], float(val)))

        if not puntos:
            continue

        if len(puntos) >= 2:
            cadena = " ".join(f"{x:.1f},{y:.1f}" for x, y, _, _ in puntos)
            partes.append(
                f'<polyline fill="none" stroke="{color}" stroke-width="2.6" '
                f'stroke-linejoin="round" stroke-linecap="round" points="{cadena}"/>'
            )

        # Con pocos días dibuja todos los nodos; con muchos días dibuja inicio y fin
        nodos_visibles = puntos if len(puntos) <= 35 else [puntos[0], puntos[-1]]
        radio = 5.5 if n == 1 else (3.6 if len(puntos) <= 35 else 4.2)
        for x, y, f_txt, val in nodos_visibles:
            tip = html.escape(f"{nombres_tipo[tipo]} · {f_txt}: ${val:.2f} MXN/l")
            partes.append(
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{radio:.1f}" fill="{color}" '
                f'class="svg-punto"><title data-hist-tipo="{tipo}" '
                f'data-hist-fecha="{html.escape(f_txt)}" '
                f'data-hist-val="{val:.2f}">{tip}</title></circle>'
            )

        if n == 1:
            x0, y0, _, val0 = puntos[0]
            partes.append(
                f'<text x="{x0 + 12:.1f}" y="{y0 + 4:.1f}" class="svg-etiqueta-punto" '
                f'fill="{color}" data-punto-tipo="{tipo}" data-punto-val="{val0:.2f}">'
                f"{nombres_tipo[tipo]}: ${val0:.2f}</text>"
            )

    partes.append("</svg>")
    return "\n".join(partes)


def _calcular_tramos_mapa(
    precios_regular: list[float],
) -> tuple[list[float], list[str], list[tuple[str, str, str | None]]]:
    """Calcula cortes sin duplicados, colores por tramo y leyenda sin rangos vacíos.

    Usa percentiles p15, p40, p65 y p85 cuando hay suficientes precios y deduplica
    cortes repetidos para que cada tramo de la leyenda contenga al menos una estación.
    Devuelve ``(cortes, colores_tramo, leyenda)`` donde cada entrada de ``leyenda`` es
    ``(color, etiqueta_es, clave_i18n_opcional)``.
    """
    if not precios_regular:
        return [], [], [(COLOR_SIN_REGULAR, "Sin precios regular", "ley_sin_precios_regular")]

    n_reg = len(precios_regular)
    p_max = precios_regular[-1]

    if n_reg >= 5:
        # Cortes en p15, p40, p65 y p85 para evitar que valores extremos aplasten la escala
        candidatos = [
            precios_regular[int(n_reg * 0.15)],
            precios_regular[int(n_reg * 0.40)],
            precios_regular[int(n_reg * 0.65)],
            precios_regular[int(n_reg * 0.85)],
        ]
    else:
        candidatos = sorted(set(precios_regular))[:-1]

    # Eliminar cortes repetidos y cualquier corte igual al máximo (dejaría un tramo vacío)
    cortes = sorted({c for c in candidatos if c < p_max})

    # Agrupar valores reales por tramo para construir etiquetas exactas y sin huecos vacíos
    grupos_valores: list[list[float]] = [[] for _ in range(len(cortes) + 1)]
    for precio in precios_regular:
        idx = 0
        while idx < len(cortes) and precio > cortes[idx]:
            idx += 1
        grupos_valores[idx].append(precio)

    num_tramos = len(grupos_valores)
    if num_tramos == 1:
        colores_tramo = [PALETA_MAPA[2]]
    else:
        colores_tramo = [
            PALETA_MAPA[round(i * (len(PALETA_MAPA) - 1) / (num_tramos - 1))]
            for i in range(num_tramos)
        ]

    leyenda: list[tuple[str, str, str | None]] = []
    for color, valores in zip(colores_tramo, grupos_valores, strict=True):
        v_ini = valores[0]
        v_fin = valores[-1]
        etiqueta = f"${v_ini:.2f}" if math.isclose(v_ini, v_fin) else f"${v_ini:.2f} – ${v_fin:.2f}"
        leyenda.append((color, etiqueta, None))

    return cortes, colores_tramo, leyenda


def _color_por_precio(precio: float, cortes: list[float], colores_tramo: list[str]) -> str:
    """Asigna el color correspondiente al tramo del precio."""
    for idx, corte in enumerate(cortes):
        if precio <= corte:
            return colores_tramo[idx]
    return colores_tramo[-1]


def _generar_svg_mapa(
    resultado: ResultadoTransformacion,
) -> tuple[str, list[tuple[str, str, str | None]], list[str]]:
    """Construye el mapa SVG agrupando puntos por color y sin publicar nombres de estaciones.

    Devuelve ``(html_svg, leyenda, catalogo_ciudades_mapa)``.
    """
    ancho = 760
    lon_min, lon_max = -118.5, -86.0
    lat_min, lat_max = 14.0, 33.0
    margen = 28
    # Corrección de aspecto aproximada para la latitud media de México (23.5° N)
    cos_lat = math.cos(math.radians(23.5))
    area_w = ancho - 2 * margen
    area_h = area_w * ((lat_max - lat_min) / ((lon_max - lon_min) * cos_lat))
    alto = round(area_h + 2 * margen)

    def proyectar(lon: float, lat: float) -> tuple[float, float]:
        x = margen + ((lon - lon_min) / (lon_max - lon_min)) * area_w
        y = margen + ((lat_max - lat) / (lat_max - lat_min)) * area_h
        return x, y

    precios_por_estacion: dict[str, dict[str, float]] = {}
    for reg in resultado.precios:
        precios_por_estacion.setdefault(reg.place_id, {})[reg.tipo] = reg.precio

    precios_regular = sorted(
        p["regular"] for p in precios_por_estacion.values() if "regular" in p
    )
    cortes, colores_tramo, leyenda = _calcular_tramos_mapa(precios_regular)

    # Agrupar puntos por color para aligerar el SVG y omitir nombres de estaciones por privacidad
    ciudades_mapa: list[str] = []
    indice_ciudad: dict[str, int] = {}
    puntos_por_color: dict[str, list[str]] = {}
    radio_punto = 3.0 if len(resultado.estaciones) <= 600 else 1.7
    radio_txt = f"{radio_punto:.1f}"
    hay_sin_regular = False

    for place_id, est in sorted(resultado.estaciones.items()):
        precios_est = precios_por_estacion.get(place_id)
        if not precios_est:
            continue

        x, y = proyectar(est.longitud, est.latitud)
        if "regular" in precios_est and colores_tramo:
            color = _color_por_precio(precios_est["regular"], cortes, colores_tramo)
        else:
            color = COLOR_SIN_REGULAR
            hay_sin_regular = True

        idx_c = indice_ciudad.get(est.ciudad)
        if idx_c is None:
            idx_c = len(ciudades_mapa)
            indice_ciudad[est.ciudad] = idx_c
            ciudades_mapa.append(est.ciudad)

        p_reg = f"{precios_est['regular']:.2f}" if "regular" in precios_est else ""
        p_pre = f"{precios_est['premium']:.2f}" if "premium" in precios_est else ""
        p_die = f"{precios_est['diesel']:.2f}" if "diesel" in precios_est else ""
        cadena_precios = f"{p_reg},{p_pre},{p_die}"

        puntos_por_color.setdefault(color, []).append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{radio_txt}" '
            f'data-c="{idx_c}" data-p="{cadena_precios}"/>'
        )

    if hay_sin_regular and precios_regular:
        leyenda.append((COLOR_SIN_REGULAR, "Sin precio regular", "ley_sin_regular"))

    total_estaciones_mapa = sum(len(lista) for lista in puntos_por_color.values())

    partes: list[str] = [
        # El viewBox empieza en -24 para que las etiquetas de latitud no se corten a la izquierda.
        f'<svg id="mapa-svg" class="mapa-svg" viewBox="-24 0 {ancho + 24} {alto}" role="img" '
        'aria-labelledby="titulo-svg-mapa desc-svg-mapa">',
        '<title id="titulo-svg-mapa" data-i18n="svg_mapa_titulo">'
        "Mapa de estaciones de servicio en México</title>",
        f'<desc id="desc-svg-mapa" data-i18n-tpl="svg_mapa_desc" data-n="{total_estaciones_mapa}">'
        f"Distribución geográfica de {total_estaciones_mapa} estaciones válidas coloreadas "
        "según el precio de gasolina regular.</desc>",
        f'<rect x="{margen}" y="{margen}" width="{area_w:.1f}" height="{area_h:.1f}" '
        'rx="8" class="mapa-fondo"/>',
    ]

    # Retícula geográfica de referencia
    for lon in (-114, -108, -102, -96, -90):
        x, _ = proyectar(float(lon), lat_min)
        partes.append(
            f'<line x1="{x:.1f}" y1="{margen}" x2="{x:.1f}" y2="{margen + area_h:.1f}" '
            'class="svg-grid"/>'
        )
        partes.append(
            f'<text x="{x:.1f}" y="{alto - 8}" text-anchor="middle" '
            f'class="svg-eje" data-lon="{abs(lon)}">{abs(lon)}°O</text>'
        )

    for lat in (16, 20, 24, 28, 32):
        _, y = proyectar(lon_min, float(lat))
        partes.append(
            f'<line x1="{margen}" y1="{y:.1f}" x2="{margen + area_w:.1f}" y2="{y:.1f}" '
            'class="svg-grid"/>'
        )
        partes.append(
            f'<text x="{margen - 6}" y="{y + 3:.1f}" text-anchor="end" '
            f'class="svg-eje">{lat}°N</text>'
        )

    # Capas agrupadas por color (un solo atributo fill y fill-opacity por grupo)
    orden_colores = [*colores_tramo, COLOR_SIN_REGULAR]
    colores_renderizados: set[str] = set()
    for color in orden_colores:
        circulos = puntos_por_color.get(color)
        if not circulos or color in colores_renderizados:
            continue
        colores_renderizados.add(color)
        partes.append(f'<g class="capa-puntos" fill="{color}" fill-opacity="0.82">')
        partes.extend(circulos)
        partes.append("</g>")

    partes.append("</svg>")
    return "\n".join(partes), leyenda, ciudades_mapa


def construir_resumen_json(
    resultado: ResultadoTransformacion,
    historico: list[dict[str, str]],
    *,
    actualizado_utc: datetime,
    modo_demo: bool = False,
) -> dict[str, Any]:
    """Construye el diccionario estructurado para exportar a resumen.json."""
    nacionales = {r.tipo: r for r in resultado.resumenes if r.ciudad == NACIONAL}
    cambios = _calcular_cambios_nacionales(resultado.fecha, nacionales, historico)

    nacional_json: dict[str, Any] = {}
    for tipo in TIPOS_VALIDOS:
        grupo = nacionales.get(tipo)
        if grupo is None:
            continue
        item = asdict(grupo)
        item["ric"] = round(grupo.p75 - grupo.p25, 4)
        item.update(cambios[tipo])
        nacional_json[tipo] = item

    ciudades_json: list[dict[str, Any]] = []
    for grupo in resultado.resumenes:
        if grupo.ciudad == NACIONAL:
            continue
        item = asdict(grupo)
        item["estado"] = estado_de_ciudad(grupo.ciudad)
        item["ric"] = round(grupo.p75 - grupo.p25, 4)
        ciudades_json.append(item)

    hora_merida = actualizado_utc.astimezone(TZ_MERIDA)
    return {
        "fecha": resultado.fecha,
        "actualizado_utc": actualizado_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "actualizado_merida": hora_merida.strftime("%Y-%m-%dT%H:%M:%S-06:00"),
        "modo_demo": modo_demo,
        "reglas": {
            "precio_min": resultado.precio_min,
            "precio_max": resultado.precio_max,
            "min_estaciones_ranking": MIN_ESTACIONES_RANKING,
        },
        "fuente": {
            "entidad": "Comisión Reguladora de Energía (CRE)",
            "places": URL_CRE_PLACES,
            "prices": URL_CRE_PRICES,
            "aviso": "Datos de la CRE; este sitio no es oficial.",
        },
        "nacional": nacional_json,
        "ciudades": ciudades_json,
        "calidad": asdict(resultado.calidad),
    }


def _construir_filas_tabla_html(
    ciudades_por_tipo: list[dict[str, Any]],
) -> str:
    """Genera las filas HTML iniciales (regular) para la tabla accesible de ciudades."""
    if not ciudades_por_tipo:
        return (
            '<tr><td colspan="7" class="texto-vacio" data-i18n="sin_registros_comb">'
            "Sin registros disponibles para este combustible.</td></tr>"
        )

    filas: list[str] = []
    for item in ciudades_por_tipo:
        ciudad_raw = str(item["ciudad"])
        ciudad = html.escape(ciudad_raw)
        if ciudad_raw == RESTO_DEL_PAIS:
            celda_ciudad = f'<td data-i18n="resto_del_pais">{ciudad}</td>'
        else:
            celda_ciudad = f"<td>{ciudad}</td>"
        estado = html.escape(str(item["estado"]) or "—")
        estaciones = int(item["estaciones"])
        mediana = float(item["mediana"])
        ric = float(item["ric"])
        p25 = float(item["p25"])
        p75 = float(item["p75"])
        minimo = float(item["minimo"])
        maximo = float(item["maximo"])
        promedio = float(item["promedio"])
        filas.append(
            "<tr>"
            f"{celda_ciudad}"
            f"<td>{estado}</td>"
            f'<td class="num">{estaciones}</td>'
            f'<td class="num"><strong>${mediana:.2f}</strong></td>'
            f'<td class="num">${ric:.2f} <span class="sub">(${p25:.2f}–${p75:.2f})</span></td>'
            f'<td class="num">${minimo:.2f}–${maximo:.2f}</td>'
            f'<td class="num">${promedio:.2f}</td>'
            "</tr>"
        )
    return "\n".join(filas)


def _construir_lista_extremos_html(
    ciudades_regular: list[dict[str, Any]],
    mas_caras: bool,
    min_estaciones: int = MIN_ESTACIONES_RANKING,
) -> str:
    """Construye la lista HTML de ciudades más baratas o más caras con mínimo de estaciones."""
    elegibles = [
        c
        for c in ciudades_regular
        if c["ciudad"] != RESTO_DEL_PAIS and int(c["estaciones"]) >= min_estaciones
    ]
    ordenadas = sorted(
        elegibles,
        key=lambda c: (float(c["mediana"]), str(c["ciudad"])),
        reverse=mas_caras,
    )[:5]
    if not ordenadas:
        return (
            '<li class="texto-vacio" data-i18n="sin_ciudades_ranking">'
            f"Sin ciudades con al menos {min_estaciones} estaciones.</li>"
        )

    elementos: list[str] = []
    for item in ordenadas:
        ciudad = html.escape(str(item["ciudad"]))
        estado = html.escape(str(item["estado"]))
        mediana = float(item["mediana"])
        est = int(item["estaciones"])
        elementos.append(
            "<li>"
            f'<span class="extremo-ciudad">{ciudad}'
            f' <small class="sub">{estado}</small></span>'
            f'<span class="extremo-valor"><strong>${mediana:.2f}</strong>'
            f' <small class="sub">({est})</small></span>'
            "</li>"
        )
    return "\n".join(elementos)


def renderizar_html(
    resultado: ResultadoTransformacion,
    historico: list[dict[str, str]],
    resumen_json: dict[str, Any],
    *,
    actualizado_utc: datetime,
    modo_demo: bool = False,
) -> str:
    """Renderiza el HTML autocontenido completo del tablero."""
    hora_utc_txt = actualizado_utc.strftime("%Y-%m-%d %H:%M UTC")
    hora_merida_txt = actualizado_utc.astimezone(TZ_MERIDA).strftime("%Y-%m-%d %H:%M UTC−6")

    rango_txt = (
        f"{_formatear_limite(resultado.precio_min)}–"
        f"{_formatear_limite(resultado.precio_max)} MXN/l"
    )

    serie_nacional = _construir_serie_nacional(historico)
    svg_historico = _generar_svg_historico(serie_nacional)
    svg_mapa, leyenda_mapa, ciudades_mapa = _generar_svg_mapa(resultado)

    # Agrupar ciudades por combustible para la tabla interactiva
    ciudades_por_tipo: dict[str, list[dict[str, Any]]] = {t: [] for t in TIPOS_VALIDOS}
    for item in resumen_json["ciudades"]:
        tipo = item["tipo"]
        if tipo in ciudades_por_tipo:
            ciudades_por_tipo[tipo].append(item)
    for lista in ciudades_por_tipo.values():
        lista.sort(key=lambda c: (float(c["mediana"]), str(c["ciudad"])))

    filas_iniciales = _construir_filas_tabla_html(ciudades_por_tipo["regular"])
    lista_baratas = _construir_lista_extremos_html(ciudades_por_tipo["regular"], mas_caras=False)
    lista_caras = _construir_lista_extremos_html(ciudades_por_tipo["regular"], mas_caras=True)

    # Tarjetas nacionales
    tarjetas_html: list[str] = []
    etiquetas_comb = {
        "regular": "Gasolina regular",
        "premium": "Gasolina premium",
        "diesel": "Diésel",
    }
    for tipo in TIPOS_VALIDOS:
        datos = resumen_json["nacional"].get(tipo)
        es_lbl = etiquetas_comb[tipo]
        if datos is None:
            tarjetas_html.append(
                f'<article class="tarjeta-kpi kpi-{tipo}">'
                f'<h3><span data-i18n="comb_{tipo}">{es_lbl}</span></h3>'
                '<p class="kpi-precio">—</p>'
                '<p class="kpi-meta" data-i18n="sin_datos">Sin datos</p>'
                "</article>"
            )
            continue

        d1_txt, d1_cls = _formatear_delta(datos["cambio_1d"])
        d30_txt, d30_cls = _formatear_delta(datos["cambio_30d"])
        d1_extra = f" ({html.escape(datos['fecha_1d'])})" if datos["fecha_1d"] else ""
        d30_extra = f" ({html.escape(datos['fecha_30d'])})" if datos["fecha_30d"] else ""

        tarjetas_html.append(
            f'<article class="tarjeta-kpi kpi-{tipo}">'
            f'<div class="kpi-cabecera">'
            f'<h3 data-i18n="comb_{tipo}">{es_lbl}</h3>'
            f'<span class="kpi-badge">{datos["estaciones"]} '
            '<span data-i18n="estaciones_min">estaciones</span></span>'
            f"</div>"
            f'<p class="kpi-precio">${datos["mediana"]:.2f} <small>MXN/l</small></p>'
            f'<p class="kpi-rango">'
            f'<span data-i18n="ric_corto">RIC</span>: ${datos["ric"]:.2f} '
            f'(${datos["p25"]:.2f}–${datos["p75"]:.2f}) · '
            f'<span data-i18n="promedio">Promedio</span>: ${datos["promedio"]:.2f}'
            f"</p>"
            f'<dl class="kpi-deltas">'
            f'<div><dt><span data-i18n="cambio_1d">vs día anterior</span>{d1_extra}</dt>'
            f'<dd class="{d1_cls}">{d1_txt}</dd></div>'
            f'<div><dt><span data-i18n="cambio_30d">vs hace 30 días</span>{d30_extra}</dt>'
            f'<dd class="{d30_cls}">{d30_txt}</dd></div>'
            f"</dl>"
            f"</article>"
        )

    # Leyenda del mapa
    leyenda_partes: list[str] = []
    for color, etiqueta, clave_i18n in leyenda_mapa:
        if clave_i18n:
            texto_html = f'<span data-i18n="{clave_i18n}">{html.escape(etiqueta)}</span>'
        else:
            texto_html = html.escape(etiqueta)
        leyenda_partes.append(
            f'<span class="leyenda-item"><i style="background:{color}"></i>{texto_html}</span>'
        )
    leyenda_html = "".join(leyenda_partes)

    # Tabla accesible de serie histórica
    def _celda_precio(val: Any) -> str:
        return f"${val:.2f}" if val is not None else "—"

    filas_hist_html = "\n".join(
        "<tr>"
        f"<td>{html.escape(p['fecha'])}</td>"
        f'<td class="num">{_celda_precio(p["regular"])}</td>'
        f'<td class="num">{_celda_precio(p["premium"])}</td>'
        f'<td class="num">{_celda_precio(p["diesel"])}</td>'
        "</tr>"
        for p in reversed(serie_nacional)
    )

    banner_demo = ""
    if modo_demo:
        banner_demo = (
            '<div class="aviso-demo" role="status">'
            '<strong data-i18n="demo_titulo">Modo demostración:</strong> '
            '<span data-i18n="demo_texto">tablero generado con una muestra de 300 estaciones '
            "de la CRE hasta que el flujo automático publique el conjunto "
            "completo.</span></div>"
        )

    etiqueta_fecha_i18n = "fecha_generacion" if modo_demo else "fecha_corte"
    etiqueta_fecha_es = "Fecha de generación" if modo_demo else "Corte"

    c = resultado.calidad
    total_descartados_est = c.sin_ubicacion + c.coordenadas_fuera
    total_descartados_pre = c.sin_estacion + c.precio_fuera_rango + c.tipo_desconocido

    datos_embebidos = _json_seguro_en_html(
        {
            "ciudadesPorTipo": ciudades_por_tipo,
            "ciudadesMapa": ciudades_mapa,
            "restoDelPais": RESTO_DEL_PAIS,
            "rangoPrecios": rango_txt,
            "minEstacionesRanking": MIN_ESTACIONES_RANKING,
        }
    )

    nota_un_dia = ""
    if len(serie_nacional) <= 1:
        nota_un_dia = (
            '<p class="nota-suave" data-i18n="nota_un_dia">'
            "Actualmente hay un único día en el histórico; la gráfica mostrará la tendencia "
            "conforme se acumulen las ejecuciones diarias.</p>"
        )

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="author" content="Genaro Aurelio Antonio Pacheco (Gaap72)">
  <meta name="huella" content="gaap72-fp-df4968c30e">
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 100 100%22%3E%3Ctext y=%22.9em%22 font-size=%2290%22%3E%E2%9B%BD%3C/text%3E%3C/svg%3E">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Gasolina MX — Precios de combustibles en México</title>
  <meta name="description" content="Tablero diario de precios de gasolina regular, premium y diésel en México elaborado con datos abiertos de la CRE.">
  <style>
    :root {{
      color-scheme: light dark;
      --bg: #f8fafc;
      --surface: #ffffff;
      --surface-alt: #f1f5f9;
      --map-bg: #f1f5f9;
      --border: #dbe3ec;
      --text: #0f172a;
      --muted: #475569;
      --accent: #0f766e;
      --accent-soft: #ccfbf1;
      --warn-bg: #fef3c7;
      --warn-border: #d97706;
      --warn-text: #78350f;
      --sube: #b91c1c;
      --baja: #15803d;
      --grid: #e2e8f0;
      --shadow: 0 1px 3px rgba(15, 23, 42, 0.08);
    }}
    [data-tema="oscuro"] {{
      --bg: #0b1120;
      --surface: #111827;
      --surface-alt: #1e293b;
      --map-bg: #0b1120;
      --border: #263348;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --accent: #2dd4bf;
      --accent-soft: #134e4a;
      --warn-bg: #451a03;
      --warn-border: #f59e0b;
      --warn-text: #fde68a;
      --sube: #f87171;
      --baja: #4ade80;
      --grid: #263348;
      --shadow: 0 1px 3px rgba(0, 0, 0, 0.4);
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }}
    a {{ color: var(--accent); }}
    .contenedor {{
      max-width: 1120px;
      margin: 0 auto;
      padding: 1.25rem 1rem 3rem;
    }}
    header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: flex-start;
      gap: 1rem;
      padding-bottom: 1rem;
      border-bottom: 1px solid var(--border);
      margin-bottom: 1.25rem;
    }}
    h1 {{
      margin: 0;
      font-size: clamp(1.45rem, 2.5vw, 2rem);
      letter-spacing: -0.02em;
    }}
    h2 {{
      margin: 0 0 0.75rem;
      font-size: 1.2rem;
      letter-spacing: -0.01em;
    }}
    h3 {{ margin: 0; font-size: 1rem; }}
    .subtitulo {{
      margin: 0.25rem 0 0;
      color: var(--muted);
      font-size: 0.95rem;
    }}
    .metadatos-hora {{
      margin: 0.45rem 0 0;
      font-size: 0.85rem;
      color: var(--muted);
    }}
    .controles {{
      display: flex;
      gap: 0.5rem;
      flex-wrap: wrap;
    }}
    .btn {{
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      border-radius: 8px;
      padding: 0.45rem 0.8rem;
      font-size: 0.88rem;
      font-weight: 600;
      cursor: pointer;
    }}
    .btn:hover, .btn:focus-visible {{
      border-color: var(--accent);
      outline: 2px solid transparent;
    }}
    .btn-activo {{
      background: var(--accent);
      color: #ffffff;
      border-color: var(--accent);
    }}
    [data-tema="oscuro"] .btn-activo {{
      color: #0b1120;
    }}
    .aviso-demo {{
      background: var(--warn-bg);
      border: 1px solid var(--warn-border);
      color: var(--warn-text);
      padding: 0.75rem 1rem;
      border-radius: 10px;
      margin-bottom: 1.25rem;
      font-size: 0.92rem;
    }}
    .rejilla-kpi {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
      gap: 1rem;
      margin-bottom: 1.5rem;
    }}
    .tarjeta-kpi, .bloque {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 1.1rem 1.2rem;
      box-shadow: var(--shadow);
    }}
    .bloque {{ margin-bottom: 1.5rem; }}
    .kpi-cabecera {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 0.5rem;
    }}
    .kpi-badge {{
      font-size: 0.78rem;
      background: var(--surface-alt);
      color: var(--muted);
      padding: 0.15rem 0.5rem;
      border-radius: 999px;
    }}
    .kpi-precio {{
      margin: 0.5rem 0 0.25rem;
      font-size: 2rem;
      font-weight: 700;
      line-height: 1.1;
    }}
    .kpi-precio small {{
      font-size: 0.9rem;
      font-weight: 500;
      color: var(--muted);
    }}
    .kpi-rango {{
      margin: 0 0 0.75rem;
      font-size: 0.85rem;
      color: var(--muted);
    }}
    .kpi-deltas {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 0.5rem;
      margin: 0;
      padding-top: 0.65rem;
      border-top: 1px solid var(--border);
      font-size: 0.83rem;
    }}
    .kpi-deltas dt {{ color: var(--muted); }}
    .kpi-deltas dd {{ margin: 0.15rem 0 0; font-weight: 700; font-size: 0.95rem; }}
    .delta-sube {{ color: var(--sube); }}
    .delta-baja {{ color: var(--baja); }}
    .delta-neutro {{ color: var(--muted); }}
    .kpi-regular {{ border-top: 4px solid #0f766e; }}
    .kpi-premium {{ border-top: 4px solid #c2410c; }}
    .kpi-diesel {{ border-top: 4px solid #4338ca; }}
    .rejilla-dos {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(290px, 1fr));
      gap: 1rem;
      margin-bottom: 1.5rem;
    }}
    .lista-extremos {{
      list-style: none;
      margin: 0;
      padding: 0;
    }}
    .lista-extremos li {{
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      gap: 0.75rem;
      padding: 0.45rem 0;
      border-bottom: 1px solid var(--border);
    }}
    .lista-extremos li:last-child {{ border-bottom: none; }}
    .sub {{ color: var(--muted); font-size: 0.82rem; }}
    .grafico-svg, .mapa-svg {{
      width: 100%;
      height: auto;
      display: block;
    }}
    .svg-grid {{ stroke: var(--grid); stroke-width: 1; stroke-dasharray: 3 3; }}
    .svg-eje-linea {{ stroke: var(--muted); stroke-width: 1; }}
    .svg-eje {{ fill: var(--muted); font-size: 11px; }}
    .svg-etiqueta-punto {{ font-size: 12px; font-weight: 600; }}
    .mapa-fondo {{ fill: var(--map-bg); stroke: var(--border); stroke-width: 1; }}
    .capa-puntos circle {{ cursor: pointer; stroke: var(--muted); stroke-width: 0.4; }}
    .capa-puntos circle:hover {{ stroke: var(--text); stroke-width: 1.2; fill-opacity: 1; }}
    .leyenda {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.75rem 1.2rem;
      margin: 0.75rem 0 0.25rem;
      font-size: 0.85rem;
      color: var(--muted);
    }}
    .leyenda-item {{
      display: inline-flex;
      align-items: center;
      gap: 0.4rem;
    }}
    .leyenda-item i {{
      display: inline-block;
      width: 12px;
      height: 12px;
      border-radius: 50%;
    }}
    .mapa-envoltorio {{ position: relative; }}
    .tooltip-mapa {{
      position: fixed;
      pointer-events: none;
      background: var(--text);
      color: var(--bg);
      padding: 0.4rem 0.65rem;
      border-radius: 6px;
      font-size: 0.82rem;
      max-width: 320px;
      z-index: 20;
      box-shadow: var(--shadow);
      display: none;
    }}
    .barra-tabla {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 0.75rem;
      margin-bottom: 0.75rem;
    }}
    .tabs {{ display: flex; gap: 0.4rem; flex-wrap: wrap; }}
    .tabla-envoltorio {{ overflow-x: auto; }}
    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.9rem;
    }}
    th, td {{
      padding: 0.55rem 0.65rem;
      border-bottom: 1px solid var(--border);
      text-align: left;
      white-space: nowrap;
    }}
    th {{ background: var(--surface-alt); font-weight: 600; }}
    .num {{ text-align: right; font-variant-numeric: tabular-nums; }}
    .btn-orden {{
      all: unset;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 0.25rem;
    }}
    .btn-orden:focus-visible {{ outline: 2px solid var(--accent); border-radius: 3px; }}
    .indicador-orden {{ font-size: 0.75rem; color: var(--muted); }}
    .rejilla-calidad {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
      gap: 0.75rem;
      margin-bottom: 1rem;
    }}
    .calidad-dato {{
      background: var(--surface-alt);
      padding: 0.75rem 0.9rem;
      border-radius: 8px;
    }}
    .calidad-dato strong {{ display: block; font-size: 1.35rem; }}
    .calidad-dato span {{ font-size: 0.82rem; color: var(--muted); }}
    .nota-suave {{
      margin: 0.5rem 0 0;
      color: var(--muted);
      font-size: 0.86rem;
    }}
    .nota-ranking {{
      margin: -0.35rem 0 0.6rem;
      color: var(--muted);
      font-size: 0.82rem;
    }}
    details {{ margin-top: 0.75rem; }}
    summary {{ cursor: pointer; font-size: 0.88rem; color: var(--accent); font-weight: 600; }}
    footer {{
      margin-top: 2rem;
      padding-top: 1rem;
      border-top: 1px solid var(--border);
      font-size: 0.86rem;
      color: var(--muted);
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: 0.75rem;
    }}
    .descargas {{ display: flex; gap: 0.75rem; flex-wrap: wrap; }}
    .texto-vacio {{ text-align: center; color: var(--muted); padding: 1rem; }}
    .credito-autor {{
      margin: 0;
      font-size: 0.85rem;
      text-align: center;
    }}

    .credito-autor a {{
      color: inherit;
    }}
  </style>
</head>
<body>
  <div class="contenedor">
    <header>
      <div>
        <h1 data-i18n="titulo">Precios de gasolina en México</h1>
        <p class="subtitulo" data-i18n="subtitulo">
          Medianas nacionales, comparativa por ciudad y control de calidad con datos abiertos de la CRE.
        </p>
        <p class="metadatos-hora">
          <span data-i18n="{etiqueta_fecha_i18n}">{etiqueta_fecha_es}</span>: <strong>{html.escape(resultado.fecha)}</strong> ·
          <span data-i18n="actualizado">Actualizado</span>: {html.escape(hora_utc_txt)} /
          {html.escape(hora_merida_txt)} (<span data-i18n="merida">Mérida</span>)
        </p>
      </div>
      <div class="controles">
        <button type="button" class="btn" id="btn-idioma" data-i18n-aria="aria_idioma" aria-label="Cambiar idioma">EN</button>
        <button type="button" class="btn" id="btn-tema" data-i18n-aria="aria_tema" aria-label="Cambiar tema" data-i18n="tema_oscuro">Modo oscuro</button>
      </div>
    </header>

    {banner_demo}

    <section aria-labelledby="sec-nacional">
      <h2 id="sec-nacional" data-i18n="sec_nacional">Precio mediano nacional</h2>
      <div class="rejilla-kpi">
        {"".join(tarjetas_html)}
      </div>
    </section>

    <section class="rejilla-dos" data-i18n-aria="aria_extremos" aria-label="Ciudades con precios extremos">
      <div class="bloque">
        <h2 data-i18n="mas_baratas">Ciudades más baratas (regular)</h2>
        <p class="nota-ranking" data-i18n="nota_ranking">Ciudades con al menos {MIN_ESTACIONES_RANKING} estaciones.</p>
        <ol class="lista-extremos" id="lista-baratas">{lista_baratas}</ol>
      </div>
      <div class="bloque">
        <h2 data-i18n="mas_caras">Ciudades más caras (regular)</h2>
        <p class="nota-ranking" data-i18n="nota_ranking">Ciudades con al menos {MIN_ESTACIONES_RANKING} estaciones.</p>
        <ol class="lista-extremos" id="lista-caras">{lista_caras}</ol>
      </div>
    </section>

    <section class="bloque" aria-labelledby="sec-historico">
      <h2 id="sec-historico" data-i18n="sec_historico">Evolución histórica nacional</h2>
      <div class="leyenda" data-i18n-aria="aria_leyenda_comb" aria-label="Leyenda de combustibles">
        <span class="leyenda-item"><i style="background:{COLORES_SERIES['regular']}"></i><span data-i18n="comb_regular">Gasolina regular</span></span>
        <span class="leyenda-item"><i style="background:{COLORES_SERIES['premium']}"></i><span data-i18n="comb_premium">Gasolina premium</span></span>
        <span class="leyenda-item"><i style="background:{COLORES_SERIES['diesel']}"></i><span data-i18n="comb_diesel">Diésel</span></span>
      </div>
      {svg_historico}
      {nota_un_dia}
      <details>
        <summary data-i18n="ver_tabla_historico">Ver tabla de evolución histórica</summary>
        <div class="tabla-envoltorio">
          <table>
            <thead>
              <tr>
                <th scope="col" data-i18n="col_fecha">Fecha</th>
                <th scope="col" class="num" data-i18n="tab_regular">Regular</th>
                <th scope="col" class="num" data-i18n="tab_premium">Premium</th>
                <th scope="col" class="num" data-i18n="tab_diesel">Diésel</th>
              </tr>
            </thead>
            <tbody>{filas_hist_html}</tbody>
          </table>
        </div>
      </details>
    </section>

    <section class="bloque" aria-labelledby="sec-mapa">
      <h2 id="sec-mapa" data-i18n="sec_mapa">Mapa de estaciones por precio de regular</h2>
      <p class="nota-suave" data-i18n="nota_mapa">
        Cada punto representa una estación en sus coordenadas reportadas. Pasa el cursor sobre un punto para consultar ciudad y precios.
      </p>
      <div class="leyenda" data-i18n-aria="aria_leyenda_mapa" aria-label="Escala de precios del mapa">{leyenda_html}</div>
      <div class="mapa-envoltorio">
        {svg_mapa}
        <div id="tooltip-mapa" class="tooltip-mapa" role="tooltip"></div>
      </div>
    </section>

    <section class="bloque" aria-labelledby="sec-ciudades">
      <div class="barra-tabla">
        <h2 id="sec-ciudades" data-i18n="sec_ciudades">Comparativa por ciudad</h2>
        <div class="tabs" role="tablist" data-i18n-aria="aria_tipo_comb" aria-label="Tipo de combustible">
          <button type="button" class="btn btn-activo" role="tab" aria-selected="true" data-fuel="regular" data-i18n="tab_regular">Regular</button>
          <button type="button" class="btn" role="tab" aria-selected="false" data-fuel="premium" data-i18n="tab_premium">Premium</button>
          <button type="button" class="btn" role="tab" aria-selected="false" data-fuel="diesel" data-i18n="tab_diesel">Diésel</button>
        </div>
      </div>
      <div class="tabla-envoltorio">
        <table id="tabla-ciudades">
          <thead>
            <tr>
              <th scope="col" aria-sort="none"><button type="button" class="btn-orden" data-col="ciudad"><span data-i18n="col_ciudad">Ciudad</span><span class="indicador-orden"></span></button></th>
              <th scope="col" aria-sort="none"><button type="button" class="btn-orden" data-col="estado"><span data-i18n="col_estado">Estado</span><span class="indicador-orden"></span></button></th>
              <th scope="col" class="num" aria-sort="none"><button type="button" class="btn-orden" data-col="estaciones"><span data-i18n="col_estaciones">Estaciones</span><span class="indicador-orden"></span></button></th>
              <th scope="col" class="num" aria-sort="ascending"><button type="button" class="btn-orden" data-col="mediana"><span data-i18n="col_mediana">Mediana</span><span class="indicador-orden">▲</span></button></th>
              <th scope="col" class="num" aria-sort="none"><button type="button" class="btn-orden" data-col="ric"><span data-i18n="col_ric">RIC (P25–P75)</span><span class="indicador-orden"></span></button></th>
              <th scope="col" class="num" aria-sort="none"><button type="button" class="btn-orden" data-col="minimo"><span data-i18n="col_rango">Mín–Máx</span><span class="indicador-orden"></span></button></th>
              <th scope="col" class="num" aria-sort="none"><button type="button" class="btn-orden" data-col="promedio"><span data-i18n="col_promedio">Promedio</span><span class="indicador-orden"></span></button></th>
            </tr>
          </thead>
          <tbody id="cuerpo-ciudades">
            {filas_iniciales}
          </tbody>
        </table>
      </div>
    </section>

    <section class="bloque" aria-labelledby="sec-calidad">
      <h2 id="sec-calidad" data-i18n="sec_calidad">Calidad de datos del día</h2>
      <div class="rejilla-calidad">
        <div class="calidad-dato"><strong>{c.estaciones_validas} / {c.estaciones_leidas}</strong><span data-i18n="cal_estaciones">Estaciones válidas</span></div>
        <div class="calidad-dato"><strong>{c.precios_validos} / {c.precios_leidos}</strong><span data-i18n="cal_precios">Precios válidos</span></div>
        <div class="calidad-dato"><strong>{total_descartados_est}</strong><span data-i18n="cal_est_desc">Estaciones descartadas</span></div>
        <div class="calidad-dato"><strong>{total_descartados_pre}</strong><span data-i18n="cal_pre_desc">Precios descartados</span></div>
      </div>
      <div class="tabla-envoltorio">
        <table>
          <thead>
            <tr>
              <th scope="col" data-i18n="col_motivo">Motivo de descarte o ajuste</th>
              <th scope="col" class="num" data-i18n="col_registros">Registros</th>
            </tr>
          </thead>
          <tbody>
            <tr><td data-i18n="mot_sin_ubicacion">Estaciones sin ubicación o coordenadas no numéricas</td><td class="num">{c.sin_ubicacion}</td></tr>
            <tr><td data-i18n="mot_coords_fuera">Estaciones con coordenadas fuera de México (lat 14–33, lon −119 a −86)</td><td class="num">{c.coordenadas_fuera}</td></tr>
            <tr><td data-i18n="mot_est_dup">Estaciones con place_id duplicado (se conserva la última)</td><td class="num">{c.estaciones_duplicadas}</td></tr>
            <tr><td><span data-i18n="mot_sin_estacion">Precios sin estación válida en el catálogo</span> ({c.estaciones_sin_catalogo} IDs)</td><td class="num">{c.sin_estacion}</td></tr>
            <tr><td data-i18n="mot_precio_rango">Precios fuera del rango plausible ({html.escape(rango_txt)})</td><td class="num">{c.precio_fuera_rango}</td></tr>
            <tr><td data-i18n="mot_tipo">Registros con tipo de combustible desconocido</td><td class="num">{c.tipo_desconocido}</td></tr>
            <tr><td data-i18n="mot_pre_dup">Precios duplicados por estación y combustible (se conserva el último)</td><td class="num">{c.precios_duplicados}</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <footer>
      <div>
        <strong data-i18n="aviso_no_oficial">Datos de la CRE; este sitio no es oficial.</strong>
        <span data-i18n="fuente_texto">Fuente:</span>
        <a href="{URL_CRE_PLACES}" rel="noopener noreferrer">CRE (places)</a> ·
        <a href="{URL_CRE_PRICES}" rel="noopener noreferrer">CRE (prices)</a> ·
        <a href="{URL_REPO}" rel="noopener noreferrer">GitHub</a>
      </div>
      <div class="descargas">
        <a href="resumen.json" download data-i18n="descargar_json">Descargar resumen.json</a>
        <a href="historico.csv" download data-i18n="descargar_csv">Descargar historico.csv</a>
      </div>
      <p class="credito-autor"><a href="https://github.com/Gaap72/gasolina-mx">gasolina-mx</a> · © 2026 <a href="https://github.com/Gaap72">Gaap72</a></p>
    </footer>
  </div>

  <script id="datos-tablero" type="application/json">{datos_embebidos}</script>
  <script>
    (function () {{
      "use strict";
      const datos = JSON.parse(document.getElementById("datos-tablero").textContent);
      const rangoTxt = datos.rangoPrecios;
      const minRank = datos.minEstacionesRanking;
      const traducciones = {{
        es: {{
          doc_titulo: "Gasolina MX — Precios de combustibles en México",
          titulo: "Precios de gasolina en México",
          subtitulo: "Medianas nacionales, comparativa por ciudad y control de calidad con datos abiertos de la CRE.",
          fecha_corte: "Corte",
          fecha_generacion: "Fecha de generación",
          actualizado: "Actualizado",
          merida: "Mérida",
          tema_oscuro: "Modo oscuro",
          tema_claro: "Modo claro",
          aria_idioma: "Cambiar idioma",
          aria_tema: "Cambiar tema",
          aria_extremos: "Ciudades con precios extremos",
          aria_leyenda_comb: "Leyenda de combustibles",
          aria_leyenda_mapa: "Escala de precios del mapa",
          aria_tipo_comb: "Tipo de combustible",
          demo_titulo: "Modo demostración:",
          demo_texto: "tablero generado con una muestra de 300 estaciones de la CRE hasta que el flujo automático publique el conjunto completo.",
          sec_nacional: "Precio mediano nacional",
          comb_regular: "Gasolina regular",
          comb_premium: "Gasolina premium",
          comb_diesel: "Diésel",
          tab_regular: "Regular",
          tab_premium: "Premium",
          tab_diesel: "Diésel",
          estaciones_min: "estaciones",
          ric_corto: "RIC",
          promedio: "Promedio",
          cambio_1d: "vs día anterior",
          cambio_30d: "vs hace 30 días",
          sin_datos: "Sin datos",
          mas_baratas: "Ciudades más baratas (regular)",
          mas_caras: "Ciudades más caras (regular)",
          nota_ranking: "Ciudades con al menos " + minRank + " estaciones.",
          sin_ciudades_ranking: "Sin ciudades con al menos " + minRank + " estaciones.",
          sec_historico: "Evolución histórica nacional",
          svg_hist_titulo: "Evolución histórica del precio mediano nacional",
          svg_hist_desc: "Serie temporal con {{n}} fecha(s) para gasolina regular, premium y diésel en pesos mexicanos por litro.",
          svg_hist_sin_datos: "Sin datos históricos",
          svg_hist_sin_datos_txt: "Sin datos históricos disponibles",
          nota_un_dia: "Actualmente hay un único día en el histórico; la gráfica mostrará la tendencia conforme se acumulen las ejecuciones diarias.",
          ver_tabla_historico: "Ver tabla de evolución histórica",
          col_fecha: "Fecha",
          sec_mapa: "Mapa de estaciones por precio de regular",
          svg_mapa_titulo: "Mapa de estaciones de servicio en México",
          svg_mapa_desc: "Distribución geográfica de {{n}} estaciones válidas coloreadas según el precio de gasolina regular.",
          nota_mapa: "Cada punto representa una estación en sus coordenadas reportadas. Pasa el cursor sobre un punto para consultar ciudad y precios.",
          ley_sin_precios_regular: "Sin precios regular",
          ley_sin_regular: "Sin precio regular",
          hemisferio_o: "O",
          resto_del_pais: "Resto del país",
          sec_ciudades: "Comparativa por ciudad",
          sin_registros_comb: "Sin registros disponibles para este combustible.",
          col_ciudad: "Ciudad",
          col_estado: "Estado",
          col_estaciones: "Estaciones",
          col_mediana: "Mediana",
          col_ric: "RIC (P25–P75)",
          col_rango: "Mín–Máx",
          col_promedio: "Promedio",
          sec_calidad: "Calidad de datos del día",
          cal_estaciones: "Estaciones válidas",
          cal_precios: "Precios válidos",
          cal_est_desc: "Estaciones descartadas",
          cal_pre_desc: "Precios descartados",
          col_motivo: "Motivo de descarte o ajuste",
          col_registros: "Registros",
          mot_sin_ubicacion: "Estaciones sin ubicación o coordenadas no numéricas",
          mot_coords_fuera: "Estaciones con coordenadas fuera de México (lat 14–33, lon −119 a −86)",
          mot_est_dup: "Estaciones con place_id duplicado (se conserva la última)",
          mot_sin_estacion: "Precios sin estación válida en el catálogo",
          mot_precio_rango: "Precios fuera del rango plausible (" + rangoTxt + ")",
          mot_tipo: "Registros con tipo de combustible desconocido",
          mot_pre_dup: "Precios duplicados por estación y combustible (se conserva el último)",
          aviso_no_oficial: "Datos de la CRE; este sitio no es oficial.",
          fuente_texto: "Fuente:",
          descargar_json: "Descargar resumen.json",
          descargar_csv: "Descargar historico.csv"
        }},
        en: {{
          doc_titulo: "Gasolina MX — Fuel Prices in Mexico",
          titulo: "Gasoline Prices in Mexico",
          subtitulo: "National medians, city comparison, and data quality audit using CRE open data.",
          fecha_corte: "Snapshot date",
          fecha_generacion: "Generated on",
          actualizado: "Updated",
          merida: "Mérida",
          tema_oscuro: "Dark mode",
          tema_claro: "Light mode",
          aria_idioma: "Switch language",
          aria_tema: "Toggle theme",
          aria_extremos: "Cities with extreme prices",
          aria_leyenda_comb: "Fuel legend",
          aria_leyenda_mapa: "Map price scale",
          aria_tipo_comb: "Fuel type",
          demo_titulo: "Demo mode:",
          demo_texto: "dashboard generated with a sample of 300 CRE stations until the daily workflow publishes the full dataset.",
          sec_nacional: "National median price",
          comb_regular: "Regular gasoline",
          comb_premium: "Premium gasoline",
          comb_diesel: "Diesel",
          tab_regular: "Regular",
          tab_premium: "Premium",
          tab_diesel: "Diesel",
          estaciones_min: "stations",
          ric_corto: "IQR",
          promedio: "Mean",
          cambio_1d: "vs previous day",
          cambio_30d: "vs 30 days ago",
          sin_datos: "No data",
          mas_baratas: "Cheapest cities (regular)",
          mas_caras: "Most expensive cities (regular)",
          nota_ranking: "Cities with at least " + minRank + " stations.",
          sin_ciudades_ranking: "No cities with at least " + minRank + " stations.",
          sec_historico: "National historical trend",
          svg_hist_titulo: "Historical trend of national median fuel prices",
          svg_hist_desc: "Time series with {{n}} date(s) for regular gasoline, premium gasoline, and diesel in MXN per liter.",
          svg_hist_sin_datos: "No historical data",
          svg_hist_sin_datos_txt: "No historical data available",
          nota_un_dia: "Only one day is currently in the history; the chart will show trends as daily runs accumulate.",
          ver_tabla_historico: "View historical trend table",
          col_fecha: "Date",
          sec_mapa: "Station map by regular gasoline price",
          svg_mapa_titulo: "Map of fuel stations in Mexico",
          svg_mapa_desc: "Geographic distribution of {{n}} valid stations colored by regular gasoline price.",
          nota_mapa: "Each dot represents a station at its reported coordinates. Hover over a dot to view city and prices.",
          ley_sin_precios_regular: "No regular prices",
          ley_sin_regular: "No regular price",
          hemisferio_o: "W",
          resto_del_pais: "Rest of country",
          sec_ciudades: "Comparison by city",
          sin_registros_comb: "No records available for this fuel type.",
          col_ciudad: "City",
          col_estado: "State",
          col_estaciones: "Stations",
          col_mediana: "Median",
          col_ric: "IQR (P25–P75)",
          col_rango: "Min–Max",
          col_promedio: "Mean",
          sec_calidad: "Daily data quality",
          cal_estaciones: "Valid stations",
          cal_precios: "Valid prices",
          cal_est_desc: "Discarded stations",
          cal_pre_desc: "Discarded prices",
          col_motivo: "Discard or adjustment reason",
          col_registros: "Records",
          mot_sin_ubicacion: "Stations missing location or non-numeric coordinates",
          mot_coords_fuera: "Stations with coordinates outside Mexico (lat 14–33, lon −119 to −86)",
          mot_est_dup: "Stations with duplicate place_id (last entry kept)",
          mot_sin_estacion: "Prices without a valid station in catalog",
          mot_precio_rango: "Prices outside plausible range (" + rangoTxt + ")",
          mot_tipo: "Records with unknown fuel type",
          mot_pre_dup: "Duplicate prices per station and fuel (last entry kept)",
          aviso_no_oficial: "Data from CRE; this site is not official.",
          fuente_texto: "Source:",
          descargar_json: "Download resumen.json",
          descargar_csv: "Download historico.csv"
        }}
      }};

      let idioma = "es";
      let combustible = "regular";
      let colOrden = "mediana";
      let ascendente = true;

      const raiz = document.documentElement;
      const btnTema = document.getElementById("btn-tema");
      const btnIdioma = document.getElementById("btn-idioma");

      function nombreCiudad(nombre) {{
        if (nombre === datos.restoDelPais) {{
          return traducciones[idioma].resto_del_pais;
        }}
        return nombre;
      }}

      function etiquetaCombustible(tipo) {{
        return traducciones[idioma]["tab_" + tipo] || tipo;
      }}

      function aplicarTema(oscuro) {{
        raiz.setAttribute("data-tema", oscuro ? "oscuro" : "claro");
        const clave = oscuro ? "tema_claro" : "tema_oscuro";
        btnTema.setAttribute("data-i18n", clave);
        btnTema.textContent = traducciones[idioma][clave];
      }}

      const prefiereOscuro = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
      aplicarTema(prefiereOscuro);

      btnTema.addEventListener("click", function () {{
        aplicarTema(raiz.getAttribute("data-tema") !== "oscuro");
      }});

      function aplicarIdioma(nuevo) {{
        idioma = nuevo;
        raiz.lang = idioma;
        btnIdioma.textContent = idioma === "es" ? "EN" : "ES";
        const dic = traducciones[idioma];
        document.title = dic.doc_titulo;
        document.querySelectorAll("[data-i18n]").forEach(function (el) {{
          const clave = el.getAttribute("data-i18n");
          if (dic[clave]) el.textContent = dic[clave];
        }});
        document.querySelectorAll("[data-i18n-aria]").forEach(function (el) {{
          const clave = el.getAttribute("data-i18n-aria");
          if (dic[clave]) el.setAttribute("aria-label", dic[clave]);
        }});
        document.querySelectorAll("[data-i18n-tpl]").forEach(function (el) {{
          const clave = el.getAttribute("data-i18n-tpl");
          if (dic[clave]) {{
            el.textContent = dic[clave].replace("{{n}}", el.getAttribute("data-n") || "0");
          }}
        }});
        document.querySelectorAll("[data-lon]").forEach(function (el) {{
          el.textContent = el.getAttribute("data-lon") + "°" + dic.hemisferio_o;
        }});
        document.querySelectorAll("[data-punto-tipo]").forEach(function (el) {{
          const tipo = el.getAttribute("data-punto-tipo");
          const val = el.getAttribute("data-punto-val");
          el.textContent = etiquetaCombustible(tipo) + ": $" + val;
        }});
        document.querySelectorAll("[data-hist-tipo]").forEach(function (el) {{
          const tipo = el.getAttribute("data-hist-tipo");
          const fecha = el.getAttribute("data-hist-fecha");
          const val = el.getAttribute("data-hist-val");
          el.textContent = etiquetaCombustible(tipo) + " · " + fecha + ": $" + val + " MXN/l";
        }});
        renderTabla();
      }}

      btnIdioma.addEventListener("click", function () {{
        aplicarIdioma(idioma === "es" ? "en" : "es");
      }});

      function escaparTexto(txt) {{
        const div = document.createElement("div");
        div.textContent = txt;
        return div.innerHTML;
      }}

      function renderTabla() {{
        const cuerpo = document.getElementById("cuerpo-ciudades");
        const lista = (datos.ciudadesPorTipo[combustible] || []).slice();
        lista.sort(function (a, b) {{
          const va = colOrden === "ciudad" ? nombreCiudad(a.ciudad) : a[colOrden];
          const vb = colOrden === "ciudad" ? nombreCiudad(b.ciudad) : b[colOrden];
          let cmp = 0;
          if (typeof va === "string" || typeof vb === "string") {{
            cmp = String(va || "").localeCompare(String(vb || ""), idioma);
          }} else {{
            cmp = Number(va) - Number(vb);
          }}
          return ascendente ? cmp : -cmp;
        }});

        if (!lista.length) {{
          cuerpo.innerHTML =
            '<tr><td colspan="7" class="texto-vacio">' +
            escaparTexto(traducciones[idioma].sin_registros_comb) +
            "</td></tr>";
          return;
        }}

        cuerpo.innerHTML = lista.map(function (item) {{
          const ciudad = escaparTexto(nombreCiudad(item.ciudad));
          const estado = escaparTexto(item.estado || "—");
          return (
            "<tr>" +
            "<td>" + ciudad + "</td>" +
            "<td>" + estado + "</td>" +
            '<td class="num">' + item.estaciones + "</td>" +
            '<td class="num"><strong>$' + Number(item.mediana).toFixed(2) + "</strong></td>" +
            '<td class="num">$' + Number(item.ric).toFixed(2) + ' <span class="sub">($' +
              Number(item.p25).toFixed(2) + "–$" + Number(item.p75).toFixed(2) + ")</span></td>" +
            '<td class="num">$' + Number(item.minimo).toFixed(2) + "–$" + Number(item.maximo).toFixed(2) + "</td>" +
            '<td class="num">$' + Number(item.promedio).toFixed(2) + "</td>" +
            "</tr>"
          );
        }}).join("");

        document.querySelectorAll("#tabla-ciudades th").forEach(function (th) {{
          const btn = th.querySelector(".btn-orden");
          if (!btn) return;
          const ind = btn.querySelector(".indicador-orden");
          if (btn.dataset.col === colOrden) {{
            th.setAttribute("aria-sort", ascendente ? "ascending" : "descending");
            ind.textContent = ascendente ? "▲" : "▼";
          }} else {{
            th.setAttribute("aria-sort", "none");
            ind.textContent = "";
          }}
        }});
      }}

      document.querySelectorAll("[data-fuel]").forEach(function (tab) {{
        tab.addEventListener("click", function () {{
          combustible = tab.dataset.fuel;
          document.querySelectorAll("[data-fuel]").forEach(function (otro) {{
            const activo = otro === tab;
            otro.classList.toggle("btn-activo", activo);
            otro.setAttribute("aria-selected", String(activo));
          }});
          renderTabla();
        }});
      }});

      document.querySelectorAll(".btn-orden").forEach(function (btn) {{
        btn.addEventListener("click", function () {{
          const nuevaCol = btn.dataset.col;
          if (colOrden === nuevaCol) {{
            ascendente = !ascendente;
          }} else {{
            colOrden = nuevaCol;
            ascendente = nuevaCol === "ciudad" || nuevaCol === "estado" || nuevaCol === "mediana";
          }}
          renderTabla();
        }});
      }});

      // Tooltip interactivo para los puntos del mapa SVG (solo ciudad y precios, traducible)
      const mapa = document.getElementById("mapa-svg");
      const tooltip = document.getElementById("tooltip-mapa");
      if (mapa && tooltip) {{
        mapa.addEventListener("pointermove", function (ev) {{
          const objetivo = ev.target;
          if (objetivo && objetivo.tagName && objetivo.tagName.toLowerCase() === "circle" && objetivo.hasAttribute("data-c")) {{
            const idxCiudad = Number(objetivo.getAttribute("data-c"));
            const ciudad = nombreCiudad(datos.ciudadesMapa[idxCiudad] || "");
            const partesPrecio = (objetivo.getAttribute("data-p") || "").split(",");
            const textos = [];
            if (partesPrecio[0]) textos.push(etiquetaCombustible("regular") + " $" + partesPrecio[0]);
            if (partesPrecio[1]) textos.push(etiquetaCombustible("premium") + " $" + partesPrecio[1]);
            if (partesPrecio[2]) textos.push(etiquetaCombustible("diesel") + " $" + partesPrecio[2]);
            tooltip.textContent = ciudad + " — " + textos.join(" · ");
            tooltip.style.display = "block";
            tooltip.style.left = Math.min(window.innerWidth - 330, ev.clientX + 12) + "px";
            tooltip.style.top = Math.max(10, ev.clientY - 36) + "px";
          }} else {{
            tooltip.style.display = "none";
          }}
        }});
        mapa.addEventListener("pointerleave", function () {{
          tooltip.style.display = "none";
        }});
      }}
    }})();
  </script>
<script>console.info('gasolina-mx · © 2026 Gaap72 · https://github.com/Gaap72/gasolina-mx · gaap72-fp-df4968c30e');</script>
</body>
</html>
"""


def generar_tablero(
    resultado: ResultadoTransformacion,
    historico: list[dict[str, str]],
    directorio_salida: Path,
    *,
    actualizado_utc: datetime | None = None,
    modo_demo: bool = False,
) -> tuple[Path, Path, Path]:
    """Genera index.html, resumen.json e historico.csv en el directorio de salida."""
    ahora_utc = actualizado_utc or datetime.now(UTC)
    if ahora_utc.tzinfo is None:
        ahora_utc = ahora_utc.replace(tzinfo=UTC)

    directorio_salida.mkdir(parents=True, exist_ok=True)

    resumen_json = construir_resumen_json(
        resultado,
        historico,
        actualizado_utc=ahora_utc,
        modo_demo=modo_demo,
    )

    ruta_json = directorio_salida / "resumen.json"
    ruta_json.write_text(
        json.dumps(resumen_json, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    ruta_csv = directorio_salida / "historico.csv"
    with ruta_csv.open("w", encoding="utf-8", newline="") as archivo:
        escritor = csv.DictWriter(archivo, fieldnames=COLUMNAS_HISTORICO)
        escritor.writeheader()
        for fila in historico:
            escritor.writerow({col: fila.get(col, "") for col in COLUMNAS_HISTORICO})

    html_final = renderizar_html(
        resultado,
        historico,
        resumen_json,
        actualizado_utc=ahora_utc,
        modo_demo=modo_demo,
    )
    ruta_html = directorio_salida / "index.html"
    ruta_html.write_text(html_final, encoding="utf-8")

    return ruta_html, ruta_json, ruta_csv
