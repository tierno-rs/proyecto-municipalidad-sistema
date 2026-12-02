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

from lectura import TIPOS, completar_desde_archivo, leer_pdf, normalizar, sugerir, tesseract_ejecutable
from repositorio_mysql import MySQL
from mysql_db import conexion, mensaje_mysql
from usuarios import identidad, router as usuarios_router
from gestion import router as gestion_router
from integracion import auditar
from cargas import router as cargas_router, iniciar_trabajador
from respaldos import iniciar_respaldos_automaticos
from nombres import nombre_desde_ficha, sugerencia_nombre, validar_nombre
import ia
from avance import router as avance_router
from operaciones import router as operaciones_router
from starlette.concurrency import run_in_threadpool

repo = MySQL()
app = FastAPI(title="Archivo Digital de Gerencia", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(usuarios_router)
app.include_router(gestion_router)
app.include_router(cargas_router)
app.include_router(ia.router)
app.include_router(avance_router)
app.include_router(operaciones_router)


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
PERMISOS = {
    "consulta": {"leer"},
    "registro": {"leer", "cargar"},
    "revisor": {"leer", "cargar", "aprobar"},
    "admin": {"leer", "cargar", "aprobar"},
}


class Ficha(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    tipo: str
    numero: str = Field(pattern=r"^\d{1,8}(?:-[A-Za-z]{1,4})?$")
    anio: int = Field(ge=1900, le=9999)
    siglas: str = Field(default="", pattern=r"^[\w./-]{0,60}$")
    fecha: date | None = None
    asunto: str = Field(min_length=1, max_length=500)
    remitente: str = Field(default="", max_length=500)
    destinatario: str = Field(default="", max_length=500)
    presentado_por: str = Field(default="", max_length=500)
    movimiento: Literal["Recibido", "Emitido"]
    ubicacion_fisica: str = Field(default="", max_length=200)
    version: int | None = Field(default=None, ge=0, exclude=True)
    observacion: str = Field(default='', max_length=2000, exclude=True)
    confirmar_discrepancia: bool = Field(default=False, exclude=True)
    nombre_documento: str | None = Field(default=None, max_length=240, exclude=True)


def permiso(usuario, accion):
    if accion not in PERMISOS[usuario["rol"]]:
        raise HTTPException(403, "Tu cuenta no tiene permiso para esta operación.")


Usuario = Annotated[dict, Depends(identidad)]
Movimiento = Literal["", "Recibido", "Emitido"]


class NuevoAnio(BaseModel):
    anio: int = Field(ge=1900, le=9999)


@app.get('/api/anios')
def listar_anios(usuario: Usuario):
    with conexion() as sql:
        sql.execute('SELECT anio FROM anios_archivo ORDER BY anio DESC')
        return [fila['anio'] for fila in sql.fetchall()]


@app.post('/api/anios', status_code=201)
def crear_anio(datos: NuevoAnio, usuario: Usuario):
    permiso(usuario, 'cargar')
    with conexion() as sql:
        sql.execute('INSERT INTO anios_archivo (anio) VALUES (%s) ON DUPLICATE KEY UPDATE anio=VALUES(anio)', (datos.anio,))
        auditar(sql, usuario['uid'], 'crear_anio', 'anios_archivo', datos.anio)
    return {'anio': datos.anio}


@app.middleware("http")
async def proteger_respuestas(request, siguiente):
    origen = request.headers.get('origin')
    predeterminados = ','.join(
        f'http://{host}:{puerto}'
        for host in ('127.0.0.1', 'localhost')
        for puerto in (5173, 5174, 8000, 8001)
    )
    permitidos = {valor.strip() for valor in os.getenv('ARCHIVO_ORIGENES', predeterminados).split(',') if valor.strip()}
    if request.method not in ('GET', 'HEAD', 'OPTIONS') and origen and origen not in permitidos:
        return JSONResponse(status_code=403, content={'detail':
            'La dirección de esta página no está autorizada. Abre el sistema en '
            'http://127.0.0.1:5173 o configura ARCHIVO_ORIGENES en backend/.env.'},
            headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})
    respuesta = await siguiente(request)
    respuesta.headers["Cache-Control"] = "private, no-store"
    respuesta.headers["X-Content-Type-Options"] = "nosniff"
    respuesta.headers['Referrer-Policy'] = 'same-origin'
    respuesta.headers['X-Frame-Options'] = 'SAMEORIGIN'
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
        sql.execute("SELECT JSON_REMOVE(d.datos,'$.paginas') datos FROM documentos d LEFT JOIN documento_metricas m ON m.documento_id=d.id WHERE d.estado='aprobado' ORDER BY m.aprobado DESC,d.id LIMIT 4")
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
def eliminar_pendiente(clave: str, usuario: Usuario):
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
                {'nombre': doc.get('nombre') or doc['original'], 'motivo': 'Retirado de revisión por no corresponder al archivo municipal'}, documento=clave)
    return {'mensaje': 'Documento eliminado de la lista de revisión.'}


