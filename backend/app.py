import collections
import hashlib
import os
import re
import heapq
from datetime import date, datetime, timezone
from itertools import zip_longest
from typing import Annotated, Literal
from urllib.parse import quote
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from pymysql import MySQLError
from fastapi.responses import JSONResponse, Response, FileResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pypdf.errors import PdfReadError

from lectura import TIPOS, TIPOS_RECONOCIDOS, TITULOS_CON_NUMERO_SUELTO, anio_minimo_archivo, buscar_faltantes, completar_desde_archivo, completar_numero_junto_al_titulo, desempatar_numero, leer_pdf, normalizar, sugerir, tesseract_ejecutable, texto_ilegible
from repositorio_mysql import MySQL, PDFNoEncontrado
from mysql_db import conexion, mensaje_mysql
from usuarios import identidad, ip_cliente, router as usuarios_router
from gestion import router as gestion_router
from integracion import auditar, DIRECCION_IP
from catalogo import asegurar_tipo, tipo_canonico, tipos_activos
from busqueda import consulta_booleana, indice_suficiente
from pydantic import field_validator
from cargas import router as cargas_router, iniciar_trabajador
from respaldos import iniciar_respaldos_automaticos
from nombres import nombre_desde_ficha, sugerencia_nombre, validar_nombre
import ia
from panel import router as panel_router
from operaciones import router as operaciones_router
from starlette.concurrency import run_in_threadpool

repo = MySQL()
app = FastAPI(title="Archivo Digital de Gerencia", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(usuarios_router)
app.include_router(gestion_router)
app.include_router(cargas_router)
app.include_router(ia.router)
app.include_router(operaciones_router)
app.include_router(panel_router)


@app.middleware('http')
async def comprobar_base(request, call_next):
    if request.url.path.startswith('/api/'):
        try:
            await run_in_threadpool(repo.preparar)
        except MySQLError as error:
            return JSONResponse(status_code=503, content={'detail': mensaje_mysql(error)}, headers={'Retry-After': '5'})
    return await call_next(request)


@app.on_event('startup')
def arrancar_cola():
    if os.getenv('MYSQL_USER', 'root') == 'root' and not os.getenv('MYSQL_PASSWORD'):
        import logging
        logging.getLogger('archivo').warning('El sistema se conecta a MySQL como root sin contraseña. '
                                             'Crea un usuario propio con crear_usuario_mysql.sql.')
    if os.getenv('ARCHIVO_TRABAJADOR', '1') == '1':
        app.state.detener_cola = iniciar_trabajador(cargar)
        app.state.detener_respaldos = iniciar_respaldos_automaticos()
        app.state.detener_ia = ia.iniciar_trabajador()


@app.on_event('shutdown')
def detener_cola():
    if hasattr(app.state, 'detener_cola'):
        app.state.detener_cola.set()
        app.state.detener_respaldos.set()
        app.state.detener_ia.set()
MAX_PDF = 20 * 1024 * 1024
ANIO_MINIMO = 1900


def anio_maximo():
    # Se admite el año siguiente para documentos con fecha programada; nada más allá.
    return date.today().year + 1


def validar_anio(valor):
    # El archivo empieza en ARCHIVO_ANIO_MINIMO (2023): un año anterior es un error de lectura o de escritura.
    if not anio_minimo_archivo() <= valor <= anio_maximo():
        raise ValueError(f'El año debe estar entre {anio_minimo_archivo()} y {anio_maximo()}.')
    return valor
PERMISOS = {
    "consulta": {"leer"},
    "registro": {"leer", "cargar"},
    "revisor": {"leer", "cargar", "aprobar"},
    "admin": {"leer", "cargar", "aprobar"},
}


class Ficha(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    tipo: str
    # «S/N»: documentos que no llevan número (declaraciones juradas, órdenes con el número cortado en el escaneo).
    numero: str = Field(pattern=r"^(?:\d{1,8}(?:-[A-Za-z]{1,4})?|S/N)$")
    anio: int = Field(ge=1900, le=9999)
    siglas: str = Field(default="", pattern=r"^[\w./-]{0,60}$")
    fecha: date | None = None
    asunto: str = Field(min_length=1, max_length=500)
    remitente: str = Field(default="", max_length=500)
    destinatario: str = Field(default="", max_length=2000)  # Cartas múltiples: varias personas separadas por «; ».
    presentado_por: str = Field(default="", max_length=500)
    movimiento: Literal["Recibido", "Emitido"]
    ubicacion_fisica: str = Field(default="", max_length=200)
    version: int | None = Field(default=None, ge=0, exclude=True)
    observacion: str = Field(default='', max_length=2000, exclude=True)
    confirmar_discrepancia: bool = Field(default=False, exclude=True)
    confirmar_incompleta: bool = Field(default=False, exclude=True)
    nombre_documento: str | None = Field(default=None, max_length=240, exclude=True)

    @field_validator('anio')
    @classmethod
    def anio_posible(cls, valor):
        return validar_anio(valor)

    @field_validator('fecha')
    @classmethod
    def fecha_posible(cls, valor):
        if valor and (valor.year < ANIO_MINIMO or valor.year > anio_maximo()):
            raise ValueError(f'La fecha debe estar entre {ANIO_MINIMO} y {anio_maximo()}.')
        return valor


def permiso(usuario, accion):
    if accion not in PERMISOS[usuario["rol"]]:
        raise HTTPException(403, "Tu cuenta no tiene permiso para esta operación.")


Usuario = Annotated[dict, Depends(identidad)]
Movimiento = Literal["", "Recibido", "Emitido"]


@app.get('/api/anios')
def listar_anios(usuario: Usuario):
    with conexion() as sql:
        sql.execute('SELECT anio FROM anios_archivo ORDER BY anio DESC')
        return [fila['anio'] for fila in sql.fetchall()]


CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "font-src 'self'; connect-src 'self'; frame-src 'self' blob:; object-src 'self' blob:; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'self'")


def origen_de(url):
    partes = re.match(r'^(https?://[^/]+)', url or '')
    return partes.group(1) if partes else None


@app.middleware("http")
async def proteger_respuestas(request, siguiente):
    DIRECCION_IP.set(ip_cliente(request))
    # Los navegadores envían Origin en POST/PUT/PATCH/DELETE; si falta se usa Referer.
    # Una petición de escritura sin ninguno de los dos (script, curl) se rechaza.
    origen = request.headers.get('origin') or origen_de(request.headers.get('referer'))
    predeterminados = ','.join(
        f'http://{host}:{puerto}'
        for host in ('127.0.0.1', 'localhost')
        for puerto in (5173, 5174, 8000, 8001)
    )
    permitidos = {valor.strip() for valor in os.getenv('ARCHIVO_ORIGENES', predeterminados).split(',') if valor.strip()}
    if request.method not in ('GET', 'HEAD', 'OPTIONS') and origen not in permitidos:
        return JSONResponse(status_code=403, content={'detail':
            'La dirección de esta página no está autorizada. En el equipo local abre '
            'http://127.0.0.1:5174; en el servidor, agrega la dirección pública (https://…) a '
            'ARCHIVO_ORIGENES en la configuración.'},
            headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})
    respuesta = await siguiente(request)
    if request.url.path.startswith('/assets/') and respuesta.status_code == 200:
        # Archivos compilados con huella en el nombre (index-B9fih961.js, íconos de 4 MB): no cambian
        # nunca, así que el navegador los guarda y no los vuelve a descargar en cada visita.
        respuesta.headers["Cache-Control"] = "private, max-age=31536000, immutable"
    else:
        respuesta.headers["Cache-Control"] = "private, no-store"
    respuesta.headers["X-Content-Type-Options"] = "nosniff"
    respuesta.headers['Referrer-Policy'] = 'same-origin'
    respuesta.headers['X-Frame-Options'] = 'SAMEORIGIN'
    respuesta.headers['Content-Security-Policy'] = CSP
    if os.getenv('ARCHIVO_COOKIE_SECURE', '0') == '1':
        respuesta.headers['Strict-Transport-Security'] = 'max-age=31536000'
    return respuesta


def ahora():
    return datetime.now(timezone.utc).isoformat()


def buscar_documento(clave):
    doc = repo.get(clave) if re.fullmatch(r"[a-f0-9]{64}", clave) else None
    if not doc:
        raise HTTPException(404, "El documento no existe.")
    return doc


