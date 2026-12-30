"""Sección 1: base de datos SQLite con los documentos escaneados.

Cada PDF recibe un ID propio (DOC-000001, DOC-000002, ...) y se guarda su estado:
    registrado -> censurado -> extraido
o "revisar" si algo necesita que una persona lo mire.
"""
import hashlib
import json
import os
import sqlite3
from datetime import datetime

ESQUEMA = """
CREATE TABLE IF NOT EXISTS documentos (
    num               INTEGER PRIMARY KEY AUTOINCREMENT,
    id                TEXT UNIQUE,              -- DOC-000001
    nombre_archivo    TEXT NOT NULL,            -- nombre original del escaneado
    ruta_original     TEXT NOT NULL,
    hash_sha256       TEXT UNIQUE NOT NULL,     -- evita registrar dos veces el mismo PDF
    paginas           INTEGER,
    fecha_registro    TEXT NOT NULL,
    estado            TEXT NOT NULL DEFAULT 'registrado',
    empresa           TEXT,                     -- nombre detectado (solo se guarda aquí, en local)
    ruta_censurado    TEXT,
    zonas_censuradas  INTEGER,
    fecha_censura     TEXT,
    fecha_extraccion  TEXT,
    datos_json        TEXT,                     -- todo lo que extrajo Claude, en JSON
    notas             TEXT
);

-- Cifras leídas de los estados financieros: una fila por concepto y año.
-- anio = 0 se usa para datos de "últimos 12 meses" (pagos a instituciones financieras).
CREATE TABLE IF NOT EXISTS cifras_financieras (
    documento_id  TEXT NOT NULL REFERENCES documentos(id),
    anio          INTEGER NOT NULL,
    concepto      TEXT NOT NULL,
    valor         REAL,
    origen        TEXT,                     -- 'ocr' (leído) o 'calculado'
    PRIMARY KEY (documento_id, anio, concepto)
);

-- Indicadores calculados: una fila por indicador y año
CREATE TABLE IF NOT EXISTS indicadores (
    documento_id  TEXT NOT NULL REFERENCES documentos(id),
    anio          INTEGER NOT NULL,
    indicador     TEXT NOT NULL,
    valor         REAL,
    PRIMARY KEY (documento_id, anio, indicador)
);

-- Datos del crédito que NO vienen en el reporte (para el LTV); se capturan a mano
CREATE TABLE IF NOT EXISTS datos_credito (
    documento_id    TEXT PRIMARY KEY REFERENCES documentos(id),
    saldo_credito   REAL,
    valor_garantia  REAL,
    fecha           TEXT
);

CREATE TABLE IF NOT EXISTS datos_extraidos (
    documento_id  TEXT NOT NULL REFERENCES documentos(id),
    campo         TEXT NOT NULL,
    valor         TEXT,
    PRIMARY KEY (documento_id, campo)
);
"""


# Columnas añadidas después de la primera versión (se agregan solas a bases de datos viejas)
COLUMNAS_NUEVAS = [
    "empresa",
    "numero_reporte",         # EKT-XXXXXXXXXX, leído del PDF original antes de censurar
    "coincidencias_id",       # en cuántas páginas se leyó el mismo número (p. ej. 18/18)
    "tipo_reporte",           # Empresa / Persona
    "fecha_reporte",
    "fecha_creacion",
    "fecha_ultima_actualizacion",
    "calificacion",
    "escala",
    "revision_financiera",    # OK, o la lista de sumas que no cuadraron
]


def _ahora():
    return datetime.now().isoformat(timespec="seconds")


def conectar(ruta_db):
    con = sqlite3.connect(ruta_db)
    con.row_factory = sqlite3.Row
    con.executescript(ESQUEMA)
    # Bases de datos creadas con una versión anterior: añadir columnas nuevas
    columnas = {f["name"] for f in con.execute("PRAGMA table_info(documentos)")}
    for columna in COLUMNAS_NUEVAS:
        if columna not in columnas:
            con.execute(f"ALTER TABLE documentos ADD COLUMN {columna} TEXT")
    con.commit()
    return con


def hash_archivo(ruta):
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for bloque in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloque)
    return h.hexdigest()