def ficha_publica(doc):
    resultado = {k: v for k, v in doc.items() if k != "paginas"}
    if doc["estado"] == "pendiente":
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
    resultado['campos_por_verificar'] = [campo for campo in ('tipo','numero','anio','siglas','fecha','asunto','movimiento','remitente','destinatario') if not ficha.get(campo) or (doc['estado']=='pendiente' and resultado.get('evidencia',{}).get(campo,{}).get('requiere_revision'))]
    resultado['discrepancia_fecha'] = bool(ficha.get('fecha') and str(ficha.get('anio')) != str(ficha['fecha'])[:4])
    resultado['sugerencia_nombre'] = sugerencia_nombre(resultado)
    return resultado


@app.get("/api/sesion")
def sesion(usuario: Usuario):
    return {"rol": usuario["rol"], "permisos": sorted(PERMISOS[usuario["rol"]])}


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
    doc = {
        "id": clave, "original": original, "origen": origen, "estado": "pendiente",
        "ficha": sugerencia, "evidencia": evidencia, "paginas": paginas, "avisos": avisos,
        "creado": ahora(), "creado_por": usuario["uid"],
    }
    if "aprobar" in PERMISOS[usuario["rol"]] and os.getenv('ARCHIVO_AUTOAPROBAR', '1') == '1':
        clasificar_automaticamente(doc, usuario, movimiento_lote)
    if not repo.crear(doc, contenido):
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
):
    if pagina is not None and not q.strip() and not numero.strip():
        propietario = usuario['uid'] if estado == 'pendiente' and 'aprobar' not in PERMISOS[usuario['rol']] else None
        filas,total=repo.paginar(estado,pagina,limite,anio,tipo,movimiento,propietario)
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
    incluir_texto = bool(consulta and rol in ("", "mencion"))
    for doc in repo.listar(estado, incluir_texto, anio, tipo, movimiento):
        if estado == "pendiente" and "aprobar" not in PERMISOS[usuario["rol"]] and doc["creado_por"] != usuario["uid"]:
            continue
        publico = ficha_publica(doc)
        ficha = publico["ficha"]
        if (anio and ficha.get("anio") != anio) or (tipo and ficha.get("tipo") != tipo) or (movimiento and ficha.get("movimiento") != movimiento):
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
            elif not coincide_busqueda(consulta, metadatos + " " + texto):
                continue
        total_encontrados += 1
        orden = (prioridad, ficha.get('fecha') or doc['creado'][:10], doc['creado'])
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


def preparar_pendiente(doc, releer=False):
    paginas, avisos = doc["paginas"], doc["avisos"]
    falta_titulo = not doc['ficha'].get('tipo') and not doc['evidencia'].get('titulo_documento') and not doc.get('titulo_analizado')
    numero_sospechoso = bool(re.fullmatch(r'2\d{4,7}', str(doc['ficha'].get('numero',''))))
    referencia,_=sugerir([Path(doc['original']).stem])
    numero_contradictorio=bool(referencia.get('numero') and str(referencia['numero']).lstrip('0') != str(doc['ficha'].get('numero','')).lstrip('0') and doc.get('motor_ocr_version') != 2)
    nuevas_pruebas = None
    if releer or numero_contradictorio or numero_sospechoso or falta_titulo or (tesseract_ejecutable() and (not any(texto.strip() for texto in paginas) or any("Tesseract" in aviso for aviso in avisos))):
        try:
            _, nueva_evidencia, nuevas, avisos = leer_pdf(repo.pdf(doc["id"]))
            nuevas_pruebas = nueva_evidencia
            doc['motor_ocr_version'] = 2
        except (ValueError, PdfReadError, NotImplementedError) as error:
            raise HTTPException(422, "El PDF no se pudo volver a leer.") from error
        paginas = [texto if len(texto.strip()) >= 25 or not anterior else anterior
                   for texto, anterior in zip_longest(nuevas, paginas, fillvalue="")]
        doc['titulo_analizado'] = True
        if nueva_evidencia.get('titulo_documento'):
            doc['evidencia']['titulo_documento'] = nueva_evidencia['titulo_documento']
        elif releer:
            doc['evidencia'].pop('titulo_documento', None)
    ficha, evidencia = sugerir(paginas)
    completar_desde_archivo(ficha, evidencia, doc["original"], doc["origen"], paginas, permitir_contexto=True)
    if nuevas_pruebas and nuevas_pruebas.get('numero',{}).get('validacion'):
        evidencia['numero'].update({k:v for k,v in nuevas_pruebas['numero'].items() if k in ('validacion','lecturas','origen','requiere_revision')})
    doc.update(ficha={**doc["ficha"], **ficha}, evidencia={**doc["evidencia"], **evidencia}, paginas=paginas, avisos=avisos)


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