@app.get('/api/resumen')
def resumen_archivo(usuario: Usuario):
    with conexion() as sql:
        sql.execute("SELECT COUNT(*) total FROM documentos WHERE estado='aprobado'")
        total=sql.fetchone()['total']
        sql.execute("SELECT anio,tipo,movimiento,COUNT(*) cantidad FROM documentos WHERE estado='aprobado' GROUP BY anio,tipo,movimiento")
        grupos=sql.fetchall()
        # Primero los 4 id más recientes y después su JSON: así no se procesa el JSON de todo el archivo (~1,7 s).
        sql.execute("SELECT JSON_REMOVE(d.datos,'$.paginas') datos FROM (SELECT d.id,m.aprobado FROM documentos d "
                    "LEFT JOIN documento_metricas m ON m.documento_id=d.id WHERE d.estado='aprobado' "
                    "ORDER BY m.aprobado DESC,d.id LIMIT 4) r JOIN documentos d ON d.id=r.id ORDER BY r.aprobado DESC,r.id")
        import json
        recientes=[ficha_publica(json.loads(f['datos'])) for f in sql.fetchall()]
    return {'aprobados':total,'grupos':grupos,'recientes':recientes}


@app.get('/api/documentos/{clave}')
def detalle_documento(clave: str, usuario: Usuario):
    doc=buscar_documento(clave)
    puede_ver(usuario,doc)
    return ficha_publica(doc)


def puede_ver(usuario, doc):
    if doc['estado'] == 'eliminado':
        raise HTTPException(404, 'El documento no existe.')
    if doc["estado"] == "vinculado":
        doc = buscar_documento(doc["documento_principal"])
    if doc["estado"] == "pendiente" and "aprobar" not in PERMISOS[usuario["rol"]] and doc["creado_por"] != usuario["uid"]:
        raise HTTPException(404, "El documento no existe.")


@app.delete('/api/documentos/{clave}')
def eliminar_pendiente(clave: str, usuario: Usuario, motivo: str = Query('', max_length=300)):
    permiso(usuario, 'aprobar')
    with conexion() as sql:
        sql.execute('SELECT estado,datos FROM documentos WHERE id=%s FOR UPDATE', (clave,))
        fila = sql.fetchone()
        if not fila or fila['estado'] == 'eliminado':
            raise HTTPException(404, 'El documento no existe.')
        if fila['estado'] != 'pendiente':
            raise HTTPException(409, 'Solo se pueden eliminar documentos pendientes de revisión.')
        import json
        doc = json.loads(fila['datos'])
        doc.update(estado='eliminado', version=doc.get('version', 0)+1, eliminado_por=usuario['uid'], eliminado=ahora())
        sql.execute("UPDATE documentos SET estado='eliminado',datos=%s WHERE id=%s", (json.dumps(doc, ensure_ascii=False), clave))
        sql.execute("UPDATE analisis_ia SET estado='fallido',error='Documento eliminado de revisión' WHERE documento_id=%s AND estado IN ('pendiente','procesando')", (clave,))
        auditar(sql, usuario['uid'], 'eliminar_pendiente', 'documentos', clave,
                {'nombre': doc.get('nombre') or doc['original'],
                 'motivo': motivo.strip() or 'Retirado de revisión por no corresponder al archivo municipal'}, documento=clave)
    return {'mensaje': 'Documento eliminado de la lista de revisión.'}


def ficha_publica(doc):
    # Tolera registros importados por DBeaver o scripts a los que les falten campos.
    if not isinstance(doc.get('ficha'), dict):
        doc['ficha'] = {}
    if not isinstance(doc.get('evidencia'), dict):
        doc['evidencia'] = {}
    doc.setdefault('avisos', [])
    doc.setdefault('original', doc.get('nombre') or 'documento.pdf')
    doc.setdefault('origen', doc['original'])
    doc.setdefault('creado', '')
    resultado = {k: v for k, v in doc.items() if k != "paginas"}
    if doc.get("estado") == "pendiente":
        resultado["ficha"], resultado["evidencia"] = completar_desde_archivo(
            doc["ficha"].copy(), doc["evidencia"].copy(), doc["original"], doc["origen"],
        )
        referencia, _ = completar_desde_archivo({}, {}, doc['original'], doc['origen'])
        resultado['clasificacion_conflictiva'] = any(
            referencia.get(campo) and resultado['ficha'].get(campo)
            and str(referencia[campo]).casefold() != str(resultado['ficha'][campo]).casefold()
            for campo in ('tipo', 'anio')
        )
    ficha = resultado.get('ficha', {})
    if ficha.get('tipo') and (canonico := tipo_canonico(ficha['tipo'])) and canonico != ficha['tipo']:
        resultado['ficha'] = ficha = {**ficha, 'tipo': canonico}
    resultado['campos_por_verificar'] = [campo for campo in ('tipo','numero','anio','siglas','fecha','asunto','movimiento','remitente','destinatario') if not ficha.get(campo) or (doc.get('estado')=='pendiente' and resultado.get('evidencia',{}).get(campo,{}).get('requiere_revision'))]
    resultado['discrepancia_fecha'] = bool(ficha.get('fecha') and str(ficha.get('anio')) != str(ficha['fecha'])[:4])
    try:
        resultado['sugerencia_nombre'] = sugerencia_nombre(resultado)
    except ValueError:
        # Un título o asunto que no sirve como nombre de archivo no debe impedir listar el archivo.
        resultado['sugerencia_nombre'] = {'nombre': '', 'titulo': '', 'faltantes': [], 'fuente': '', 'requiere_revision': True}
    return resultado


def huella_codigo():
    """Fecha de modificación más reciente de los .py del backend. Si cambia después de arrancar,
    el servidor sigue ejecutando el código anterior hasta que se reinicie."""
    return max((ruta.stat().st_mtime for ruta in Path(__file__).parent.glob('*.py')), default=0)


HUELLA_AL_ARRANCAR = huella_codigo()


@app.get("/api/sesion")
def sesion(usuario: Usuario):
    return {"rol": usuario["rol"], "permisos": sorted(PERMISOS[usuario["rol"]]), "tipos": tipos_activos(),
            "anio_maximo": anio_maximo(), "anio_minimo": anio_minimo_archivo(), "reinicio_pendiente": huella_codigo() > HUELLA_AL_ARRANCAR}


