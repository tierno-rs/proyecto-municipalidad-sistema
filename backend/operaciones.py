"""Expedientes, plazos, papelera y reportes del archivo municipal."""
import csv
import io
import json
import os
import hashlib
from pathlib import Path
from datetime import datetime, timedelta, timezone, date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response, FileResponse
from pydantic import BaseModel, ConfigDict, Field
from pymysql.err import IntegrityError
from mysql_db import conexion
from usuarios import identidad
from integracion import auditar

router = APIRouter(prefix='/api/operaciones')
Usuario = Annotated[dict, Depends(identidad)]


def admin(usuario):
    if usuario['rol'] != 'admin':
        raise HTTPException(403, 'Solo el administrador puede gestionar la papelera.')


@router.get('/papelera')
def papelera(usuario: Usuario, pagina: int = Query(1, ge=1)):
    admin(usuario)
    with conexion() as sql:
        sql.execute("SELECT COUNT(*) total FROM documentos WHERE estado='eliminado'")
        total = sql.fetchone()['total']
        sql.execute("SELECT id,COALESCE(NULLIF(nombre,''),JSON_UNQUOTE(JSON_EXTRACT(datos,'$.original'))) nombre,NULLIF(JSON_UNQUOTE(JSON_EXTRACT(datos,'$.eliminado')),'null') eliminado FROM documentos WHERE estado='eliminado' ORDER BY id LIMIT 30 OFFSET %s", ((pagina-1)*30,))
        filas = sql.fetchall()
    return {'items': filas, 'total': total}


@router.post('/papelera/{clave}/restaurar')
def restaurar(clave: str, usuario: Usuario):
    admin(usuario)
    with conexion() as sql:
        sql.execute('SELECT estado,datos FROM documentos WHERE id=%s FOR UPDATE', (clave,))
        fila = sql.fetchone()
        if not fila or fila['estado'] != 'eliminado':
            raise HTTPException(409, 'El documento ya no está en la papelera.')
        original = Path(os.getenv('ARCHIVO_DATA', Path(__file__).parent / 'data')) / 'pdf' / clave
        if not original.is_file() or hashlib.sha256(original.read_bytes()).hexdigest() != clave:
            raise HTTPException(409, 'El PDF original no está disponible o su integridad no es correcta. Recupera el archivo desde un respaldo.')
        doc = json.loads(fila['datos'])
        doc.update(estado='pendiente', version=doc.get('version', 0)+1)
        doc.pop('eliminado', None); doc.pop('eliminado_por', None)
        sql.execute("UPDATE documentos SET estado='pendiente',datos=%s WHERE id=%s", (json.dumps(doc, ensure_ascii=False), clave))
        auditar(sql, usuario['uid'], 'restaurar_documento', 'documentos', clave, {'nombre': doc.get('nombre') or doc['original']}, documento=clave)
    return {'mensaje': 'Documento restaurado y enviado a revisión.'}


@router.get('/papelera/{clave}/pdf')
def previsualizar_papelera(clave: str, usuario: Usuario):
    admin(usuario)
    with conexion() as sql:
        sql.execute("SELECT id FROM documentos WHERE id=%s AND estado='eliminado'", (clave,))
        if not sql.fetchone():
            raise HTTPException(404, 'El documento no está en la papelera.')
        ruta = Path(os.getenv('ARCHIVO_DATA', Path(__file__).parent / 'data')) / 'pdf' / clave
        if not ruta.is_file():
            raise HTTPException(404, 'El PDF original no está disponible.')
        auditar(sql, usuario['uid'], 'ver_pdf_papelera', 'documentos', clave, documento=clave)
    return FileResponse(ruta, media_type='application/pdf', headers={'Content-Disposition':'inline; filename="documento-papelera.pdf"'})