def clasificar_automaticamente(doc, usuario, movimiento_lote):
    datos = doc["ficha"]
    if doc.get('evidencia', {}).get('asunto', {}).get('contextual'):
        doc['motivo_revision'] = 'El asunto es un extracto de VISTO. Verifica el contexto antes de aprobar.'
        return
    if doc.get('evidencia', {}).get('numero', {}).get('requiere_revision'):
        doc['motivo_revision'] = 'El número del documento necesita comprobación: las lecturas o el nombre original no coinciden.'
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
    if any(origen.get(campo) and equivalente(campo, datos.get(campo)) != equivalente(campo, origen[campo]) for campo in ("tipo", "anio", "numero")):
        doc["motivo_revision"] = "El encabezado y el nombre del PDF contienen datos distintos."
        return
    if not datos.get("movimiento"):
        if movimiento_lote:
            datos["movimiento"] = movimiento_lote
        elif datos.get("tipo") == "Acuerdo" and any(re.sub(r"[^A-Z]", "", str(codigo or "").upper()) in ("MDTCM", "CMMDT") for codigo in (datos.get("siglas"), origen.get("siglas"))):
            datos["movimiento"] = "Recibido"
    if datos.get("tipo") not in TIPOS[:-1]:
        doc["motivo_revision"] = "Confirma el tipo documental."
        return
    if any('no se pudo' in aviso.lower() for aviso in doc.get('avisos', [])):
        doc['motivo_revision'] = 'Verifica la fecha y la lectura incompleta del PDF antes de aprobar.'
        return
    try:
        ficha = Ficha.model_validate(datos)
    except ValidationError:
        doc["motivo_revision"] = "Revisa el número, año, asunto y movimiento de la ficha."
        return
    if ficha.fecha and ficha.fecha.year != ficha.anio:
        doc["motivo_revision"] = "La fecha y el año del documento son distintos."
        return
    nombre = nombre_archivo(ficha)
    if repo.existe_nombre(nombre):
        doc["motivo_revision"] = "El código ya está registrado. Revisa si corresponde a una versión o anexo."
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
    if ficha.tipo not in TIPOS:
        raise HTTPException(422, "Selecciona un tipo documental válido.")
    comprobar_revision(doc, ficha)
    archivar(doc, ficha, usuario)
    if not repo.guardar_pendiente(doc, actor=usuario['uid'], motivo=ficha.observacion):
        raise HTTPException(409, "La ficha cambió mientras la revisabas. Actualiza la pantalla.")
    return ficha_publica(doc)


def comprobar_revision(doc, ficha, correccion=False):
    if ficha.version is None:
        raise HTTPException(422, 'La revisión requiere la versión actual de la ficha. Actualiza la página.')
    if ficha.version is not None and ficha.version != doc.get('version', 0):
        raise HTTPException(409, 'Otra persona modificó la ficha. Actualiza antes de guardar.')
    if ficha.tipo not in TIPOS:
        raise HTTPException(422, 'Selecciona un tipo documental válido.')
    if correccion and len(ficha.observacion.strip()) < 10:
        raise HTTPException(422, 'Explica el motivo de la corrección (mínimo 10 caracteres).')
    if ficha.fecha and ficha.fecha.year != ficha.anio:
        if not ficha.confirmar_discrepancia or len(ficha.observacion.strip()) < 15:
            raise HTTPException(422, 'La fecha y el año difieren. Verifica el PDF y confirma la discrepancia con una justificación de al menos 15 caracteres.')
        doc['discrepancia_justificada'] = {'fecha': str(ficha.fecha), 'anio': ficha.anio, 'motivo': ficha.observacion}
    else:
        doc.pop('discrepancia_justificada', None)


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


@app.get('/api/salud')
def salud(usuario: Usuario):
    with conexion() as sql:
        sql.execute('SELECT 1')
    return {'estado': 'disponible', 'base_datos': 'MySQL/MariaDB externo',
            'ocr_disponible': bool(tesseract_ejecutable())}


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