@app.post("/api/documentos")
def cargar(
    usuario: Usuario, archivo: UploadFile = File(...), ruta: str = Form(""),
    movimiento_lote: Movimiento = Form(""),
):
    permiso(usuario, "cargar")
    contenido = archivo.file.read(MAX_PDF + 1)
    if len(contenido) > MAX_PDF:
        raise HTTPException(413, "Cada PDF puede pesar hasta 20 MiB.")
    if not contenido.startswith(b"%PDF-"):
        raise HTTPException(415, "Selecciona un PDF válido.")
    clave = hashlib.sha256(contenido).hexdigest()
    original = (archivo.filename or "documento.pdf").replace("\\", "/").split("/")[-1][:255]
    actual = repo.get(clave)
    if actual:
        if actual['estado'] == 'eliminado':
            raise HTTPException(409, 'Este PDF está en la papelera. Solicita al administrador que lo restaure; no necesitas volver a cargarlo.')
        puede_ver(usuario, actual)
        if actual["estado"] == "pendiente" and "aprobar" in PERMISOS[usuario["rol"]]:
            if actual["origen"] == actual["original"] and ruta:
                actual["origen"] = ruta[:1000]
            preparar_pendiente(actual)
            if os.getenv('ARCHIVO_AUTOAPROBAR', '1') == '1':
                clasificar_automaticamente(actual, usuario, movimiento_lote)
            return guardar_clasificacion(actual, duplicado=True, actor=usuario['uid'])
        return {"duplicado": True, "documento": ficha_publica(actual)}
    try:
        sugerencia, evidencia, paginas, avisos = leer_pdf(contenido)
    except (ValueError, PdfReadError, NotImplementedError) as error:
        raise HTTPException(422, "El PDF está dañado, protegido o usa un formato que no se puede leer.") from error
    origen = ruta[:1000] or original
    completar_desde_archivo(sugerencia, evidencia, original, origen, paginas)
    completar_numero_junto_al_titulo(sugerencia, evidencia, lambda: contenido, paginas)
    leido = sugerencia.get('numero')
    revisado_ia = ia.habilitada() and desempatar_numero(
        sugerencia, evidencia, original, lambda: contenido, ia.transcribir_codigo, paginas=paginas, origen=origen) is not None
    if sugerencia.get('tipo') in TIPOS_RECONOCIDOS:
        sugerencia['tipo'] = asegurar_tipo(sugerencia['tipo']) or sugerencia['tipo']
    doc = {
        "id": clave, "original": original, "origen": origen, "estado": "pendiente",
        "ficha": sugerencia, "evidencia": evidencia, "paginas": paginas, "avisos": avisos,
        "creado": ahora(), "creado_por": usuario["uid"],
        # Ya se leyó con el OCR actual (y la IA desempató el número): abrir la ficha no repite ese trabajo.
        "motor_ocr_version": 2,
        **({"codigo_ia_revisado": leido or ''} if revisado_ia else {}),
    }
    if "aprobar" in PERMISOS[usuario["rol"]] and os.getenv('ARCHIVO_AUTOAPROBAR', '1') == '1':
        clasificar_automaticamente(doc, usuario, movimiento_lote)
    try:
        creado = repo.crear(doc, contenido)
    except HTTPException as error:
        # La cola lee varios PDF a la vez: si otro con el mismo código se archivó un instante antes,
        # este queda pendiente de revisión en lugar de fallar.
        if error.status_code != 409 or doc['estado'] != 'aprobado':
            raise
        for campo in ('aprobado', 'aprobado_por', 'carpeta', 'nombre'):
            doc.pop(campo, None)
        doc.update(estado='pendiente', motivo_revision=f'{error.detail} Revisa si este PDF es una copia, un anexo o tiene otro número.')
        creado = repo.crear(doc, contenido)
    if not creado:
        actual = buscar_documento(clave)
        if actual['estado'] == 'eliminado':
            raise HTTPException(409, 'Este PDF está en la papelera. Solicita al administrador que lo restaure; no necesitas volver a cargarlo.')
        puede_ver(usuario, actual)
        return {"duplicado": True, "documento": ficha_publica(actual)}
    if os.getenv('IA_AUTOMATICA','1')=='1':
        ia.encolar(doc,usuario['uid'])
    return {"duplicado": False, "documento": ficha_publica(doc)}


def palabras_busqueda(texto):
    return [palabra.lstrip("0") or "0" if palabra.isdecimal() else palabra
            for palabra in re.findall(r"[^\W_]+", normalizar(texto))]


def coincide_busqueda(consulta, texto):
    palabras = set(palabras_busqueda(texto))
    return all(
        palabra in palabras or (
            palabra.isalpha() and len(palabra) >= 3
            and any(candidata.startswith(palabra) for candidata in palabras)
        )
        for palabra in consulta
    )


CODIGO_BUSQUEDA = r"(?P<numero>\d+(?:-[A-Za-z]{1,4})?)(?:(?:\s*[-–/]\s*|\s+)(?P<anio>(?:19|[2-9]\d)\d{2})(?P<siglas>(?:\s*[-–/]\s*[\w.]+)*))?"
TIPO_BUSQUEDA = "|".join(re.escape(normalizar(tipo)) for tipo in sorted(TIPOS, key=len, reverse=True))


@app.get("/api/documentos")
def listar(
    usuario: Usuario, q: str = Query("", max_length=200),
    numero: str = Query("", max_length=100),
    rol: Literal["", "presentado_por", "remitente", "destinatario", "mencion"] = "",
    estado: Literal["aprobado", "pendiente"] = "aprobado", anio: int | None = None,
    tipo: str = "", movimiento: str = "",
    pagina: int | None = Query(None, ge=1), limite: int = Query(30, ge=1, le=100),
    incompletas: bool = False, desde: date | None = None, hasta: date | None = None,
):
    if desde and hasta and desde > hasta:
        raise HTTPException(422, "La fecha inicial no puede ser posterior a la final.")
    if incompletas and estado == 'aprobado':
        # Fichas aprobadas sin fecha o sin destinatario (si su tipo lo lleva), para completarlas a mano.
        tipo = tipo_canonico(tipo) or tipo
        items = sorted((ficha_publica(doc) for doc in repo.listar('aprobado', False, anio, tipo, movimiento)
                        if datos_faltantes(doc['ficha'], doc)), key=lambda d: d.get('nombre') or d['original'])
        for item in items:
            item['faltantes'] = datos_faltantes(item['ficha'], item)
        inicio = ((pagina or 1) - 1) * limite
        return {'items': items[inicio:inicio + limite], 'total': len(items), 'pagina': pagina or 1}
    if pagina is not None and not q.strip() and not numero.strip():
        propietario = usuario['uid'] if estado == 'pendiente' and 'aprobar' not in PERMISOS[usuario['rol']] else None
        filas,total=repo.paginar(estado,pagina,limite,anio,tipo,movimiento,propietario,desde,hasta)
        return {'items':[ficha_publica(doc) for doc in filas],'total':total,'pagina':pagina}
    consulta = set(palabras_busqueda(q))
    patron = rf"(?:(?P<tipo>{TIPO_BUSQUEDA})(?:\s+de\s+con[cs]ejo)?\s+)?(?:n(?:ro|umero|[.°ºoª])*\s*)?{CODIGO_BUSQUEDA}"
    codigo_explicito = re.fullmatch(patron, normalizar(numero.strip()).removesuffix(".pdf"))
    if numero.strip() and not codigo_explicito:
        raise HTTPException(422, "Escribe un número de documento, como 054 o 054-2024.")
    codigo_texto = re.fullmatch(patron, normalizar(q.strip()).removesuffix(".pdf")) if not rol else None
    if codigo_texto:
        consulta.clear()
    codigos = [codigo for codigo in (codigo_explicito, codigo_texto) if codigo]
    resultados = []
    total_encontrados = 0
    tipo = tipo_canonico(tipo) or tipo
    # En aprobados la ficha guardada es la definitiva: MySQL filtra con el índice
    # FULLTEXT y por número. Los pendientes son pocos y su ficha se completa al vuelo.
    texto_sql = consulta_booleana(consulta) if estado == 'aprobado' and consulta else None
    # Si el índice comprueba todas las palabras, no se lee el OCR de cada documento:
    # Python solo calcula la prioridad con el nombre y la ficha.
    texto_indexado = bool(texto_sql) and rol == '' and indice_suficiente(consulta)
    incluir_texto = bool(consulta and rol in ("", "mencion")) and not texto_indexado
    numeros_sql = sorted({c['numero'].lstrip('0').upper() or '0' for c in codigos}) if estado == 'aprobado' else []
    if len(numeros_sql) > 1:
        return {'items': [], 'total': 0, 'pagina': pagina} if pagina is not None else []
    for doc in repo.listar(estado, incluir_texto, anio, tipo, movimiento, texto_sql, numeros_sql, desde, hasta):
        if estado == "pendiente" and "aprobar" not in PERMISOS[usuario["rol"]] and doc["creado_por"] != usuario["uid"]:
            continue
        sin_indice = doc.pop('_sin_indice', False)
        publico = ficha_publica(doc)
        ficha = publico["ficha"]
        if (anio and ficha.get("anio") != anio) or (tipo and ficha.get("tipo") != tipo) or (movimiento and ficha.get("movimiento") != movimiento):
            continue
        fecha_ficha = str(ficha.get("fecha") or "")[:10]
        if (desde and not fecha_ficha >= desde.isoformat()) or (hasta and not (fecha_ficha and fecha_ficha <= hasta.isoformat())):
            continue
        texto = "\n".join(doc.get("paginas", []))
        nombre = " ".join([doc.get("nombre", ""), doc["original"]])
        metadatos = " ".join([nombre, *map(str, ficha.values())])
        prioridad = 0
        if any(not coincide_codigo(codigo, ficha) for codigo in codigos):
            continue
        if consulta:
            if rol:
                campo = texto if rol == "mencion" else ficha.get(rol, "")
                if not coincide_busqueda(consulta, campo or ""):
                    continue
            elif coincide_busqueda(consulta, nombre):
                prioridad = 2
            elif coincide_busqueda(consulta, metadatos):
                prioridad = 1
            elif (sin_indice or not texto_indexado) and not coincide_busqueda(consulta, metadatos + " " + texto):
                continue
        total_encontrados += 1
        orden = (prioridad, str(ficha.get('fecha') or doc.get('creado') or '')[:10], str(doc.get('creado') or ''))
        if pagina is None:
            resultados.append((*orden, publico))
        else:
            # Mantiene solo la ventana solicitada, sin acumular todos los PDF coincidentes.
            item = ((*orden, doc['id']), publico)
            if len(resultados) < pagina * limite:
                heapq.heappush(resultados, item)
            elif item[0] > resultados[0][0]:
                heapq.heapreplace(resultados, item)
    if pagina is not None:
        inicio = (pagina - 1) * limite
        resultados.sort(key=lambda item:item[0],reverse=True)
        return {'items': [item[1] for item in resultados[inicio:inicio + limite]], 'total': total_encontrados, 'pagina': pagina}
    resultados.sort(key=lambda item: item[:3], reverse=True)
    return [item[3] for item in resultados]


