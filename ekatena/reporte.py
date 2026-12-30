"""Datos de la cabecera del reporte: número de reporte (EKT-...), fechas, calificación y tipo.

El número de reporte aparece arriba a la izquierda en TODAS las páginas, como
"Reporte EKT-B20E8DB9E1" (empresas) o "ID: EKT-89C84B2D60" (otra versión del reporte).
Se lee de todas las páginas y se toma el valor que más se repite: así un error del
OCR en una página no afecta el resultado.

Se lee del PDF ORIGINAL (antes de censurar), con el OCR que ya hace la Sección 2.
"""
import re
from collections import Counter

from .deteccion import agrupar_lineas
from .pdf_ocr import normalizar

# EKT- seguido de 10 caracteres hexadecimales (0-9 y A-F)
_PATRON_ID = re.compile(r"EKT\s*[-–—_]?\s*([0-9A-Z]{10})(?![0-9A-Z])", re.IGNORECASE)
# Letras que el OCR confunde con números y que no pueden ir en un ID hexadecimal
_CONFUSIONES = str.maketrans({"O": "0", "Q": "0", "I": "1", "L": "1", "S": "5", "Z": "2", "G": "6"})

MESES = {
    "ENERO": 1, "FEBRERO": 2, "MARZO": 3, "ABRIL": 4, "MAYO": 5, "JUNIO": 6, "JULIO": 7,
    "AGOSTO": 8, "SEPTIEMBRE": 9, "SETIEMBRE": 9, "OCTUBRE": 10, "NOVIEMBRE": 11, "DICIEMBRE": 12,
}


def _texto_pagina(info):
    return "\n".join(l["texto"] for l in agrupar_lineas(info["palabras"]))


def _id_en_pagina(info):
    """Busca EKT-XXXXXXXXXX en la franja superior de la página (encabezado)."""
    encabezado = [p for p in info["palabras"] if p["top"] < info["alto"] * 0.12]
    texto = " ".join(l["texto"] for l in agrupar_lineas(encabezado))
    for m in _PATRON_ID.finditer(texto):
        candidato = m.group(1).upper().translate(_CONFUSIONES)
        if re.fullmatch(r"[0-9A-F]{10}", candidato):
            return "EKT-" + candidato
    return None


def extraer_numero_reporte(paginas):
    """Devuelve (numero_reporte, paginas_que_coinciden, paginas_leidas).

    numero_reporte es None si no se pudo leer en ninguna página."""
    lecturas = [i for i in (_id_en_pagina(info) for info in paginas.values()) if i]
    if not lecturas:
        return None, 0, len(paginas)
    valor, veces = Counter(lecturas).most_common(1)[0]
    return valor, veces, len(paginas)


def _fecha_iso(dia, mes, anio):
    mes_num = MESES.get(normalizar(mes))
    if not mes_num:
        return None
    return f"{int(anio):04d}-{mes_num:02d}-{int(dia):02d}"


def extraer_cabecera(paginas):
    """Datos de la primera página. Devuelve un dict (los que no se encuentren quedan en None):
        numero_reporte, coincidencias_id, fecha_reporte (AAAA-MM-DD), fecha_creacion,
        fecha_ultima_actualizacion, calificacion, escala, avance, tipo_reporte
    """
    numero, veces, total = extraer_numero_reporte(paginas)
    datos = {
        "numero_reporte": numero,
        "coincidencias_id": f"{veces}/{total}",
        "fecha_reporte": None,
        "fecha_creacion": None,
        "fecha_ultima_actualizacion": None,
        "calificacion": None,
        "escala": None,
        "avance": None,
        "tipo_reporte": None,
    }
    if not paginas:
        return datos

    info = paginas[min(paginas)]
    texto = _texto_pagina(info)
    plano = " ".join(texto.split())

    m = re.search(r"(\d{1,2})\s+de\s+([A-Za-zÁÉÍÓÚáéíóú]+)\s+del?\s+(\d{4})", plano)
    if m:
        datos["fecha_reporte"] = _fecha_iso(*m.groups())

    m = re.search(r"Creaci[oó]n\s*:?\s*(\d{2}/\d{2}/\d{4}(?:\s+\d{1,2}:\d{2})?)", plano, re.IGNORECASE)
    if m:
        datos["fecha_creacion"] = m.group(1)
    m = re.search(r"Actualizaci[oó]n\s*:?\s*(\d{2}/\d{2}/\d{4}(?:\s+\d{1,2}:\d{2})?)", plano, re.IGNORECASE)
    if m:
        datos["fecha_ultima_actualizacion"] = m.group(1)

    m = re.search(r"Escala\s*:?\s*(\d+\s*[-–]\s*\d+)", plano, re.IGNORECASE)
    if m:
        datos["escala"] = re.sub(r"\s", "", m.group(1)).replace("–", "-")
    m = re.search(r"Avance\s*:?\s*([\d.,]+\s*%)", plano, re.IGNORECASE)
    if m:
        datos["avance"] = m.group(1).replace(" ", "")

    # Calificación: número suelto, en la mitad derecha y en la parte de arriba (encima de "Escala")
    lineas = agrupar_lineas(info["palabras"])
    escala_linea = next((l for l in lineas if normalizar(l["texto"]).startswith("ESCALA")), None)
    limite = escala_linea["top"] if escala_linea else info["alto"] * 0.15
    for l in lineas:
        if l["top"] < limite and l["x0"] > info["ancho"] * 0.5 and re.fullmatch(r"\d{1,4}", l["texto"].strip()):
            datos["calificacion"] = int(l["texto"].strip())

    norm = normalizar(texto)
    if "EMPRESAYACCIONISTAS" in norm:
        datos["tipo_reporte"] = "Empresa"
    elif "PERSONA" in norm[: len(norm) // 3]:
        datos["tipo_reporte"] = "Persona"
    return datos
