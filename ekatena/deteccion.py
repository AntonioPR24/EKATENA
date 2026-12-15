"""Detecta el nombre de la empresa en la primera página del reporte.

En los reportes el nombre siempre está en la misma zona: arriba a la izquierda,
en la línea que va justo debajo de "Reporte EKT-...". Primero se limita la búsqueda
a esa zona (ZONA_NOMBRE) y dentro de ella se toma la línea siguiente a la del ancla.

Las coordenadas de la zona son FRACCIONES de la página (0 = arriba/izquierda,
1 = abajo/derecha), así funcionan aunque el PDF tenga otro tamaño o resolución.
"""
from .pdf_ocr import localizar_texto, normalizar

# Líneas que vienen después del nombre y nunca son el nombre
NO_ES_NOMBRE = ("CREACION", "ULTIMAACTUALIZACION", "REPORTE")


def agrupar_lineas(palabras):
    """Agrupa palabras en líneas según su posición vertical. Devuelve una lista de líneas
    ordenadas de arriba a abajo; cada línea es {"texto", "x0", "top", "x1", "bottom", "palabras"}."""
    lineas = []
    for p in sorted(palabras, key=lambda p: (p["top"], p["x0"])):
        centro = (p["top"] + p["bottom"]) / 2
        for linea in lineas:
            alto = linea["bottom"] - linea["top"]
            if abs(centro - (linea["top"] + linea["bottom"]) / 2) <= max(alto, p["bottom"] - p["top"]) * 0.5:
                linea["palabras"].append(p)
                linea["top"] = min(linea["top"], p["top"])
                linea["bottom"] = max(linea["bottom"], p["bottom"])
                break
        else:
            lineas.append({"top": p["top"], "bottom": p["bottom"], "palabras": [p]})

    for linea in lineas:
        linea["palabras"].sort(key=lambda p: p["x0"])
        linea["texto"] = " ".join(p["texto"] for p in linea["palabras"])
        linea["x0"] = min(p["x0"] for p in linea["palabras"])
        linea["x1"] = max(p["x1"] for p in linea["palabras"])
    return sorted(lineas, key=lambda l: l["top"])


def zona_en_puntos(info_pagina, zona):
    """`zona` = (x0, top, x1, bottom). Si todos los valores son <= 1 se toman como fracciones
    de la página; si no, como puntos (los mismos que muestra la herramienta temporal)."""
    if max(zona) <= 1:
        ancho, alto = info_pagina["ancho"], info_pagina["alto"]
        return zona[0] * ancho, zona[1] * alto, zona[2] * ancho, zona[3] * alto
    return tuple(zona)


def palabras_en_zona(info_pagina, zona):
    """Palabras cuyo centro cae dentro de `zona` (en puntos o en fracciones de la página)."""
    zx0, zy0, zx1, zy1 = zona_en_puntos(info_pagina, zona)
    return [
        p for p in info_pagina["palabras"]
        if zx0 <= (p["x0"] + p["x1"]) / 2 <= zx1 and zy0 <= (p["top"] + p["bottom"]) / 2 <= zy1
    ]


def detectar_nombre(paginas, zona, ancla="Reporte"):
    """Devuelve (nombre, linea) o (None, motivo) si no se pudo detectar con seguridad.

    Si `ancla` está vacía, el nombre es TODO el texto que hay dentro de `zona`
    (para cuando se conocen las coordenadas exactas del nombre).
    `linea` incluye las coordenadas en puntos del nombre detectado.
    """
    if 1 not in paginas:
        return None, "el PDF no tiene páginas"
    lineas = agrupar_lineas(palabras_en_zona(paginas[1], zona))
    if not lineas:
        return None, "no hay texto en la zona del nombre (revisa ZONA_NOMBRE)"

    if not ancla:
        palabras = [p for l in lineas for p in l["palabras"]]
        nombre = " ".join(l["texto"] for l in lineas).strip()
        if len(normalizar(nombre)) < 3:
            return None, f"el texto de la zona no parece un nombre: {nombre!r}"
        caja = {"texto": nombre,
                "x0": min(p["x0"] for p in palabras), "top": min(p["top"] for p in palabras),
                "x1": max(p["x1"] for p in palabras), "bottom": max(p["bottom"] for p in palabras)}
        return nombre, caja

    ancla_norm = normalizar(ancla)
    idx = next((i for i, l in enumerate(lineas) if normalizar(l["texto"]).startswith(ancla_norm)), None)
    if idx is None:
        return None, f"no se encontró la línea '{ancla}' en la zona del nombre"
    if idx + 1 >= len(lineas):
        return None, f"no hay ninguna línea debajo de '{ancla}'"

    linea = lineas[idx + 1]
    nombre = linea["texto"].strip()
    norm = normalizar(nombre)
    if len(norm) < 3 or norm.startswith(NO_ES_NOMBRE):
        return None, f"la línea debajo de '{ancla}' no parece un nombre: {nombre!r}"
    return nombre, linea


def lineas_de_zona(paginas, zona):
    """Para calibrar: devuelve las líneas de la zona con sus coordenadas en fracciones de página."""
    info = paginas[1]
    resultado = []
    for l in agrupar_lineas(palabras_en_zona(info, zona)):
        resultado.append({
            "texto": l["texto"],
            "x0": l["x0"] / info["ancho"], "top": l["top"] / info["alto"],
            "x1": l["x1"] / info["ancho"], "bottom": l["bottom"] / info["alto"],
        })
    return resultado


def investigar_nombre(paginas, nombre):
    """Herramienta temporal: busca `nombre` escrito a mano y devuelve dónde aparece,
    con coordenadas en puntos y en fracciones de la página (las que usa ZONA_NOMBRE)."""
    resultado = []
    for r in localizar_texto(paginas, nombre):
        info = paginas[r["pagina"]]
        resultado.append(r | {
            "fx0": r["x0"] / info["ancho"], "ftop": r["top"] / info["alto"],
            "fx1": r["x1"] / info["ancho"], "fbottom": r["bottom"] / info["alto"],
        })
    return resultado
