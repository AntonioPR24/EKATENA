"""Cifras de los estados financieros del reporte (Estado de Resultados y Balance General).

Los reportes siguen siempre la misma plantilla ("nuevo formato 2022 del SAT"): cada
renglón tiene un nombre fijo ("Total Circulantes", "Pasivo Total", "Utilidad Neta"...)
y una columna por año (2022, 2023, 2024, 2025) con su columna de %.

Por eso NO hace falta Claude para leerlas: se busca cada renglón por su nombre en el
OCR y se asigna cada importe al año cuya columna le queda encima. Después se comprueban
las sumas contables (Activo = Circulante + No circulante, etc.): si alguna no cuadra,
el documento se marca para revisar, porque significa que el OCR leyó mal algún número.

Las páginas pueden cambiar de número entre reportes (p. ej. si no hay página del IMPI),
así que cada página se identifica por su título, no por su número.
"""
import difflib
import re

from .deteccion import agrupar_lineas
from .pdf_ocr import normalizar

# concepto -> (sección, subsección, [nombres del renglón tal como aparecen en el reporte])
# sección: "resultados" o "balance"; subsección (solo balance): "activo", "pasivo", "capital"
CONCEPTOS = {
    # --- Estado de Resultados ---
    "ingreso_neto": ("resultados", None, ["Ingreso Neto"]),
    "gastos_por_intereses": ("resultados", None, ["Gastos por intereses"]),
    "utilidad_bruta": ("resultados", None, ["Utilidad Bruta"]),
    "gastos_operacion": ("resultados", None, ["Gastos de Operación"]),
    "utilidad_operacion": ("resultados", None, ["Utilidad de la Operación"]),       # EBIT
    "resultado_integral_financiamiento": ("resultados", None, ["Resultado Integral de Financiamiento"]),
    "intereses_cargo_nacionales": ("resultados", None, ["Intereses Devengados a Cargo Nacionales"]),
    "intereses_cargo_extranjeros": ("resultados", None, ["Intereses Devengados a Cargo de Extranjeros",
                                                         "Intereses Devengados a Cargo Extranjeros"]),
    "gastos_financieros": ("resultados", None, ["Gastos Financieros"]),
    "utilidad_antes_impuestos": ("resultados", None, ["Utilidad antes de Impuestos"]),
    "utilidad_neta": ("resultados", None, ["Utilidad Neta"]),                       # se toma la ÚLTIMA (la del total)
    # --- Balance General: activo ---
    "caja": ("balance", "activo", ["Caja y Equivalentes"]),
    "cartera_vigente": ("balance", "activo", ["Cartera de crédito vigente"]),
    "cartera_vencida": ("balance", "activo", ["Cartera de crédito vencida"]),
    "cartera_etapa1": ("balance", "activo", ["Cartera de crédito con riesgo de crédito etapa 1"]),
    "cartera_etapa2": ("balance", "activo", ["Cartera de crédito con riesgo de crédito etapa 2"]),
    "cartera_etapa3": ("balance", "activo", ["Cartera de crédito con riesgo de crédito etapa 3"]),
    "activo_circulante": ("balance", "activo", ["Total Circulantes"]),
    "activos_fijos": ("balance", "activo", ["Activos Fijos"]),
    "terrenos_construcciones": ("balance", "activo", ["Terrenos y Construcciones"]),
    "terrenos": ("balance", "activo", ["Terrenos"]),
    "construcciones": ("balance", "activo", ["Construcciones"]),
    "mejoras_inmuebles": ("balance", "activo", ["Mejoras a Inmuebles Arrendados"]),
    "depreciacion_construcciones": ("balance", "activo", ["Depreciación de Construcciones"]),
    # "Maquinaria y Equipo" aparece dos veces: 1.ª = subtotal del grupo, 2.ª = las máquinas
    "maquinaria_equipo": ("balance", "activo", ["Maquinaria y Equipo"]),
    "depreciacion_maquinaria": ("balance", "activo", ["Depreciación de maquinaria"]),
    "mobiliario": ("balance", "activo", ["Mobiliario y Equipo de Oficina"]),
    "depreciacion_mobiliario": ("balance", "activo", ["Depreciación de mobiliario y equipo"]),
    "equipo_computo": ("balance", "activo", ["Equipo de Computo"]),
    "depreciacion_computo": ("balance", "activo", ["Depreciación de equipo de computo"]),
    "equipo_transporte": ("balance", "activo", ["Equipo de Transporte"]),
    "depreciacion_transporte": ("balance", "activo", ["Depreciación de equipo de transporte"]),
    "activo_no_circulante": ("balance", "activo", ["Total No Circulantes"]),
    "activo_total": ("balance", "activo", ["Activo Total"]),
    # --- Balance General: pasivo ---
    "prestamos_bancarios": ("balance", "pasivo", ["Préstamos bancarios"]),
    "instrumentos_financieros_cp": ("balance", "pasivo", ["Instrumentos financieros"]),
    "pasivo_arrendamiento": ("balance", "pasivo", ["Pasivo por arrendamiento"]),
    "pasivo_corto_plazo": ("balance", "pasivo", ["Total Pasivo a Corto Plazo"]),
    "instrumentos_financieros_lp": ("balance", "pasivo", ["Instrumentos financieros a largo plazo"]),
    "pasivo_largo_plazo": ("balance", "pasivo", ["Total Pasivo a Largo Plazo"]),
    "pasivo_total": ("balance", "pasivo", ["Pasivo Total"]),
    # --- Balance General: capital ---
    "capital_contable": ("balance", "capital", ["Capital Contable"]),
    "pasivo_mas_capital": ("balance", "capital", ["Pasivo Más Capital Contable"]),
}

