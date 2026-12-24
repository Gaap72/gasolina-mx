# SPDX-FileCopyrightText: 2026 Genaro Aurelio Antonio Pacheco (Gaap72)
# SPDX-License-Identifier: MIT
# https://github.com/Gaap72/gasolina-mx · gaap72-fp-df4968c30e
"""Catálogo de ciudades de referencia y cálculo de distancia geográfica."""

from __future__ import annotations

import math
from dataclasses import dataclass

RADIO_TIERRA_KM = 6371.0088
RADIO_CIUDAD_KM = 15.0
NACIONAL = "Nacional"
RESTO_DEL_PAIS = "Resto del país"


@dataclass(frozen=True, slots=True)
class Ciudad:
    """Ciudad de referencia con sus coordenadas centrales."""

    nombre: str
    estado: str
    latitud: float
    longitud: float


# 40 ciudades principales de México (nombre, estado, latitud, longitud)
CIUDADES: tuple[Ciudad, ...] = (
    Ciudad("Aguascalientes", "Aguascalientes", 21.882, -102.291),
    Ciudad("Mexicali", "Baja California", 32.624, -115.452),
    Ciudad("Tijuana", "Baja California", 32.514, -117.038),
    Ciudad("La Paz", "Baja California Sur", 24.142, -110.312),
    Ciudad("Campeche", "Campeche", 19.845, -90.524),
    Ciudad("Saltillo", "Coahuila", 25.438, -100.976),
    Ciudad("Colima", "Colima", 19.245, -103.725),
    Ciudad("Tuxtla Gutiérrez", "Chiapas", 16.753, -93.116),
    Ciudad("Chihuahua", "Chihuahua", 28.632, -106.069),
    Ciudad("Ciudad Juárez", "Chihuahua", 31.690, -106.424),
    Ciudad("Ciudad de México", "Ciudad de México", 19.433, -99.133),
    Ciudad("Durango", "Durango", 24.027, -104.653),
    Ciudad("Guanajuato", "Guanajuato", 21.019, -101.257),
    Ciudad("León", "Guanajuato", 21.122, -101.684),
    Ciudad("Chilpancingo", "Guerrero", 17.551, -99.501),
    Ciudad("Acapulco", "Guerrero", 16.853, -99.823),
    Ciudad("Pachuca", "Hidalgo", 20.101, -98.759),
    Ciudad("Guadalajara", "Jalisco", 20.677, -103.347),
    Ciudad("Toluca", "Estado de México", 19.283, -99.655),
    Ciudad("Morelia", "Michoacán", 19.706, -101.195),
    Ciudad("Cuernavaca", "Morelos", 18.924, -99.222),
    Ciudad("Tepic", "Nayarit", 21.504, -104.895),
    Ciudad("Monterrey", "Nuevo León", 25.686, -100.316),
    Ciudad("Oaxaca", "Oaxaca", 17.073, -96.726),
    Ciudad("Puebla", "Puebla", 19.041, -98.206),
    Ciudad("Querétaro", "Querétaro", 20.588, -100.389),
    Ciudad("Chetumal", "Quintana Roo", 18.500, -88.296),
    Ciudad("Cancún", "Quintana Roo", 21.161, -86.851),
    Ciudad("San Luis Potosí", "San Luis Potosí", 22.151, -100.976),
    Ciudad("Culiacán", "Sinaloa", 24.809, -107.394),
    Ciudad("Mazatlán", "Sinaloa", 23.249, -106.411),
    Ciudad("Hermosillo", "Sonora", 29.073, -110.956),
    Ciudad("Villahermosa", "Tabasco", 17.989, -92.947),
    Ciudad("Ciudad Victoria", "Tamaulipas", 23.736, -99.146),
    Ciudad("Reynosa", "Tamaulipas", 26.092, -98.278),
    Ciudad("Tlaxcala", "Tlaxcala", 19.318, -98.238),
    Ciudad("Xalapa", "Veracruz", 19.544, -96.910),
    Ciudad("Veracruz", "Veracruz", 19.173, -96.134),
    Ciudad("Mérida", "Yucatán", 20.967, -89.624),
    Ciudad("Zacatecas", "Zacatecas", 22.771, -102.583),
)

ESTADO_POR_CIUDAD: dict[str, str] = {c.nombre: c.estado for c in CIUDADES}


def distancia_haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calcula la distancia en kilómetros entre dos puntos usando la fórmula de haversine."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(delta_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return RADIO_TIERRA_KM * c


def asignar_ciudad(
    latitud: float,
    longitud: float,
    radio_km: float = RADIO_CIUDAD_KM,
) -> tuple[str, str, float | None]:
    """Asigna la ciudad más cercana dentro del radio indicado o 'Resto del país'."""
    mas_cercana: Ciudad | None = None
    menor_distancia = math.inf

    for ciudad in CIUDADES:
        dist = distancia_haversine(latitud, longitud, ciudad.latitud, ciudad.longitud)
        if dist < menor_distancia:
            menor_distancia = dist
            mas_cercana = ciudad

    if mas_cercana is not None and menor_distancia <= radio_km:
        return mas_cercana.nombre, mas_cercana.estado, round(menor_distancia, 3)

    return RESTO_DEL_PAIS, "", None


def estado_de_ciudad(nombre_ciudad: str) -> str:
    """Devuelve el estado correspondiente a una ciudad del catálogo, o cadena vacía."""
    return ESTADO_POR_CIUDAD.get(nombre_ciudad, "")