def coincide_codigo(codigo, ficha):
    numero_ficha = str(ficha.get("numero") or "")
    if (numero_ficha.lstrip('0') or '0').upper() != (codigo['numero'].lstrip('0') or '0').upper():
        return False
    if codigo["anio"] and str(ficha.get("anio")) != codigo["anio"]:
        return False
    if codigo["tipo"] and normalizar(ficha.get("tipo") or "") != codigo["tipo"]:
        return False
    siglas = palabras_busqueda(codigo["siglas"] or "")
    return not siglas or palabras_busqueda(ficha.get("siglas") or "") == siglas


@app.post("/api/documentos/{clave}/sugerir")
def sugerir_pendiente(clave: str, usuario: Usuario, releer: bool = False):
    permiso(usuario, "cargar")
    doc = buscar_documento(clave)
    puede_ver(usuario, doc)
    if doc["estado"] != "pendiente":
        raise HTTPException(409, "Esta ficha ya está aprobada.")
    preparar_pendiente(doc, releer)
    return guardar_clasificacion(doc, actor=usuario['uid'])["documento"]


def proveedor_del_lote(doc, leido):
    """Quien firma a mano una declaración jurada suele ser el proveedor de la orden escaneada en el mismo lote
    (Scan…113725_1.pdf es la orden de MADERA DORADO JERICO y Scan…113725_3.pdf su declaración). Compara la
    lectura dudosa («Jerito… dera Desred.o») con los proveedores de ese lote; devuelve el nombre si uno coincide claro."""
    import difflib
    origen = str(doc.get('origen') or '').replace('\\', '/')
    carpeta, archivo = (origen.rsplit('/', 1) if '/' in origen else ('', origen))
    serie = re.sub(r'_\d+$', '', Path(archivo).stem)
    if not serie or serie == Path(archivo).stem:
        return None
    patron = (carpeta + '/' if carpeta else '') + serie + '%'
    with conexion() as sql:
        sql.execute("SELECT DISTINCT JSON_UNQUOTE(JSON_EXTRACT(datos,'$.ficha.destinatario')) nombre FROM documentos "
                    "WHERE estado IN ('aprobado','pendiente') AND tipo IN ('Orden de servicio','Orden de compra') "
                    "AND REPLACE(JSON_UNQUOTE(JSON_EXTRACT(datos,'$.origen')),'\\\\','/') LIKE %s", (patron,))
        nombres = [f['nombre'] for f in sql.fetchall() if f['nombre'] and f['nombre'] != 'null']
    letras = [p.lower() for p in re.findall(r'[A-Za-zÁÉÍÓÚÑáéíóúñ]{3,}', leido or '') if p.lower() not in ('con', 'dni', 'yo')]
    def puntaje(nombre):
        partes = [p.lower() for p in nombre.split() if len(p) >= 3]
        if not partes or not letras:
            return 0
        return sum(max(difflib.SequenceMatcher(None, parte, l).ratio() for l in letras) for parte in partes) / len(partes)
    puntajes = sorted(((puntaje(n), n) for n in nombres), reverse=True)
    if puntajes and puntajes[0][0] >= 0.6 and (len(puntajes) == 1 or puntajes[0][0] - puntajes[1][0] >= 0.15):
        return puntajes[0][1]
    return None


def preparar_pendiente(doc, releer=False):
    paginas, avisos = doc["paginas"], doc["avisos"]
    falta_titulo = not doc['ficha'].get('tipo') and not doc['evidencia'].get('titulo_documento') and not doc.get('titulo_analizado')
    numero_sospechoso = bool(re.fullmatch(r'2\d{4,7}', str(doc['ficha'].get('numero',''))))
    referencia,_=sugerir([Path(doc['original']).stem])
    numero_contradictorio=bool(referencia.get('numero') and str(referencia['numero']).lstrip('0') != str(doc['ficha'].get('numero','')).lstrip('0') and doc.get('motor_ocr_version') != 2)
    nuevas_pruebas = None
    # Texto basura (escaneo al revés o de costado): se relee una vez para corregir el giro.
    ilegible = bool(paginas) and not doc.get('giro_revisado') and texto_ilegible(paginas[0]) and bool(tesseract_ejecutable())
    if ilegible:
        doc['giro_revisado'] = True
    if releer or ilegible or numero_contradictorio or numero_sospechoso or falta_titulo or (tesseract_ejecutable() and (not any(texto.strip() for texto in paginas) or any("Tesseract" in aviso for aviso in avisos))):
        try:
            _, nueva_evidencia, nuevas, avisos = leer_pdf(repo.pdf(doc["id"]))
            nuevas_pruebas = nueva_evidencia
            doc['motor_ocr_version'] = 2
        except (ValueError, PdfReadError, NotImplementedError) as error:
            raise HTTPException(422, "El PDF no se pudo volver a leer.") from error
        paginas = [texto if (len(texto.strip()) >= 25 and not texto_ilegible(texto)) or not anterior or texto_ilegible(anterior) else anterior
                   for texto, anterior in zip_longest(nuevas, paginas, fillvalue="")]
        doc['titulo_analizado'] = True
        if nueva_evidencia.get('titulo_documento'):
            doc['evidencia']['titulo_documento'] = nueva_evidencia['titulo_documento']
        elif releer:
            doc['evidencia'].pop('titulo_documento', None)
    previa = doc['evidencia'].get('numero') or {}
    lectura = paginas
    if previa.get('validacion') == 'leido_ia' and previa.get('linea') and doc['ficha'].get('numero'):
        # La IA transcribió el código que el OCR leyó mal o no leyó: se relee con esa línea delante.
        lectura = [previa['linea'] + '\n' + (paginas[0] if paginas else ''), *paginas[1:]]
    ficha, evidencia = sugerir(lectura)
    completar_desde_archivo(ficha, evidencia, doc["original"], doc["origen"], lectura, permitir_contexto=True)
    if not (doc['ficha'].get('numero') and doc['ficha'].get('fecha')) and not doc.get('numero_esquina_revisado') \
            and completar_numero_junto_al_titulo(ficha, evidencia, lambda: repo.pdf(doc['id']), lectura):
        doc['numero_esquina_revisado'] = True  # una sola lectura de la esquina por documento (~5 s)
    if previa.get('validacion') in ('confirmado_ia', 'leido_ia') and doc['ficha'].get('numero'):
        # La IA ya leyó este número: se reutiliza en vez de volver a consultarla en cada apertura (~12-25 s).
        ficha['numero'], evidencia['numero'] = doc['ficha']['numero'], previa
    elif ia.habilitada() and doc.get('codigo_ia_revisado') != (ficha.get('numero') or ''):
        leido = ficha.get('numero') or ''
        # Aunque la IA no decida, no se repite la consulta mientras el OCR lea el mismo número;
        # si la IA estaba ocupada o apagada (None), se vuelve a intentar en la próxima apertura.
        if desempatar_numero(ficha, evidencia, doc['original'], lambda: repo.pdf(doc['id']), ia.transcribir_codigo,
                             paginas=paginas, origen=doc['origen']) is not None:
            doc['codigo_ia_revisado'] = leido
    if ficha.get('tipo') and (evidencia.get('tipo', {}).get('desde_carpeta') or ficha['tipo'] in TIPOS_RECONOCIDOS):
        # El nombre de la carpeta cargada se registra como tipo documental del catálogo.
        ficha['tipo'] = asegurar_tipo(ficha['tipo']) or ficha['tipo']
    if nuevas_pruebas and nuevas_pruebas.get('numero',{}).get('validacion') and not evidencia.get('numero',{}).get('corregido_por_nombre'):
        evidencia['numero'].update({k:v for k,v in nuevas_pruebas['numero'].items() if k in ('validacion','lecturas','origen','requiere_revision')})
    # Correcciones verificadas (de una persona o de un lote de corrección revisado en la imagen): la relectura
    # del PDF no las cambia. Sin esto, abrir la ficha devolvía «058» a «038» leído otra vez por el OCR.
    fijados = {campo: (doc['ficha'].get(campo), e) for campo, e in doc['evidencia'].items()
               if isinstance(e, dict) and e.get('fijado') and campo in doc['ficha']}
    doc.update(ficha={**doc["ficha"], **ficha}, evidencia={**doc["evidencia"], **evidencia}, paginas=paginas, avisos=avisos)
    for campo, (valor, prueba) in fijados.items():
        doc['ficha'][campo], doc['evidencia'][campo] = valor, prueba
    if doc['ficha'].get('tipo') == 'Declaración jurada':
        doc['evidencia'].pop('titulo_documento', None)  # el nombre sale del tipo, el año y el asunto, no de una línea suelta
    if doc['ficha'].get('tipo') == 'Declaración jurada' and not doc['ficha'].get('remitente') \
            and (leido := (doc['evidencia'].get('remitente_leido') or {}).get('linea')) and (proveedor := proveedor_del_lote(doc, leido)):
        doc['ficha']['remitente'] = proveedor
        doc['evidencia']['remitente'] = {'pagina': 1, 'linea': leido, 'requiere_revision': True,
                                         'origen': f'Firma a mano parecida al proveedor de la orden del mismo lote de escaneo ({proveedor}); verificar'}
        if (doc['evidencia'].get('asunto') or {}).get('origen') == 'Tipo y contenido de la declaración':
            doc['ficha']['asunto'] = f'Declaración jurada del proveedor {proveedor} para la contratación'
    if evidencia.get('tipo', {}).get('origen') == 'Título del documento' and doc['ficha'].get('tipo') in TITULOS_CON_NUMERO_SUELTO:
        doc['evidencia'].pop('titulo_documento', None)  # el nombre sale del tipo y el número («… N° 041-2025»)
    if str(evidencia.get('tipo', {}).get('origen') or '').startswith('Título del formato del SIGA'):
        # Las órdenes del SIGA no llevan siglas: no se conserva la de la carta que se había leído antes.
        if not ficha.get('siglas'):
            doc['ficha'].pop('siglas', None); doc['evidencia'].pop('siglas', None)
        doc['evidencia'].pop('titulo_documento', None)