def registrar_documento(con, ruta_pdf, paginas=None):
    """Registra un PDF y devuelve (id, es_nuevo). Si ya estaba registrado, devuelve su ID."""
    h = hash_archivo(ruta_pdf)
    fila = con.execute("SELECT id FROM documentos WHERE hash_sha256 = ?", (h,)).fetchone()
    if fila:
        return fila["id"], False

    cur = con.execute(
        "INSERT INTO documentos (nombre_archivo, ruta_original, hash_sha256, paginas, fecha_registro) "
        "VALUES (?, ?, ?, ?, ?)",
        (os.path.basename(ruta_pdf), os.path.abspath(ruta_pdf), h, paginas, _ahora()),
    )
    doc_id = f"DOC-{cur.lastrowid:06d}"
    con.execute("UPDATE documentos SET id = ? WHERE num = ?", (doc_id, cur.lastrowid))
    con.commit()
    return doc_id, True


def documentos_en_estado(con, estado):
    return con.execute(
        "SELECT * FROM documentos WHERE estado = ? ORDER BY num", (estado,)
    ).fetchall()


def marcar_censurado(con, doc_id, ruta_censurado, zonas):
    con.execute(
        "UPDATE documentos SET estado='censurado', ruta_censurado=?, zonas_censuradas=?, "
        "fecha_censura=?, notas=NULL WHERE id=?",
        (os.path.abspath(ruta_censurado), zonas, _ahora(), doc_id),
    )
    con.commit()


def guardar_empresa(con, doc_id, empresa):
    con.execute("UPDATE documentos SET empresa=? WHERE id=?", (empresa, doc_id))
    con.commit()


def marcar_revisar(con, doc_id, motivo, ruta_censurado=None, zonas=None):
    con.execute(
        "UPDATE documentos SET estado='revisar', notas=?, "
        "ruta_censurado=COALESCE(?, ruta_censurado), zonas_censuradas=COALESCE(?, zonas_censuradas) "
        "WHERE id=?",
        (motivo, os.path.abspath(ruta_censurado) if ruta_censurado else None, zonas, doc_id),
    )
    con.commit()


def aprobar_censura(con, doc_id):
    """Después de revisar a mano un PDF censurado marcado como 'revisar', lo deja listo para Claude."""
    fila = con.execute("SELECT ruta_censurado FROM documentos WHERE id=?", (doc_id,)).fetchone()
    if not fila or not fila["ruta_censurado"]:
        raise ValueError(f"{doc_id} no tiene un PDF censurado todavía.")
    con.execute(
        "UPDATE documentos SET estado='censurado', fecha_censura=?, notas='aprobado manualmente' "
        "WHERE id=?",
        (_ahora(), doc_id),
    )
    con.commit()


def reiniciar(con, doc_id):
    """Vuelve a poner un documento como 'registrado' para repetir la censura."""
    con.execute("UPDATE documentos SET estado='registrado', notas=NULL WHERE id=?", (doc_id,))
    con.commit()


def guardar_extraccion(con, doc_id, datos):
    con.execute(
        "UPDATE documentos SET estado='extraido', fecha_extraccion=?, datos_json=?, notas=NULL "
        "WHERE id=?",
        (_ahora(), json.dumps(datos, ensure_ascii=False), doc_id),
    )
    con.executemany(
        "INSERT OR REPLACE INTO datos_extraidos (documento_id, campo, valor) VALUES (?, ?, ?)",
        [(doc_id, k, None if v is None else str(v)) for k, v in datos.items()],
    )
    con.commit()


def tabla_documentos(con):
    """Lista resumida de todos los documentos (para mostrar en el notebook)."""
    return con.execute(
        "SELECT id, numero_reporte, nombre_archivo, empresa, estado, paginas, zonas_censuradas, "
        "fecha_registro, notas FROM documentos ORDER BY num"
    ).fetchall()


# ----------------------------------------------------------------------------------------
# Número de reporte, cifras financieras e indicadores
# ----------------------------------------------------------------------------------------
def guardar_cabecera(con, doc_id, datos):
    """Guarda número de reporte, fechas, calificación, etc. (ver reporte.extraer_cabecera)."""
    campos = [c for c in datos if c in COLUMNAS_NUEVAS]
    if not campos:
        return
    con.execute(
        f"UPDATE documentos SET {', '.join(c + '=?' for c in campos)} WHERE id=?",
        [None if datos[c] is None else str(datos[c]) for c in campos] + [doc_id],
    )
    con.commit()


def otro_documento_con_reporte(con, doc_id, numero_reporte):
    """ID de otro documento ya registrado con el mismo número de reporte (o None)."""
    if not numero_reporte:
        return None
    fila = con.execute(
        "SELECT id FROM documentos WHERE numero_reporte=? AND id<>? ORDER BY num LIMIT 1",
        (numero_reporte, doc_id),
    ).fetchone()
    return fila["id"] if fila else None