# Conceptos sin los cuales no se pueden calcular los indicadores principales
OBLIGATORIOS = [
    "utilidad_operacion", "utilidad_neta", "activo_circulante", "activo_total",
    "pasivo_corto_plazo", "pasivo_total", "capital_contable",
]

# Sumas que deben cuadrar: (resultado, [(signo, concepto), ...], descripción)
CUADRES = [
    ("activos_fijos", [(1, "terrenos_construcciones"), (1, "maquinaria_equipo_grupo")],
     "Activos Fijos = Terrenos y Construcciones + Maquinaria y Equipo"),
    ("terrenos_construcciones", [(1, "terrenos"), (1, "construcciones"), (1, "mejoras_inmuebles"),
                                 (1, "depreciacion_construcciones")],
     "Terrenos y Construcciones = Terrenos + Construcciones + Mejoras + su depreciación"),
    ("maquinaria_equipo_grupo", [(1, "maquinaria_equipo"), (1, "depreciacion_maquinaria"),
                                 (1, "mobiliario"), (1, "depreciacion_mobiliario"),
                                 (1, "equipo_computo"), (1, "depreciacion_computo"),
                                 (1, "equipo_transporte"), (1, "depreciacion_transporte")],
     "Maquinaria y Equipo = cada equipo + su depreciación (revisa las depreciaciones del EBITDA)"),
    ("activo_total", [(1, "activo_circulante"), (1, "activo_no_circulante")],
     "Activo Total = Total Circulantes + Total No Circulantes"),
    ("pasivo_total", [(1, "pasivo_corto_plazo"), (1, "pasivo_largo_plazo")],
     "Pasivo Total = Pasivo a Corto Plazo + Pasivo a Largo Plazo"),
    ("pasivo_mas_capital", [(1, "pasivo_total"), (1, "capital_contable")],
     "Pasivo Más Capital = Pasivo Total + Capital Contable"),
    ("utilidad_operacion", [(1, "utilidad_bruta"), (-1, "gastos_operacion")],
     "Utilidad de la Operación = Utilidad Bruta - Gastos de Operación"),
    ("utilidad_antes_impuestos", [(1, "utilidad_operacion"), (1, "resultado_integral_financiamiento")],
     "Utilidad antes de Impuestos = Utilidad de la Operación + Resultado Integral de Financiamiento"),
]