class Expediente(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    codigo: str = Field(min_length=1, max_length=80)
    titulo: str = Field(min_length=3, max_length=254)
    descripcion: str = Field(default='', max_length=4000)
    estado: Literal['pendiente', 'en_atencion', 'concluido'] = 'pendiente'
    responsable_id: Annotated[str, Field(pattern=r'^[a-f0-9]{32}$')] | None = None
    vence: date | None = None
    version: int = Field(default=1, ge=1)
    motivo_cierre: str = Field(default='', max_length=2000)


def editor(usuario):
    if usuario['rol'] not in ('admin', 'revisor', 'registro'):
        raise HTTPException(403, 'Tu cuenta solo permite consultar expedientes.')


def validar_cierre(datos):
    if datos.estado == 'concluido' and len(datos.motivo_cierre.strip()) < 15:
        raise HTTPException(422, 'Explica el motivo de cierre con al menos 15 caracteres.')


def autorizado(sql, eid, usuario):
    editor(usuario)
    sql.execute('SELECT * FROM expedientes WHERE id=%s FOR UPDATE', (eid,))
    anterior = sql.fetchone()
    if not anterior:
        raise HTTPException(404, 'El expediente no existe.')
    if usuario['rol'] == 'registro' and anterior['creado_por'] != usuario['uid'] and anterior['responsable_id'] != usuario['uid']:
        raise HTTPException(403, 'Solo puedes editar tus propios expedientes o los que tienes asignados.')
    return anterior


def validar_responsable(sql, datos, usuario, anterior=None):
    previo = anterior['responsable_id'] if anterior else None
    if datos.responsable_id != previo and usuario['rol'] not in ('admin', 'revisor'):
        raise HTTPException(403, 'Solo administradores y revisores pueden asignar responsables.')
    if datos.responsable_id:
        sql.execute("SELECT id FROM usuarios WHERE id=%s AND activo=1 AND rol IN ('admin','revisor','registro')", (datos.responsable_id,))
        if not sql.fetchone():
            raise HTTPException(422, 'El responsable debe ser un usuario activo con permiso de trabajo.')


@router.get('/responsables')
def responsables(usuario: Usuario):
    if usuario['rol'] not in ('admin', 'revisor'):
        return []
    with conexion() as sql:
        sql.execute("SELECT id,nombre FROM usuarios WHERE activo=1 AND rol IN ('admin','revisor','registro') ORDER BY nombre")
        return sql.fetchall()


@router.get('/expedientes')
def expedientes(usuario: Usuario, q: str = Query('', max_length=200), pagina: int = Query(1, ge=1)):
    with conexion() as sql:
        # % y _ se buscan como texto literal, no como comodines de LIKE.
        filtro = '%' + q.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        sql.execute('SELECT COUNT(*) total FROM expedientes WHERE codigo LIKE %s OR titulo LIKE %s', (filtro, filtro))
        total = sql.fetchone()['total']
        sql.execute('SELECT e.*,u.nombre responsable,(SELECT COUNT(*) FROM expediente_documentos d WHERE d.expediente_id=e.id) documentos '
                    'FROM expedientes e LEFT JOIN usuarios u ON u.id=e.responsable_id WHERE e.codigo LIKE %s OR e.titulo LIKE %s '
                    'ORDER BY e.actualizado DESC,e.id DESC LIMIT 30 OFFSET %s', (filtro, filtro, (pagina-1)*30))
        filas = sql.fetchall()
    hoy = datetime.now(timezone(timedelta(hours=-5))).date()
    for f in filas:
        f['dias_restantes'] = (f['vence'] - hoy).days if f['vence'] and f['estado'] != 'concluido' else None
    return {'items': filas, 'total': total}


@router.post('/expedientes', status_code=201)
def crear(datos: Expediente, usuario: Usuario):
    editor(usuario)
    validar_cierre(datos)
    try:
        with conexion() as sql:
            validar_responsable(sql, datos, usuario)
            sql.execute('INSERT INTO expedientes (codigo,titulo,descripcion,estado,responsable_id,vence,creado_por,cerrado,motivo_cierre) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                        (datos.codigo, datos.titulo, datos.descripcion, datos.estado, datos.responsable_id, datos.vence, usuario['uid'], datetime.now(timezone.utc).replace(tzinfo=None) if datos.estado=='concluido' else None, datos.motivo_cierre if datos.estado=='concluido' else ''))
            eid = sql.lastrowid
            auditar(sql, usuario['uid'], 'crear_expediente', 'expedientes', eid, datos.model_dump(mode='json'))
    except IntegrityError as error:
        if error.args[0] == 1062:
            raise HTTPException(409, 'Ya existe un expediente con ese código.') from error
        raise
    return {'id': eid, 'mensaje': 'Expediente creado.'}


@router.get('/expedientes/{eid}')
def detalle_expediente(eid: int, usuario: Usuario):
    with conexion() as sql:
        sql.execute('SELECT e.*,u.nombre responsable FROM expedientes e LEFT JOIN usuarios u ON u.id=e.responsable_id WHERE e.id=%s', (eid,))
        fila=sql.fetchone()
    if not fila:
        raise HTTPException(404,'El expediente no existe.')
    return fila


@router.put('/expedientes/{eid}')
def actualizar(eid: int, datos: Expediente, usuario: Usuario):
    editor(usuario)
    validar_cierre(datos)
    try:
        with conexion() as sql:
            anterior = autorizado(sql, eid, usuario)
            if anterior['version'] != datos.version:
                raise HTTPException(409, 'Otra persona modificó el expediente. Actualiza antes de guardar.')
            validar_responsable(sql, datos, usuario, anterior)
            cerrado = (anterior.get('cerrado') or datetime.now(timezone.utc).replace(tzinfo=None)) if datos.estado=='concluido' else None
            sql.execute('UPDATE expedientes SET codigo=%s,titulo=%s,descripcion=%s,estado=%s,responsable_id=%s,vence=%s,cerrado=%s,motivo_cierre=%s,version=version+1 WHERE id=%s',
                        (datos.codigo, datos.titulo, datos.descripcion, datos.estado, datos.responsable_id, datos.vence, cerrado, datos.motivo_cierre if datos.estado=='concluido' else '', eid))
            auditar(sql, usuario['uid'], 'editar_expediente', 'expedientes', eid,
                    {'anterior': anterior, 'nuevo': {**datos.model_dump(mode='json'), 'version':anterior['version']+1,
                     'cerrado':cerrado, 'motivo_cierre':datos.motivo_cierre if datos.estado=='concluido' else ''}})
    except IntegrityError as error:
        if error.args[0] == 1062:
            raise HTTPException(409, 'El código ya pertenece a otro expediente.') from error
        raise
    return {'mensaje': 'Expediente actualizado.'}


@router.get('/expedientes/{eid}/historial')
def historial_expediente(eid: int, usuario: Usuario):
    with conexion() as sql:
        sql.execute('SELECT id FROM expedientes WHERE id=%s', (eid,))
        if not sql.fetchone():
            raise HTTPException(404, 'El expediente no existe.')
        sql.execute("SELECT a.id,a.accion,DATE_SUB(a.creado,INTERVAL TIMESTAMPDIFF(SECOND,UTC_TIMESTAMP(),NOW()) SECOND) creado,a.detalle,u.nombre usuario FROM auditoria a LEFT JOIN usuarios u ON u.id=a.usuario_id WHERE a.entidad='expedientes' AND a.entidad_id=%s ORDER BY a.id DESC LIMIT 200", (str(eid),))
        filas=sql.fetchall()
    for f in filas:
        f['detalle']=json.loads(f['detalle'] or '{}')
        f['creado']=f['creado'].replace(tzinfo=timezone.utc).isoformat()
    return filas


@router.get('/expedientes/{eid}/documentos')
def documentos(eid: int, usuario: Usuario):
    with conexion() as sql:
        sql.execute("SELECT d.id,d.nombre,d.tipo,d.numero,d.anio FROM expediente_documentos x JOIN documentos d ON d.id=x.documento_id WHERE x.expediente_id=%s AND d.estado='aprobado' ORDER BY d.nombre", (eid,))
        return sql.fetchall()


@router.post('/expedientes/{eid}/documentos/{clave}')
def vincular(eid: int, clave: str, usuario: Usuario):
    with conexion() as sql:
        autorizado(sql, eid, usuario)
        sql.execute("SELECT id FROM documentos WHERE id=%s AND estado='aprobado' FOR UPDATE", (clave,))
        if not sql.fetchone():
            raise HTTPException(422, 'Solo puedes agregar documentos aprobados.')
        sql.execute('INSERT IGNORE INTO expediente_documentos VALUES (%s,%s)', (eid, clave))
        auditar(sql, usuario['uid'], 'agregar_documento_expediente', 'expedientes', eid, {'documento_id': clave}, documento=clave)
    return {'mensaje': 'Documento agregado al expediente.'}


@router.delete('/expedientes/{eid}/documentos/{clave}')
def desvincular(eid: int, clave: str, usuario: Usuario):
    with conexion() as sql:
        autorizado(sql, eid, usuario)
        sql.execute('DELETE FROM expediente_documentos WHERE expediente_id=%s AND documento_id=%s', (eid, clave))
        auditar(sql, usuario['uid'], 'retirar_documento_expediente', 'expedientes', eid, {'documento_id': clave})
    return {'mensaje': 'Documento retirado del expediente; permanece en el archivo.'}


@router.get('/alertas')
def alertas(usuario: Usuario):
    hoy = datetime.now(timezone(timedelta(hours=-5))).date()
    with conexion() as sql:
        sql.execute("SELECT e.id,e.codigo,e.titulo,e.vence,u.nombre responsable FROM expedientes e LEFT JOIN usuarios u ON u.id=e.responsable_id WHERE e.estado<>'concluido' AND e.vence<=%s ORDER BY e.vence LIMIT 100", (hoy+timedelta(days=7),))
        filas = sql.fetchall()
        sql.execute("SELECT COUNT(*) total FROM expedientes WHERE estado<>'concluido' AND vence<=%s", (hoy+timedelta(days=7),))
        total = sql.fetchone()['total']
    return {'total': total, 'items': [{**f, 'dias': (f['vence']-hoy).days} for f in filas]}


@router.get('/reporte')
def reporte(usuario: Usuario, formato: Literal['csv','pdf','xlsx']='csv', clase: Literal['documentos','expedientes']='documentos',
            anio: int | None=Query(None,ge=2000,le=2100), tipo: str=Query('',max_length=80),
            movimiento: Literal['','Emitido','Recibido']='', desde: date | None=None,hasta: date | None=None,
            estado: Literal['','pendiente','en_atencion','concluido']='',responsable_id: str=Query('',max_length=32)):
    if usuario['rol'] not in ('admin','revisor'):
        raise HTTPException(403,'Solo administradores y revisores pueden exportar reportes.')
    if desde and hasta and desde>hasta:
        raise HTTPException(422,'La fecha inicial no puede ser posterior a la final.')
    condiciones,valores=[],[]
    with conexion() as sql:
        if clase=='documentos':
            condiciones=["d.estado='aprobado'"]
            for campo,valor in (('d.anio',anio),('d.tipo',tipo),('d.movimiento',movimiento)):
                if valor:condiciones.append(campo+'=%s');valores.append(valor)
            # El periodo se filtra por la fecha del documento (la de la ficha), no por la fecha de registro.
            fecha_doc="JSON_UNQUOTE(JSON_EXTRACT(d.datos,'$.ficha.fecha'))"
            if desde:condiciones.append(fecha_doc+'>=%s');valores.append(desde.isoformat())
            if hasta:condiciones.append(fecha_doc+'<=%s');valores.append(hasta.isoformat())
            campo=lambda c:f"JSON_UNQUOTE(JSON_EXTRACT(d.datos,'$.ficha.{c}')) {c}"
            sql.execute("SELECT d.nombre,d.tipo,d.numero,d.anio,d.movimiento,"+','.join(campo(c) for c in ('fecha','remitente','destinatario','ubicacion_fisica','asunto'))
                        +",JSON_LENGTH(d.datos,'$.paginas') folios FROM documentos d WHERE "+' AND '.join(condiciones)
                        +" ORDER BY d.anio,"+fecha_doc+",d.nombre LIMIT 10001",valores)
            filas=sql.fetchall()
            limpio=lambda v:'' if v in (None,'null') else v
            encabezados=['Documento','Tipo','Número','Año','Fecha','Movimiento','Remitente','Destinatario','Asunto','Ubicación física','Folios']
            registros=[[f['nombre'],f['tipo'],f['numero'],f['anio'],limpio(f['fecha']),f['movimiento'],limpio(f['remitente']),limpio(f['destinatario']),
                        limpio(f['asunto']),limpio(f['ubicacion_fisica']),f['folios'] or ''] for f in filas]
            para_pdf=[[f['nombre'],f['tipo'],f['numero'],f['anio'],f['movimiento'],limpio(f['asunto']),
                       ' | '.join(p for p in (f"Fecha: {limpio(f['fecha']) or 'sin fecha'}",
                                              limpio(f['remitente']) and 'De: '+limpio(f['remitente']),
                                              limpio(f['destinatario']) and 'Para: '+limpio(f['destinatario'])) if p),
                       ' | '.join(p for p in (f"Folios: {f['folios'] or '-'}",
                                              limpio(f['ubicacion_fisica']) and 'Ubicación: '+limpio(f['ubicacion_fisica'])) if p)] for f in filas]
        else:
            for campo,valor in (('YEAR(e.creado)',anio),('e.estado',estado),('e.responsable_id',responsable_id)):
                if valor:condiciones.append(campo+'=%s');valores.append(valor)
            if desde:condiciones.append('DATE(e.creado)>=%s');valores.append(desde)
            if hasta:condiciones.append('DATE(e.creado)<=%s');valores.append(hasta)
            sql.execute('SELECT e.*,u.nombre responsable FROM expedientes e LEFT JOIN usuarios u ON u.id=e.responsable_id'+(' WHERE '+' AND '.join(condiciones) if condiciones else '')+' ORDER BY e.creado DESC,e.id DESC LIMIT 10001',valores)
            filas=sql.fetchall()
            encabezados=['Código','Título','Estado','Responsable','Vencimiento','Creado (Perú)','Cerrado UTC','Motivo de cierre']
            registros=[[f['codigo'],f['titulo'],f['estado'],f['responsable'],f['vence'],f['creado'],f['cerrado'],f['motivo_cierre']] for f in filas]
            para_pdf=[[f['codigo']+' - '+f['titulo'],'Expediente',f['id'],f['creado'].year,f['estado'],f"Responsable: {f['responsable'] or 'Sin asignar'}. Plazo: {f['vence'] or 'Sin fecha'}. {f['descripcion']} Cierre: {f['motivo_cierre'] or 'No registrado'}"] for f in filas]
        if len(filas)>10000:raise HTTPException(422,'El reporte supera 10 000 registros. Acota el año o periodo.')
        auditar(sql,usuario['uid'],'exportar_reporte',clase,anio or 'todos',{'formato':formato,'cantidad':len(filas),'tipo':tipo,'movimiento':movimiento,'desde':desde,'hasta':hasta,'estado':estado,'responsable':responsable_id})
    if formato=='csv':
        salida=io.StringIO();escritor=csv.writer(salida,delimiter=';');escritor.writerow(encabezados)
        escritor.writerows([["'"+str(v) if str(v).lstrip().startswith(('=','+','-','@')) else str(v if v is not None else '') for v in fila] for fila in registros])
        return Response(salida.getvalue().encode('utf-8-sig'),media_type='text/csv',headers={'Content-Disposition':f'attachment; filename="archivo-gerencia-{clase}.csv"'})
    if formato=='xlsx':
        from reporte_xlsx import libro_xlsx
        return Response(libro_xlsx(encabezados,registros,'Expedientes' if clase=='expedientes' else 'Documentos'),
                        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        headers={'Content-Disposition':f'attachment; filename="archivo-gerencia-{clase}.xlsx"'})
    from reporte_pdf import reporte_documentos
    return Response(reporte_documentos(para_pdf,anio,titulo='Reporte de expedientes' if clase=='expedientes' else 'Reporte documental'),media_type='application/pdf',headers={'Content-Disposition':f'attachment; filename="archivo-gerencia{"-expedientes" if clase=="expedientes" else ""}.pdf"'})


class UbicacionBloque(BaseModel):
    """«Cartas 001 a 120 de 2024 → Estante 2, Caja 5»: asigna la ubicación física a un grupo de fichas aprobadas."""
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    anio: int | None = Field(default=None, ge=2000, le=2100)
    tipo: str = Field(default='', max_length=80)
    movimiento: Literal['', 'Emitido', 'Recibido'] = ''
    numero_desde: int | None = Field(default=None, ge=0, le=99999999)
    numero_hasta: int | None = Field(default=None, ge=0, le=99999999)
    ubicacion: str = Field(min_length=2, max_length=200)
    solo_vacias: bool = True
    aplicar: bool = False


def _numero_entero(numero):
    digitos = ''.join(c for c in str(numero or '').split('-')[0] if c.isdigit())
    return int(digitos) if digitos else None


@router.post('/ubicacion')
def ubicacion_en_bloque(datos: UbicacionBloque, usuario: Usuario):
    """Sin «aplicar» solo cuenta qué fichas cambiarían; con «aplicar» guarda cada una con su historial."""
    if usuario['rol'] not in ('admin', 'revisor'):
        raise HTTPException(403, 'Solo administradores y revisores pueden asignar ubicaciones.')
    if not (datos.anio or datos.tipo):
        raise HTTPException(422, 'Indica al menos el año o el tipo documental, para no cambiar todo el archivo.')
    if datos.numero_desde is not None and datos.numero_hasta is not None and datos.numero_desde > datos.numero_hasta:
        raise HTTPException(422, 'El número inicial no puede ser mayor que el final.')
    from repositorio_mysql import MySQL
    repo = MySQL()
    condiciones, valores = ["estado='aprobado'"], []
    for campo, valor in (('anio', datos.anio), ('tipo', datos.tipo), ('movimiento', datos.movimiento)):
        if valor:
            condiciones.append(campo + '=%s'); valores.append(valor)
    with conexion() as sql:
        sql.execute('SELECT id,nombre,numero FROM documentos WHERE ' + ' AND '.join(condiciones) + ' ORDER BY anio,nombre', valores)
        filas = sql.fetchall()
    elegidos = []
    for fila in filas:
        numero = _numero_entero(fila['numero'])
        if datos.numero_desde is not None and (numero is None or numero < datos.numero_desde):
            continue
        if datos.numero_hasta is not None and (numero is None or numero > datos.numero_hasta):
            continue
        elegidos.append((numero if numero is not None else -1, fila))
    elegidos.sort(key=lambda par: (par[0], par[1]['nombre'] or ''))
    cambiar, con_ubicacion, iguales = [], 0, 0
    for _, fila in elegidos:
        doc = repo.get(fila['id'])
        actual = str(doc['ficha'].get('ubicacion_fisica') or '').strip()
        if actual == datos.ubicacion:
            iguales += 1
            continue
        if actual:
            con_ubicacion += 1
            if datos.solo_vacias:
                continue
        cambiar.append(doc)
    resumen = {'coinciden': len(elegidos), 'cambiaran': len(cambiar), 'ya_tenian_otra': con_ubicacion,
               'ya_tenian_esta': iguales, 'ejemplos': [d.get('nombre') or d['original'] for d in cambiar[:3]]
               + ([cambiar[-1].get('nombre') or cambiar[-1]['original']] if len(cambiar) > 3 else [])}
    if not datos.aplicar:
        return resumen
    if len(cambiar) > 2000:
        raise HTTPException(422, 'Son demasiados documentos para un solo cambio. Acota el año, tipo o números.')
    guardados = 0
    motivo = f'Ubicación física asignada en bloque: {datos.ubicacion}'
    for doc in cambiar:
        doc['ficha']['ubicacion_fisica'] = datos.ubicacion
        guardados += bool(repo.guardar(doc, 'aprobado', usuario['uid'], motivo, 'correccion'))
    with conexion() as sql:
        auditar(sql, usuario['uid'], 'ubicacion_en_bloque', 'documentos', datos.anio or 'todos',
                {**datos.model_dump(exclude={'aplicar'}), 'guardados': guardados})
    return {**resumen, 'guardados': guardados,
            'mensaje': f'Ubicación «{datos.ubicacion}» asignada a {guardados} de {len(cambiar)} {"documento" if len(cambiar) == 1 else "documentos"}.'
                       + (' Algunas fichas cambiaron mientras tanto; vuelve a intentarlo.' if guardados < len(cambiar) else '')}