def guardar_clasificacion(doc, duplicado=False, actor=None):
    if not repo.guardar_pendiente(doc, actor=actor):
        doc = buscar_documento(doc["id"])
    return {"documento": ficha_publica(doc), "duplicado": duplicado}


@app.post("/api/documentos/{clave}/clasificar")
def clasificar_pendiente(clave: str, usuario: Usuario, movimiento_lote: Movimiento = ""):
    permiso(usuario, "aprobar")
    doc = buscar_documento(clave)
    if doc["estado"] != "pendiente":
        return {"documento": ficha_publica(doc), "duplicado": True}
    preparar_pendiente(doc)
    clasificar_automaticamente(doc, usuario, movimiento_lote)
    return guardar_clasificacion(doc, actor=usuario['uid'])


NOMBRES_CAMPO = {'tipo': 'el tipo documental', 'numero': 'el número', 'anio': 'el año', 'siglas': 'las siglas',
                 'fecha': 'la fecha', 'asunto': 'el asunto', 'movimiento': 'el movimiento (emitido o recibido)'}


def motivo_numero(doc):
    """Explica con los dos números a la vista por qué no se archivó."""
    del_archivo, _ = completar_desde_archivo({}, {}, doc["original"], doc["origen"])
    leido, nombre = doc["ficha"].get("numero"), del_archivo.get("numero")
    if leido and nombre and str(leido).lstrip("0") != str(nombre).lstrip("0"):
        motivo = (f"El PDF dice N° {leido}, pero el archivo se llama N° {nombre}. "
                  "Abre el PDF y confirma cuál es el número correcto.")
        ficha = doc["ficha"]
        if all(ficha.get(c) for c in ("tipo", "anio")):
            try:
                ya = repo.existe_nombre(nombre_desde_ficha(ficha))
            except Exception:
                ya = False
            if ya:
                motivo += f" El N° {leido} ya está archivado: puede ser una copia o un archivo mal nombrado."
        return motivo
    return "Las lecturas del número no coinciden entre sí. Abre el PDF y confirma el número."


def motivo_validacion(error):
    faltan, invalidos = [], []
    for detalle in error.errors():
        campo = str(detalle["loc"][0]) if detalle.get("loc") else ""
        nombre = NOMBRES_CAMPO.get(campo, campo)
        (faltan if detalle.get("type") in ("missing", "string_too_short") else invalidos).append(nombre)
    partes = []
    if faltan:
        partes.append("Falta " + ", ".join(dict.fromkeys(faltan)) + " (no se pudo leer en el PDF)")
    if invalidos:
        partes.append("Revisa " + ", ".join(dict.fromkeys(invalidos)))
    return ". ".join(partes) + "." if partes else "Revisa los datos de la ficha."


def clasificar_automaticamente(doc, usuario, movimiento_lote):
    datos = doc["ficha"]
    if doc.get('evidencia', {}).get('asunto', {}).get('contextual'):
        doc['motivo_revision'] = 'El asunto es un extracto de VISTO. Verifica el contexto antes de aprobar.'
        return
    if doc.get('evidencia', {}).get('numero', {}).get('requiere_revision'):
        doc['motivo_revision'] = motivo_numero(doc)
        return
    if es_fe_erratas(doc):
        vincular_fe_erratas(doc, usuario)
        return
    origen, _ = completar_desde_archivo({}, {}, doc["original"], doc["origen"])
    def equivalente(campo, valor):
        texto = str(valor or '').strip()
        if campo == 'numero':
            partes = texto.upper().split('-', 1)
            return (partes[0].lstrip('0') or '0', partes[1] if len(partes) > 1 else '')
        return normalizar(texto)
    # En los anexos del SIGA («ANEXO N° 05-1.pdf») el número del nombre es el del formato, no el del documento.
    formulario = doc.get('evidencia', {}).get('numero', {}).get('formulario')
    distintos = [campo for campo in ("tipo", "anio", "numero")
                 if origen.get(campo) and not (campo == 'numero' and formulario)
                 and equivalente(campo, datos.get(campo)) != equivalente(campo, origen[campo])]
    if distintos:
        if distintos == ["numero"]:
            doc["motivo_revision"] = motivo_numero(doc)
        else:
            doc["motivo_revision"] = "El PDF y el nombre del archivo no coinciden en " + "; ".join(
                f"{NOMBRES_CAMPO[c]} (PDF: {datos.get(c) or 'sin dato'}, archivo: {origen[c]})" for c in distintos) + ". Confirma el dato en el PDF."
        return
    if not datos.get("movimiento"):
        if movimiento_lote:
            datos["movimiento"] = movimiento_lote
        elif datos.get("tipo") == "Acuerdo" and any(re.sub(r"[^A-Z]", "", str(codigo or "").upper()) in ("MDTCM", "CMMDT") for codigo in (datos.get("siglas"), origen.get("siglas"))):
            datos["movimiento"] = "Recibido"
    if not datos.get("tipo") or (tipo_canonico(datos["tipo"]) or "Otro") == "Otro":
        doc["motivo_revision"] = "Confirma el tipo documental."
        return
    if any('no se pudo' in aviso.lower() for aviso in doc.get('avisos', [])):
        doc['motivo_revision'] = 'Verifica la fecha y la lectura incompleta del PDF antes de aprobar.'
        return
    try:
        ficha = Ficha.model_validate(datos)
    except ValidationError as error:
        doc["motivo_revision"] = motivo_validacion(error)
        return
    if ficha.fecha and ficha.fecha.year != ficha.anio:
        doc["motivo_revision"] = (f"La fecha del documento ({ficha.fecha:%d/%m/%Y}) es de otro año que su código ({ficha.anio}). "
                                  "Comprueba en el PDF si la fecha tiene un error de escritura.")
        return
    if faltan := datos_faltantes(ficha):
        doc["motivo_revision"] = (f"No se pudo leer {' ni '.join(faltan)} en el PDF. "
                                  "Complétalo o confirma que el documento no lo indica.")
        return
    nombre = nombre_archivo(ficha)
    if repo.existe_nombre(nombre) or repo.existe_codigo(ficha.model_dump(), doc.get("id", "")):
        doc["motivo_revision"] = (f"El código {ficha.tipo} N° {ficha.numero}-{ficha.anio} ya está archivado. "
                                  "Revisa si este PDF es una copia, un anexo o tiene otro número.")
        return
    archivar(doc, ficha, usuario)