_NOMBRES_NORM = {
    concepto: [normalizar(n) for n in nombres] for concepto, (_, _, nombres) in CONCEPTOS.items()
}


# Renglones reales del reporte que se parecen mucho a un concepto pero NO lo son
_RENGLONES_PARECIDOS = {normalizar(n) for n in [
    "Intereses Devengados a Favor Nacionales", "Intereses Devengados a Favor Extranjeros",
    "Intereses Moratorios a Cargo Nacionales", "Intereses Moratorios a Cargo Extranjeros",
]}


# ----------------------------------------------------------------------------------------
# Lectura de importes
# ----------------------------------------------------------------------------------------
_IMPORTE = re.compile(r"^([-–—~]?)[\$S§]?([-–—]?)(\d[\d,.]*)$")


def leer_importe(token):
    """'$1,234.00' -> 1234.0 ; '-$14,388,423.00' -> -14388423.0 ; '12.5%' -> None."""
    t = token.strip().replace(" ", "")
    if "%" in t or not t:
        return None
    m = _IMPORTE.match(t)
    if not m:
        return None
    cuerpo = m.group(3)
    negativo = bool(m.group(1) or m.group(2))
    # En el reporte todos los importes llevan "$" ("$1,234.00" / "-$1,234.00"). Si el OCR
    # no vio el "$", casi siempre es porque lo leyó como un 5: "-51,234.00" -> -1,234.00
    if not re.search(r"[\$S§]", t) and cuerpo.startswith("5") and len(cuerpo) > 1 and cuerpo[1].isdigit():
        cuerpo = cuerpo[1:]
    digitos = re.sub(r"\D", "", cuerpo)
    if not digitos:
        return None
    if re.search(r"[.,]\d{2}$", cuerpo):          # termina en centavos
        valor = int(digitos) / 100
    else:
        valor = float(int(digitos))
    return -valor if negativo else valor


def lectura_alternativa(token):
    """Otra lectura posible de un importe: el OCR a veces lee "$0.00" como "$50.00"
    (el "$" se convierte en "$5"). Devuelve el valor sin ese 5, o None si no aplica.
    Solo se usa si con ella cuadran las sumas del reporte (ver reparar_cifras)."""
    t = token.strip().replace(" ", "")
    m = _IMPORTE.match(t)
    if not m or not re.search(r"[\$S§]", t):
        return None
    cuerpo = m.group(3)
    if cuerpo.startswith("5") and len(cuerpo) > 1 and cuerpo[1].isdigit():
        return leer_importe(t.replace(cuerpo, cuerpo[1:], 1))
    return None


def _es_importe(token):
    """Importe de tabla: lleva "$" o centavos (".00"). Así "etapa 1" no se toma como importe."""
    t = token.strip()
    return leer_importe(t) is not None and ("$" in t or re.search(r"[.,]\d{2}$", t) is not None)


def _es_anio(token):
    return re.fullmatch(r"20\d{2}", token.strip()) is not None


# ----------------------------------------------------------------------------------------
# Recorrido de las páginas
# ----------------------------------------------------------------------------------------
def _seccion_de_pagina(lineas, alto):
    """Identifica la página por su título (en el primer cuarto de la página)."""
    titulo = normalizar(" ".join(l["texto"] for l in lineas if l["top"] < alto * 0.2))
    if "ESTADODERESULTADOS" in titulo:
        return "resultados"
    if "BALANCEGENERAL" in titulo:
        return "balance"
    if "ENTIDADESFINANCIERAS" in titulo or "INSTITUCIONESFINANCIERAS" in titulo:
        return "entidades"
    return None


