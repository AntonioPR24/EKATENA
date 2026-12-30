"""Lee del reporte ORIGINAL (antes de censurar) el número de reporte y las cifras
financieras, calcula los indicadores y guarda todo en la base de datos.

Se llama desde la Sección 2 con el OCR que ya se hizo para censurar, así que no
cuesta tiempo extra ni se envía nada a internet.
"""
from . import base_datos as bd
from .financieros import extraer_cifras, revisar_cifras
from .reporte import extraer_cabecera


def analizar_reporte(con, doc_id, paginas):
    """`paginas` = resultado de pdf_ocr.palabras_por_pagina() del PDF original.

    Devuelve un resumen:
        {"cabecera": {...}, "duplicado_de": "DOC-..." o None, "anios": [...],
         "problemas": [...], "reparaciones": [...], "indicadores": {...}}
    """
    cabecera = extraer_cabecera(paginas)
    bd.guardar_cabecera(con, doc_id, cabecera)
    duplicado = bd.otro_documento_con_reporte(con, doc_id, cabecera["numero_reporte"])

    # Si algo falla al leer las cifras, el número de reporte ya quedó guardado
    try:
        resultado = extraer_cifras(paginas)
        problemas = revisar_cifras(resultado)
        bd.guardar_cifras(con, doc_id, resultado, problemas)
        indicadores = bd.actualizar_indicadores(con, doc_id)
    except Exception as e:
        con.rollback()
        resultado, indicadores = {"anios": []}, {}
        problemas = [f"error al leer las cifras financieras: {e}"]
        con.execute("UPDATE documentos SET revision_financiera=? WHERE id=?", ("REVISAR: " + problemas[0], doc_id))
        con.commit()

    return {
        "cabecera": cabecera,
        "duplicado_de": duplicado,
        "anios": resultado["anios"],
        "problemas": problemas,
        "reparaciones": resultado.get("reparaciones", []),
        "pagos_aseguradoras": resultado.get("pagos_aseguradoras"),
        "indicadores": indicadores,
    }


NOMBRES_INDICADORES = {
    "liquidez_corriente": "Liquidez corriente",
    "apalancamiento": "Apalancamiento",
    "deuda_ebitda": "Deuda/EBITDA",
    "dscr": "DSCR",
    "cobertura_intereses": "Cobertura de intereses",
    "roa": "ROA",
    "roe": "ROE",
    "ltv": "LTV",
    "imor": "IMOR",
}
PORCENTAJES = {"roa", "roe", "ltv", "imor"}


def formato_indicador(nombre, valor):
    if valor is None:
        return "-"
    if nombre in PORCENTAJES:
        return f"{valor * 100:.1f}%"
    return f"{valor:.2f}"