def guardar_cifras(con, doc_id, resultado, problemas):
    """Guarda lo que devuelve financieros.extraer_cifras() y el resultado de la revisión."""
    con.execute("DELETE FROM cifras_financieras WHERE documento_id=?", (doc_id,))
    filas = [
        (doc_id, anio, concepto, valor, "ocr")
        for concepto, por_anio in resultado["cifras"].items()
        for anio, valor in por_anio.items()
    ]
    if resultado.get("pagos_entidades_financieras") is not None:
        filas.append((doc_id, 0, "pagos_entidades_financieras_12m", resultado["pagos_entidades_financieras"], "ocr"))
    if resultado.get("pagos_aseguradoras") is not None:
        filas.append((doc_id, 0, "pagos_aseguradoras_12m", resultado["pagos_aseguradoras"], "ocr"))
    con.executemany(
        "INSERT INTO cifras_financieras (documento_id, anio, concepto, valor, origen) VALUES (?,?,?,?,?)", filas
    )
    revision = "OK" if not problemas else "REVISAR: " + " | ".join(problemas)
    if resultado.get("reparaciones"):
        revision += " (corregido con las sumas del reporte: " + "; ".join(resultado["reparaciones"]) + ")"
    con.execute("UPDATE documentos SET revision_financiera=? WHERE id=?", (revision, doc_id))
    con.commit()


def cargar_cifras(con, doc_id):
    """Lee de la base de datos las cifras de un documento, en el mismo formato que
    financieros.extraer_cifras()."""
    cifras, pagos = {}, None
    for f in con.execute(
        "SELECT anio, concepto, valor FROM cifras_financieras WHERE documento_id=? AND origen='ocr'", (doc_id,)
    ):
        if f["anio"] == 0:
            if f["concepto"] == "pagos_entidades_financieras_12m":
                pagos = f["valor"]
        else:
            cifras.setdefault(f["concepto"], {})[f["anio"]] = f["valor"]
    anios = sorted({a for por_anio in cifras.values() for a in por_anio})
    return {"anios": anios, "cifras": cifras, "pagos_entidades_financieras": pagos}


def guardar_datos_credito(con, doc_id, saldo_credito, valor_garantia):
    con.execute(
        "INSERT OR REPLACE INTO datos_credito (documento_id, saldo_credito, valor_garantia, fecha) "
        "VALUES (?,?,?,?)",
        (doc_id, saldo_credito, valor_garantia, _ahora()),
    )
    con.commit()


def actualizar_indicadores(con, doc_id):
    """(Re)calcula los indicadores de un documento con las cifras guardadas y los datos
    del crédito (si se capturaron). Devuelve {indicador: {anio: valor}}."""
    from .indicadores import calcular_indicadores

    resultado = cargar_cifras(con, doc_id)
    credito = con.execute(
        "SELECT saldo_credito, valor_garantia FROM datos_credito WHERE documento_id=?", (doc_id,)
    ).fetchone()
    indicadores, derivadas = calcular_indicadores(
        resultado,
        saldo_credito=credito["saldo_credito"] if credito else None,
        valor_garantia=credito["valor_garantia"] if credito else None,
    )
    con.execute("DELETE FROM indicadores WHERE documento_id=?", (doc_id,))
    con.execute("DELETE FROM cifras_financieras WHERE documento_id=? AND origen='calculado'", (doc_id,))
    con.executemany(
        "INSERT INTO indicadores (documento_id, anio, indicador, valor) VALUES (?,?,?,?)",
        [(doc_id, a, k, val) for k, por_anio in indicadores.items() for a, val in por_anio.items()],
    )
    con.executemany(
        "INSERT INTO cifras_financieras (documento_id, anio, concepto, valor, origen) VALUES (?,?,?,?,?)",
        [(doc_id, a, k, val, "calculado") for k, por_anio in derivadas.items() for a, val in por_anio.items()],
    )
    con.commit()
    return indicadores


def tabla_indicadores(con):
    """Una fila por documento y año, con una columna por indicador."""
    filas = con.execute(
        "SELECT d.id, d.numero_reporte, i.anio, i.indicador, i.valor "
        "FROM indicadores i JOIN documentos d ON d.id = i.documento_id ORDER BY d.num, i.anio"
    ).fetchall()
    tabla = {}
    for f in filas:
        clave = (f["id"], f["numero_reporte"], f["anio"])
        tabla.setdefault(clave, {})[f["indicador"]] = f["valor"]
    return [
        {"documento": k[0], "numero_reporte": k[1], "anio": k[2], **v} for k, v in tabla.items()
    ]