def _separar_linea(linea):
    """Divide una línea de tabla en (nombre_del_renglón, [(token, x_centro), ...])."""
    nombre, valores = [], []
    for p in linea["palabras"]:
        t = p["texto"].strip()
        es_valor = _es_importe(t) or "%" in t or t in {"$", "-$"} or _es_anio(t)
        if es_valor or valores:
            valores.append((t, (p["x0"] + p["x1"]) / 2, p["x1"]))
        else:
            nombre.append(t)
    return " ".join(nombre), valores


def _asignar_anios(valores, columnas):
    """Asigna los importes de un renglón a los años de las columnas.

    columnas: lista de (etiqueta, x_centro) del encabezado, p. ej. [("2022", 330), ("%", 385), ...]
    Devuelve {anio: token_del_importe}.
    """
    anios = [int(e) for e, _ in columnas if _es_anio(e)]
    importes = [(t, x) for t, x, _ in valores if _es_importe(t)]
    if not anios or not importes:
        return {}
    # Caso normal: un importe por año, en orden. Los años son consecutivos, así que
    # si el OCR no leyó uno del encabezado (2022 % __ % 2024 % 2025) se completa.
    todos = list(range(min(anios), max(anios) + 1))
    if len(importes) == len(todos):
        return {a: t for a, (t, _) in zip(todos, importes)}
    # Si falta o sobra alguno: cada importe va a la columna más cercana (descartando los de %)
    resultado = {}
    for t, x in importes:
        etiqueta, _ = min(columnas, key=lambda c: abs(c[1] - x))
        if _es_anio(etiqueta):
            resultado.setdefault(int(etiqueta), t)
    return resultado


def _buscar_concepto(nombre_norm, seccion, subseccion):
    """Concepto al que corresponde el nombre de un renglón (o None).

    Primero busca el nombre exacto; si no hay, uno casi igual (errores de 1-2 letras del OCR)."""
    candidatos = [
        c for c, (sec, sub, _) in CONCEPTOS.items()
        if sec == seccion and (sec != "balance" or sub == subseccion)
    ]
    for c in candidatos:
        if nombre_norm in _NOMBRES_NORM[c]:
            return c
    if nombre_norm in _RENGLONES_PARECIDOS:
        return None
    mejor, puntaje = None, 0.0
    for c in candidatos:
        for objetivo in _NOMBRES_NORM[c]:
            if len(objetivo) >= 12:
                r = difflib.SequenceMatcher(None, nombre_norm, objetivo).ratio()
                if r > puntaje:
                    mejor, puntaje = c, r
    return mejor if puntaje >= 0.96 else None