def es_fe_erratas(doc):
    return normalizar(doc["original"]).startswith("fe de erratas")


def clave_documental(ficha):
    if not all(ficha.get(campo) for campo in ("tipo", "numero", "anio", "siglas")):
        return None
    return (ficha["tipo"], ficha["numero"].lstrip("0") or "0", ficha["anio"], ficha["siglas"].upper())


def vincular_fe_erratas(doc, usuario):
    referencia, _ = completar_desde_archivo({}, {}, doc["original"], doc["origen"])
    clave = clave_documental(referencia)
    if not clave or clave != clave_documental(doc["ficha"]):
        doc["motivo_revision"] = "Confirma el código del acuerdo que corrige la fe de erratas."
        return
    candidatos = [
        otro for estado in ("aprobado", "pendiente") for otro in repo.listar(estado, False)
        if otro["id"] != doc["id"] and not es_fe_erratas(otro)
        and clave_documental(ficha_publica(otro)["ficha"]) == clave
    ]
    if len(candidatos) != 1:
        doc["motivo_revision"] = (
            "Hay varios documentos con ese código. Identifica el acuerdo original."
            if candidatos else "El acuerdo original aún no está en el archivo."
        )
        return
    doc.pop("motivo_revision", None)
    doc.update(
        estado="vinculado", documento_principal=candidatos[0]["id"],
        relacion="Fe de erratas", vinculado=ahora(), vinculado_por=usuario["uid"],
    )


@app.post("/api/documentos/{clave}/aprobar")
def aprobar(clave: str, ficha: Ficha, usuario: Usuario):
    permiso(usuario, "aprobar")
    doc = buscar_documento(clave)
    if doc["estado"] != "pendiente":
        raise HTTPException(409, "Esta ficha ya está aprobada.")
    comprobar_revision(doc, ficha)
    archivar(doc, ficha, usuario)
    if not repo.guardar_pendiente(doc, actor=usuario['uid'], motivo=ficha.observacion):
        raise HTTPException(409, "La ficha cambió mientras la revisabas. Actualiza la pantalla.")
    return ficha_publica(doc)


def clave_codigo(ficha):
    """Tipo, número (sin ceros a la izquierda), año y siglas normalizados: dos fichas con la misma clave son el mismo documento."""
    numero = str(ficha.get('numero') or '').strip().upper()
    if not numero or numero == 'S/N' or not ficha.get('tipo') or not ficha.get('anio'):
        return None  # sin número no hay código que comparar
    return (normalizar(ficha['tipo']), numero.lstrip('0') or '0', int(ficha['anio']),
            re.sub(r'[\s.]', '', str(ficha.get('siglas') or '')).upper())


def duplicados_pendientes(pendientes):
    """Claves repetidas entre los pendientes y entre pendientes y aprobados."""
    grupos = {}
    for doc in pendientes:
        if (clave := clave_codigo(doc['ficha'])):
            grupos.setdefault(clave, []).append(doc['id'])
    with conexion() as sql:
        sql.execute("SELECT tipo,numero,anio,JSON_UNQUOTE(JSON_EXTRACT(datos,'$.ficha.siglas')) siglas FROM documentos WHERE estado='aprobado'")
        aprobados = {clave_codigo({**f, 'siglas': '' if f['siglas'] in (None, 'null') else f['siglas']}) for f in sql.fetchall()}
    return {clave: ids for clave, ids in grupos.items() if len(ids) > 1 or clave in aprobados}, aprobados


def criterio_del_revisor():
    """Movimiento que el revisor eligió, por tipo y carpeta, en las fichas ya aprobadas: {(carpeta, tipo): movimiento}.
    Solo cuenta si hay al menos 5 aprobadas y el 90 % o más coincide (p. ej. órdenes de servicio → Recibido)."""
    with conexion() as sql:
        sql.execute("SELECT JSON_UNQUOTE(JSON_EXTRACT(datos,'$.origen')) origen,tipo,movimiento FROM documentos "
                    "WHERE estado='aprobado' AND movimiento IN ('Emitido','Recibido')")
        conteo = collections.defaultdict(collections.Counter)
        for f in sql.fetchall():
            carpeta = str(f['origen'] or '').replace('\\', '/').rsplit('/', 1)[0] if '/' in str(f['origen'] or '').replace('\\', '/') else ''
            conteo[(carpeta, f['tipo'])][f['movimiento']] += 1
    criterio = {}
    for clave, votos in conteo.items():
        (movimiento, n), total = votos.most_common(1)[0], sum(votos.values())
        if total >= 5 and n / total >= 0.9:
            criterio[clave] = (movimiento, n, total)
    return criterio


def carpeta_de(doc):
    origen = str(doc.get('origen') or '').replace('\\', '/')
    return origen.rsplit('/', 1)[0] if '/' in origen else ''


class AprobacionEnBloque(BaseModel):
    model_config = ConfigDict(extra='forbid')
    aplicar: bool = False
    retirar_duplicados: bool = True


def huella_contenido(ficha):
    """Fecha y comienzo del asunto normalizados: con el mismo código, distinguen una copia del mismo papel
    de un número mal leído (misma «0618» pero otro servicio)."""
    asunto = re.sub(r'[^a-z0-9]', '', normalizar(str(ficha.get('asunto') or '')))[:20]
    return (str(ficha.get('fecha') or '')[:10], asunto)


def duplicados_exactos(pendientes):
    """Pendientes que son otra copia del mismo documento: mismo código, misma fecha y mismo asunto que un
    aprobado, o que otro pendiente (de esos se conserva el primero). {id: descripción del original}."""
    with conexion() as sql:
        sql.execute("SELECT id,nombre,tipo,numero,anio,JSON_UNQUOTE(JSON_EXTRACT(datos,'$.ficha.siglas')) siglas,"
                    "JSON_UNQUOTE(JSON_EXTRACT(datos,'$.ficha.fecha')) fecha,JSON_UNQUOTE(JSON_EXTRACT(datos,'$.ficha.asunto')) asunto "
                    "FROM documentos WHERE estado='aprobado'")
        archivados = {}
        for f in sql.fetchall():
            ficha = {k: (None if f[k] in (None, 'null') else f[k]) for k in ('tipo', 'numero', 'anio', 'siglas', 'fecha', 'asunto')}
            if (clave := clave_codigo(ficha)):
                archivados.setdefault((clave, huella_contenido(ficha)), f"{f['nombre']} ({f['id'][:10]})")
    copias, vistos = {}, {}
    for doc in sorted(pendientes, key=lambda d: d['id']):
        if not (clave := clave_codigo(doc['ficha'])) or not huella_contenido(doc['ficha'])[0]:
            continue  # sin código o sin fecha no se puede asegurar que sea el mismo papel
        llave = (clave, huella_contenido(doc['ficha']))
        if llave in archivados:
            copias[doc['id']] = archivados[llave]
        elif llave in vistos:
            copias[doc['id']] = vistos[llave]
        else:
            vistos[llave] = f"{doc.get('nombre') or doc['original']} ({doc['id'][:10]}, pendiente)"
    return copias


