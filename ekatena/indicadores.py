"""Cálculo de los indicadores financieros a partir de las cifras del reporte.

Los indicadores se calculan con código (no con Claude) para que siempre den el mismo
resultado y se puedan auditar. Cada uno devuelve None si falta un dato o el divisor es 0.

    Indicador               Fórmula                                   De dónde sale
    ----------------------  ----------------------------------------  ---------------------------------
    liquidez_corriente      Activo circulante / Pasivo circulante     Balance General
    apalancamiento          Pasivo total / Capital contable           Balance General
    deuda_ebitda            Deuda financiera / EBITDA                 Balance + Estado de Resultados (*)
    dscr                    Flujo disponible / Servicio de deuda      EBITDA / pagos a financieras (**)
    cobertura_intereses     EBIT / Gastos por intereses               Estado de Resultados
    roa                     Utilidad neta / Activos                   Estado de Resultados + Balance
    roe                     Utilidad neta / Capital contable          Estado de Resultados + Balance
    ltv                     Saldo del crédito / Valor de la garantía  NO viene en el reporte: captura manual
    imor                    Cartera etapa 3 / Cartera total           Balance (solo entidades que dan crédito)

(*) EBITDA = Utilidad de la Operación + depreciación del año. El reporte no trae la
    depreciación del año; se estima como el aumento de la depreciación acumulada del
    Balance respecto al año anterior. Por eso el primer año no tiene EBITDA.
(**) Servicio de deuda = total pagado a instituciones financieras en los últimos 12 meses
    (tabla "Entidades Financieras" del reporte, sin aseguradoras). Solo se calcula para el
    último año. Flujo disponible = EBITDA de ese año.
"""


def _div(a, b):
    if a is None or b is None or b == 0:
        return None
    return a / b + 0.0     # + 0.0 evita que aparezca "-0.0"


def _suma(*valores):
    vals = [v for v in valores if v is not None]
    return sum(vals) if vals else None


def calcular_indicadores(resultado, saldo_credito=None, valor_garantia=None):
    """`resultado` = lo que devuelve financieros.extraer_cifras().

    Devuelve (indicadores, cifras_derivadas), ambos {nombre: {anio: valor}}.
    """
    cifras = resultado["cifras"]
    anios = resultado["anios"]

    def v(concepto, anio):
        return cifras.get(concepto, {}).get(anio)

    derivadas = {
        "deuda_financiera": {}, "gastos_intereses": {}, "depreciacion_acumulada": {},
        "depreciacion_anual": {}, "ebitda": {}, "cartera_total": {}, "cartera_deteriorada": {},
    }
    indicadores = {k: {} for k in (
        "liquidez_corriente", "apalancamiento", "deuda_ebitda", "dscr", "cobertura_intereses",
        "roa", "roe", "ltv", "imor",
    )}

    for anio in anios:
        # Deuda financiera: préstamos bancarios + instrumentos financieros (corto y largo plazo)
        # + pasivo por arrendamiento
        deuda = _suma(v("prestamos_bancarios", anio), v("instrumentos_financieros_cp", anio),
                      v("instrumentos_financieros_lp", anio), v("pasivo_arrendamiento", anio))
        derivadas["deuda_financiera"][anio] = deuda

        # Gastos por intereses: el mayor (en valor absoluto) de las tres formas en que aparece
        opciones = [
            abs(v("gastos_financieros", anio) or 0),
            abs(v("intereses_cargo_nacionales", anio) or 0) + abs(v("intereses_cargo_extranjeros", anio) or 0),
            abs(v("gastos_por_intereses", anio) or 0),
        ]
        derivadas["gastos_intereses"][anio] = max(opciones)

        dep = [v(c, anio) for c in ("depreciacion_construcciones", "depreciacion_maquinaria",
                                    "depreciacion_mobiliario", "depreciacion_computo",
                                    "depreciacion_transporte")]
        derivadas["depreciacion_acumulada"][anio] = (
            sum(abs(d) for d in dep if d is not None) if any(d is not None for d in dep) else None
        )

        # Cartera: formato con etapas (1, 2, 3) o el anterior (vigente / vencida)
        etapas = [v("cartera_etapa1", anio), v("cartera_etapa2", anio), v("cartera_etapa3", anio)]
        if any(e for e in etapas):
            derivadas["cartera_total"][anio] = sum(e or 0 for e in etapas)
            derivadas["cartera_deteriorada"][anio] = etapas[2] or 0
        else:
            vig, ven = v("cartera_vigente", anio), v("cartera_vencida", anio)
            derivadas["cartera_total"][anio] = _suma(vig, ven)
            derivadas["cartera_deteriorada"][anio] = ven

    for i, anio in enumerate(anios):
        anterior = anios[i - 1] if i > 0 else None
        acum, acum_ant = derivadas["depreciacion_acumulada"].get(anio), derivadas["depreciacion_acumulada"].get(anterior)
        dep_anual = None
        if acum is not None and acum_ant is not None:
            dep_anual = max(acum - acum_ant, 0.0)
        derivadas["depreciacion_anual"][anio] = dep_anual
        ebit = v("utilidad_operacion", anio)
        ebitda = ebit + dep_anual if ebit is not None and dep_anual is not None else None
        derivadas["ebitda"][anio] = ebitda

        indicadores["liquidez_corriente"][anio] = _div(v("activo_circulante", anio), v("pasivo_corto_plazo", anio))
        indicadores["apalancamiento"][anio] = _div(v("pasivo_total", anio), v("capital_contable", anio))
        # Con EBITDA negativo o cero, Deuda/EBITDA no tiene sentido: se deja vacío
        indicadores["deuda_ebitda"][anio] = (
            _div(derivadas["deuda_financiera"][anio], ebitda) if ebitda and ebitda > 0 else None
        )
        indicadores["cobertura_intereses"][anio] = _div(ebit, derivadas["gastos_intereses"][anio])
        indicadores["roa"][anio] = _div(v("utilidad_neta", anio), v("activo_total", anio))
        indicadores["roe"][anio] = _div(v("utilidad_neta", anio), v("capital_contable", anio))
        indicadores["imor"][anio] = _div(derivadas["cartera_deteriorada"][anio], derivadas["cartera_total"][anio])

    if anios:
        ultimo = anios[-1]
        indicadores["dscr"][ultimo] = _div(derivadas["ebitda"].get(ultimo), resultado.get("pagos_entidades_financieras"))
        indicadores["ltv"][ultimo] = _div(saldo_credito, valor_garantia)

    return indicadores, derivadas