def extraer_cifras(paginas):
    """Lee los estados financieros. Devuelve un dict:
        {
          "anios": [2022, 2023, 2024, 2025],
          "cifras": {concepto: {anio: valor}},
          "pagos_entidades_financieras": total pagado a financieras (últimos 12 meses, sin
                                         aseguradoras) o None,
          "pagos_aseguradoras": lo pagado a aseguradoras (no cuenta como deuda),
          "reparaciones": importes corregidos con las sumas del reporte,
          "paginas": {"resultados": [8, 9], "balance": [10, ...], "entidades": [18]},
        }
    Si el reporte no trae estados financieros (p. ej. personas físicas), "cifras" queda vacío.
    """
    ocurrencias = {c: [] for c in CONCEPTOS}   # cada vez que aparece el renglón
    anios_vistos = set()
    paginas_por_seccion = {"resultados": [], "balance": [], "entidades": []}
    pagos_financieras = pagos_seguros = None

    subseccion = "activo"
    for n in sorted(paginas):
        info = paginas[n]
        lineas = agrupar_lineas(info["palabras"])
        seccion = _seccion_de_pagina(lineas, info["alto"])
        if not seccion:
            continue
        paginas_por_seccion[seccion].append(n)

        if seccion == "entidades":
            total, seguros = _pagos_entidades(lineas)
            if total is not None:
                pagos_financieras = (pagos_financieras or 0) + total
            if seguros is not None:
                pagos_seguros = (pagos_seguros or 0) + seguros
            continue

        columnas = None
        for linea in lineas:
            nombre, valores = _separar_linea(linea)
            nombre_norm = normalizar(nombre)

            # Encabezado de tabla: "Activos 2022 % 2023 % 2024 % 2025"
            if sum(1 for t, _, _ in valores if _es_anio(t)) >= 2:
                columnas = [(t, x) for t, x, _ in valores if _es_anio(t) or "%" in t]
                anios_vistos.update(int(t) for t, _, _ in valores if _es_anio(t))
                if seccion == "balance":
                    if nombre_norm.startswith("PASIVO"):
                        subseccion = "pasivo"
                    elif nombre_norm.startswith("CAPITAL"):
                        subseccion = "capital"
                    elif nombre_norm.startswith("ACTIVO"):
                        subseccion = "activo"
                continue
            if not columnas or not nombre_norm:
                continue

            concepto = _buscar_concepto(nombre_norm, seccion, subseccion)
            if concepto:
                por_anio = _asignar_anios(valores, columnas)
                # "Utilidad Neta" aparece dos veces: la última es la del total
                if por_anio:
                    ocurrencias[concepto].append(por_anio)

    elegidos = {c: occ[0] for c, occ in ocurrencias.items() if occ}
    # "Utilidad Neta" aparece dos veces: la última es la del total
    if ocurrencias["utilidad_neta"]:
        elegidos["utilidad_neta"] = ocurrencias["utilidad_neta"][-1]
    # "Maquinaria y Equipo": la 1.ª es el subtotal del grupo y la 2.ª las máquinas
    occ = ocurrencias["maquinaria_equipo"]
    if occ:
        elegidos["maquinaria_equipo_grupo"] = occ[0]
        if len(occ) >= 2:
            elegidos["maquinaria_equipo"] = occ[1]
        else:
            del elegidos["maquinaria_equipo"]

    cifras, alternativas = {}, {}
    for concepto, tokens in elegidos.items():
        cifras[concepto] = {a: leer_importe(t) for a, t in tokens.items()}
        for a, t in tokens.items():
            alt = lectura_alternativa(t)
            if alt is not None:
                alternativas.setdefault(concepto, {})[a] = alt

    resultado = {
        "anios": sorted(anios_vistos),
        "cifras": cifras,
        "pagos_entidades_financieras": pagos_financieras,
        "pagos_aseguradoras": pagos_seguros,
        "paginas": paginas_por_seccion,
    }
    resultado["reparaciones"] = reparar_cifras(resultado, alternativas)
    return resultado


# En "Entidades Financieras" también salen aseguradoras: sus pagos son primas de seguro,
# no servicio de deuda, así que no se suman para el DSCR.
ASEGURADORAS = ["SEGURO", "ASEGURADORA", "FIANZA", "AXA", "QUALITAS", "METLIFE", "HDI", "CHUBB",
                "CARDIF", "GNP", "MAPFRE", "ZURICH", "ALLIANZ", "INBURSA SEGUROS", "BANORTE SEGUROS"]


def _es_aseguradora(nombre):
    n = normalizar(nombre)
    return any(normalizar(a) in n for a in ASEGURADORAS)