@app.post('/api/documentos/aprobar-completas')
def aprobar_completas(datos: AprobacionEnBloque, usuario: Usuario):
    """Aprueba de una vez las fichas pendientes completas: todos los datos obligatorios, ningún campo marcado
    «para revisar», sin clasificación contradictoria y sin otro documento con el mismo código. Sin «aplicar»
    solo cuenta cuáles y por qué no se aprueban las demás."""
    permiso(usuario, 'aprobar')
    pendientes = list(repo.listar('pendiente', False))
    copias = duplicados_exactos(pendientes) if datos.retirar_duplicados else {}
    pendientes = [d for d in pendientes if d['id'] not in copias]
    duplicados, _ = duplicados_pendientes(pendientes)
    criterio = criterio_del_revisor()
    listas, motivos = [], collections.Counter()
    for doc in pendientes:
        ficha, evidencia = doc.get('ficha') or {}, doc.get('evidencia') or {}
        if doc.get('clasificacion_conflictiva'):
            motivos['clasificación contradictoria'] += 1; continue
        dudosos = {campo for campo, e in evidencia.items() if isinstance(e, dict) and e.get('requiere_revision')}
        # Si lo único dudoso es el movimiento y el revisor ya decidió ese tipo en esta carpeta, vale su criterio.
        if dudosos == {'movimiento'} and (decidido := criterio.get((carpeta_de(doc), ficha.get('tipo')))):
            movimiento, n, total = decidido
            ficha = {**ficha, 'movimiento': movimiento}
            evidencia = {**evidencia, 'movimiento': {**evidencia['movimiento'], 'requiere_revision': False,
                         'origen': f'Criterio del revisor: {n} de {total} fichas aprobadas de este tipo en esta carpeta son «{movimiento}»'}}
            doc = {**doc, 'ficha': ficha, 'evidencia': evidencia}
            dudosos = set()
        if dudosos:
            motivos['tiene datos marcados para revisar'] += 1; continue
        if (clave := clave_codigo(ficha)) in duplicados:
            motivos['posible duplicado'] += 1; continue
        try:
            candidata = Ficha(**{k: v for k, v in ficha.items() if k in Ficha.model_fields and v not in (None,)},
                              version=doc.get('version', 0), observacion='Aprobada en bloque: ficha completa, sin datos por revisar')
            if not tipo_canonico(candidata.tipo):
                raise ValueError('tipo')
        except (ValueError, TypeError):
            motivos['faltan datos obligatorios'] += 1; continue
        if datos_faltantes(candidata, doc):
            motivos['falta la fecha o el destinatario'] += 1; continue
        listas.append((doc, candidata))
    resumen = {'aprobables': len(listas), 'revisar': dict(motivos), 'total': len(pendientes) + len(copias), 'copias': len(copias),
               'ejemplos': [d.get('nombre') or d['original'] for d, _ in listas[:5]]}
    if not datos.aplicar:
        return resumen
    retiradas = 0
    for clave, original in copias.items():
        try:
            eliminar_pendiente(clave, usuario, motivo=f'Copia del mismo documento (código, fecha y asunto): {original}'[:300])
            retiradas += 1
        except HTTPException:
            pass
    aprobadas = 0
    for doc, candidata in listas:
        try:
            comprobar_revision(doc, candidata)
        except HTTPException:
            continue
        archivar(doc, candidata, usuario)
        aprobadas += bool(repo.guardar_pendiente(doc, actor=usuario['uid'], motivo=candidata.observacion))
    return {**resumen, 'aprobadas': aprobadas, 'retiradas': retiradas,
            'mensaje': f'Se aprobaron {aprobadas} de {len(listas)} fichas completas'
                       + (f' y se enviaron a la papelera {retiradas} copias repetidas' if retiradas else '') + '.' + (' Algunas cambiaron mientras tanto: vuelve a intentarlo.' if aprobadas < len(listas) else '')}


@app.get('/api/documentos/pendientes/duplicados')
def pendientes_duplicados(usuario: Usuario):
    """Ids de pendientes que repiten el código de otra ficha (pendiente o ya aprobada)."""
    permiso(usuario, 'aprobar')
    pendientes = list(repo.listar('pendiente', False))
    duplicados, aprobados = duplicados_pendientes(pendientes)
    return {'ids': sorted({i for ids in duplicados.values() for i in ids}),
            'grupos': [{'ids': ids, 'ya_aprobado': clave in aprobados} for clave, ids in duplicados.items()]}


# Correspondencia y conformidades: siempre van dirigidas a alguien. Acuerdos, resoluciones y anexos no.
TIPOS_CON_DESTINATARIO = {'carta', 'carta multiple', 'memorando', 'memorando multiple', 'oficio', 'informe',
                          'conformidad de servicio', 'conformidad de compra'}


def datos_faltantes(ficha, doc=None):
    """Datos que todo documento de su tipo debería tener y que la ficha deja vacíos.
    Con `doc`, no cuenta los que una persona ya confirmó que el documento no indica
    (casilla «Revisé el PDF y el documento no indica…»): esa ficha no vuelve a pedirse."""
    datos = ficha if isinstance(ficha, dict) else ficha.model_dump()
    faltan = [] if datos.get('fecha') else ['la fecha']
    if normalizar(datos.get('tipo') or '') in TIPOS_CON_DESTINATARIO and not str(datos.get('destinatario') or '').strip():
        faltan.append('el destinatario')
    confirmados = ((doc or {}).get('sin_dato_en_documento') or {}).get('campos') or []
    return [campo for campo in faltan if campo not in confirmados]


def comprobar_revision(doc, ficha, correccion=False):
    if ficha.version is None:
        raise HTTPException(422, 'La revisión requiere la versión actual de la ficha. Actualiza la página.')
    if ficha.version is not None and ficha.version != doc.get('version', 0):
        raise HTTPException(409, 'Otra persona modificó la ficha. Actualiza antes de guardar.')
    canonico = tipo_canonico(ficha.tipo)
    if not canonico:
        raise HTTPException(422, 'Selecciona un tipo documental del catálogo.')
    ficha.tipo = canonico
    if correccion and len(ficha.observacion.strip()) < 10:
        raise HTTPException(422, 'Explica el motivo de la corrección (mínimo 10 caracteres).')
    if ficha.fecha and ficha.fecha.year != ficha.anio:
        # Basta con confirmar la verificación; el motivo escrito es opcional.
        if not ficha.confirmar_discrepancia:
            raise HTTPException(422, 'La fecha y el año difieren. Verifica el PDF y marca la casilla de confirmación.')
        doc['discrepancia_justificada'] = {'fecha': str(ficha.fecha), 'anio': ficha.anio,
                                           'motivo': ficha.observacion.strip() or 'Confirmado tras verificar el PDF'}
    else:
        doc.pop('discrepancia_justificada', None)
    if (faltan := datos_faltantes(ficha, doc)) and not ficha.confirmar_incompleta:
        raise HTTPException(422, f'Falta {" y ".join(faltan)}. Búscalo en el PDF; si de verdad no aparece, '
                                 'marca la casilla de confirmación.')
    # Lo confirmado queda guardado en el documento: no vuelve a salir en «Fichas incompletas» ni a pedirse.
    ausentes = datos_faltantes(ficha)
    if not ausentes:
        doc.pop('sin_dato_en_documento', None)
    elif faltan:
        doc['sin_dato_en_documento'] = {'campos': ausentes, 'fecha': ahora(),
                                        'motivo': ficha.observacion.strip() or 'Confirmado tras revisar el PDF'}
    else:
        previo = doc.get('sin_dato_en_documento') or {}
        doc['sin_dato_en_documento'] = {**previo, 'campos': [c for c in ausentes if c in (previo.get('campos') or [])]}


@app.post('/api/documentos/{clave}/faltantes')
def buscar_datos_faltantes(clave: str, usuario: Usuario, anio: int | None = Query(None, ge=1900, le=2100)):
    """Ficha con la fecha o el destinatario vacíos (aprobada, o pendiente ya leída): vuelve a leer el PDF
    y propone los valores encontrados. No guarda nada; la persona los revisa y guarda.
    `anio`: el año de la ficha en pantalla, si la guardada (pendiente) aún no lo tiene."""
    permiso(usuario, 'aprobar')
    doc = buscar_documento(clave)
    puede_ver(usuario, doc)
    ficha = dict(doc.get('ficha') or {})
    if anio and not ficha.get('anio'):
        ficha['anio'] = anio
    valores, evidencia = buscar_faltantes(
        ficha, doc.get('paginas') or [], lambda: repo.pdf(clave),
        buscar_destinatario=normalizar(ficha.get('tipo') or '') in TIPOS_CON_DESTINATARIO,
        transcribir=ia.transcribir_linea_fecha if ia.habilitada() else None,
        leer_formulario=ia.leer_formulario_solicitud if ia.habilitada() else None,
        fecha_acta=ia.transcribir_fecha_acta if ia.habilitada() else None)
    return {'valores': valores, 'evidencia': evidencia,
            'siguen_faltando': datos_faltantes({**ficha, **valores}, doc)}