def _pagos_entidades(lineas):
    """Suma la columna "Pago Total" de la tabla "Entidades Financieras".

    Devuelve (total_financieras, total_aseguradoras)."""
    x_pago_total = None
    en_tabla = False
    total = seguros = None
    for linea in lineas:
        norm = normalizar(linea["texto"])
        if norm.startswith("ENTIDADESFINANCIERAS"):
            en_tabla = True
            continue
        if "PAGOTOTAL" in norm:
            en_tabla = True
            # posición x de la palabra "Total" que va después de "Pago"
            pals = linea["palabras"]
            for i in range(len(pals) - 1):
                if normalizar(pals[i]["texto"]) == "PAGO" and normalizar(pals[i + 1]["texto"]) == "TOTAL":
                    x_pago_total = (pals[i]["x0"] + pals[i + 1]["x1"]) / 2
            continue
        if not en_tabla:
            continue
        # Importes con centavos (Pago Promedio y Pago Total); se toma el de la columna Pago Total
        importes = [
            (leer_importe(p["texto"]), (p["x0"] + p["x1"]) / 2)
            for p in linea["palabras"]
            if "$" in p["texto"] and leer_importe(p["texto"]) is not None
        ]
        # (a veces el OCR junta dos renglones en una línea: se suman todos los de la columna)
        if x_pago_total is not None:
            pagos = [abs(v) for v, x in importes if abs(x - x_pago_total) < 60]
        elif len(importes) >= 3:
            # Sin encabezado y con dos renglones juntos: Promedio, Promedio, Total, Total
            pagos = [abs(v) for v, _ in importes[len(importes) // 2:]]
        else:
            # Sin encabezado: el Pago Total es el último importe con "$" del renglón
            pagos = [abs(importes[-1][0])] if importes else []
        if not pagos:
            continue
        nombre, _ = _separar_linea(linea)
        if len(pagos) == 1 and _es_aseguradora(nombre):
            seguros = (seguros or 0) + pagos[0]
        else:
            total = (total or 0) + sum(pagos)
    if total is None and seguros is not None:
        total = 0.0
    return total, seguros


# ----------------------------------------------------------------------------------------
# Revisión y reparación
# ----------------------------------------------------------------------------------------
def _cuadra(cifras, anio, total, partes):
    """True/False si la suma cuadra, None si falta algún dato."""
    if anio not in cifras.get(total, {}) or any(anio not in cifras.get(c, {}) for _, c in partes):
        return None
    esperado = sum(s * cifras[c][anio] for s, c in partes)
    leido = cifras[total][anio]
    return abs(esperado - leido) <= 1.0          # son pesos exactos: solo se tolera redondeo


def reparar_cifras(resultado, alternativas):
    """Si una suma no cuadra, prueba las lecturas alternativas de sus importes ("$50.00" ->
    "$0.00") y las acepta SOLO si con ellas la suma cuadra exacto. Modifica resultado["cifras"]
    y devuelve la lista de cambios hechos (para que quede registro)."""
    from itertools import combinations

    cifras = resultado["cifras"]
    cambios = []
    for anio in resultado["anios"]:
        for total, partes, descripcion in CUADRES:
            if _cuadra(cifras, anio, total, partes) is not False:
                continue
            involucrados = [c for c in [total] + [c for _, c in partes]
                            if anio in alternativas.get(c, {})]
            arreglado = False
            for k in range(1, len(involucrados) + 1):
                for grupo in combinations(involucrados, k):
                    originales = {c: cifras[c][anio] for c in grupo}
                    for c in grupo:
                        cifras[c][anio] = alternativas[c][anio]
                    if _cuadra(cifras, anio, total, partes):
                        for c in grupo:
                            cambios.append(f"{anio} {c}: {originales[c]:,.2f} -> {cifras[c][anio]:,.2f}")
                            del alternativas[c][anio]
                        arreglado = True
                        break
                    for c, v in originales.items():     # no cuadró: se deja como estaba
                        cifras[c][anio] = v
                if arreglado:
                    break
    return cambios

def revisar_cifras(resultado):
    """Devuelve una lista de problemas (vacía si todo cuadra)."""
    cifras = resultado["cifras"]
    if not cifras:
        return ["El reporte no trae Estado de Resultados ni Balance General."]
    problemas = []
    for anio in resultado["anios"]:
        faltan = [c for c in OBLIGATORIOS if anio not in cifras.get(c, {})]
        if faltan:
            problemas.append(f"{anio}: no se leyó {', '.join(faltan)}")
        for total, partes, descripcion in CUADRES:
            if _cuadra(cifras, anio, total, partes) is False:
                esperado = sum(s * cifras[c][anio] for s, c in partes)
                leido = cifras[total][anio]
                problemas.append(
                    f"{anio}: no cuadra {descripcion} (leído {leido:,.2f}, suma {esperado:,.2f})"
                )
    return problemas