@app.put('/api/documentos/{clave}/ficha')
def corregir_ficha(clave: str, ficha: Ficha, usuario: Usuario):
    permiso(usuario, 'aprobar')
    doc = buscar_documento(clave)
    if doc['estado'] != 'aprobado':
        raise HTTPException(409, 'Solo se corrigen aquí fichas aprobadas.')
    comprobar_revision(doc, ficha, correccion=True)
    aprobado, aprobado_por = doc.get('aprobado'), doc.get('aprobado_por')
    archivar(doc, ficha, usuario)
    doc.update(aprobado=aprobado, aprobado_por=aprobado_por, modificado=ahora(), modificado_por=usuario['uid'])
    if not repo.guardar(doc, 'aprobado', usuario['uid'], ficha.observacion):
        raise HTTPException(409, 'La ficha cambió durante la edición. Actualiza la pantalla.')
    return ficha_publica(doc)


@app.get('/api/documentos/{clave}/historial')
def historial(clave: str, usuario: Usuario):
    import json
    doc = buscar_documento(clave)
    puede_ver(usuario, doc)
    with conexion() as sql:
        sql.execute('SELECT r.*,u.nombre usuario FROM revisiones_documento r LEFT JOIN usuarios u ON u.id=r.usuario_id '
                    'WHERE documento_id=%s ORDER BY r.id DESC LIMIT 200', (clave,))
        filas = sql.fetchall()
    for fila in filas:
        for campo in ('datos_anteriores', 'datos_nuevos'):
            fila[campo] = json.loads(fila[campo] or '{}')
    return filas


@app.get('/api/vivo', include_in_schema=False)
def vivo():
    """Comprobación sin sesión para el servidor (Docker, balanceador): responde 200 solo si MySQL contesta.
    No devuelve datos del archivo."""
    try:
        with conexion() as sql:
            sql.execute('SELECT 1')
    except MySQLError:
        return JSONResponse(status_code=503, content={'estado': 'sin base de datos'})
    return {'estado': 'disponible'}


@app.get('/api/salud')
def salud(usuario: Usuario):
    with conexion() as sql:
        sql.execute('SELECT 1')
    return {'estado': 'disponible', 'base_datos': 'MySQL/MariaDB externo',
            'ocr_disponible': bool(tesseract_ejecutable())}


@app.exception_handler(PDFNoEncontrado)
async def pdf_faltante(request, error):
    import logging
    logging.getLogger('archivo').error('Falta el PDF %s solicitado en %s', error, request.url.path)
    return JSONResponse(status_code=410, content={'detail':
        'La ficha existe, pero su archivo PDF no se encuentra en el servidor. '
        'Pide al administrador que lo recupere desde un respaldo o vuelve a cargar el PDF original.'})


@app.exception_handler(MySQLError)
async def error_mysql(request, error):
    import logging
    logging.getLogger('archivo').exception('Error de base de datos en %s', request.url.path, exc_info=error)
    return JSONResponse(status_code=503, content={'detail': mensaje_mysql(error)})


def nombre_archivo(ficha):
    return nombre_desde_ficha(ficha.model_dump(mode='json'))


def archivar(doc, ficha, usuario):
    if ficha.nombre_documento is not None:
        establecer_nombre(doc, ficha.nombre_documento)
    doc.pop("motivo_revision", None)
    doc.update(
        ficha=ficha.model_dump(mode="json"), estado="aprobado",
        nombre=doc.get('nombre_personalizado') or nombre_archivo(ficha),
        carpeta=[str(ficha.anio), ficha.tipo, "Emitidos" if ficha.movimiento == "Emitido" else "Recibidos"],
        aprobado=ahora(), aprobado_por=usuario["uid"],
    )


def establecer_nombre(doc, nombre):
    try:
        nombre = validar_nombre(nombre) if nombre.strip() else None
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if nombre:
        doc['nombre_personalizado'] = nombre
        doc['nombre'] = nombre
    else:
        doc.pop('nombre_personalizado', None)
        doc['nombre'] = sugerencia_nombre(doc)['nombre'] or nombre_desde_ficha(doc['ficha']) or doc['original']


class CambioNombre(BaseModel):
    model_config = ConfigDict(extra='forbid')
    nombre: str = Field(max_length=240)
    version: int = Field(ge=0)


@app.patch('/api/documentos/{clave}/nombre')
def editar_nombre(clave: str, cambio: CambioNombre, usuario: Usuario):
    doc = buscar_documento(clave)
    puede_ver(usuario, doc)
    if doc['estado'] == 'pendiente':
        permiso(usuario, 'cargar')
    else:
        permiso(usuario, 'aprobar')
    if cambio.version != doc.get('version', 0):
        raise HTTPException(409, 'La ficha cambió. Actualiza la página antes de editar el nombre.')
    anterior = doc.get('nombre') or doc['original']
    establecer_nombre(doc, cambio.nombre)
    if not repo.guardar(doc, doc['estado'], usuario['uid'], f"Nombre: {anterior} → {doc['nombre']}", accion='renombrar'):
        raise HTTPException(409, 'Otra persona modificó la ficha. Actualiza la página.')
    return ficha_publica(doc)


@app.get("/api/documentos/{clave}/pdf")
def ver_pdf(clave: str, usuario: Usuario):
    doc = buscar_documento(clave)
    puede_ver(usuario, doc)
    nombre = quote(doc.get("nombre", doc["original"]), safe="")
    return Response(
        repo.pdf(clave), media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{nombre}"},
    )


@app.get("/api/documentos/{clave}/paginas/{numero}")
def ver_pagina(clave: str, numero: int, usuario: Usuario):
    """Imagen PNG de una página: visor para celulares que no muestran PDF en un iframe."""
    doc = buscar_documento(clave)
    puede_ver(usuario, doc)
    contenido = repo.pdf(clave)
    import io
    import pypdfium2
    from lectura import PDFIUM_LOCK
    try:
        with PDFIUM_LOCK:
            pdf = pypdfium2.PdfDocument(contenido)
            try:
                total = len(pdf)
                if not 1 <= numero <= total:
                    raise HTTPException(404, 'La página no existe.')
                pagina = pdf[numero - 1]
                ancho = pagina.get_width() or 1
                imagen = pagina.render(scale=min(2.0, 1400 / ancho)).to_pil()
            finally:
                pdf.close()
    except pypdfium2.PdfiumError as error:
        raise HTTPException(422, 'El PDF está dañado o protegido y no se puede mostrar como imagen.') from error
    salida = io.BytesIO()
    imagen.convert('RGB').save(salida, format='PNG', optimize=True)
    return Response(salida.getvalue(), media_type='image/png', headers={'X-Total-Paginas': str(total)})


@app.get("/api/documentos/{clave}/vinculados")
def documentos_vinculados(clave: str, usuario: Usuario):
    doc = buscar_documento(clave)
    puede_ver(usuario, doc)
    return [ficha_publica(adjunto) for adjunto in repo.vinculados(clave)]


ia.configurar(repo,buscar_documento,puede_ver)


@app.get('/{ruta_web:path}', include_in_schema=False)
def web_compilada(ruta_web: str):
    if ruta_web == 'api' or ruta_web.startswith('api/'):
        raise HTTPException(404, 'La operación solicitada no existe.')
    raiz = Path(os.getenv('ARCHIVO_WEB', Path(__file__).parent.parent / 'frontend' / 'dist')).resolve()
    archivo = (raiz / ruta_web).resolve()
    if not archivo.is_relative_to(raiz):
        raise HTTPException(404, 'La página no existe.')
    if archivo.is_file():
        # Windows puede registrar .js como text/plain; los módulos del navegador lo rechazan.
        tipo = {'.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css'}.get(archivo.suffix.lower())
        return FileResponse(archivo, media_type=tipo)
    if ruta_web and Path(ruta_web).suffix:
        raise HTTPException(404, 'El recurso no existe.')
    if not (raiz / 'index.html').is_file():
        raise HTTPException(404, 'Compila el frontend o inicia Vite para abrir el sistema.')
    return FileResponse(raiz / 'index.html')
