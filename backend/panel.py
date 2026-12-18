"""Estadísticas del archivo (con exportación a Excel) y centro de notificaciones de cada persona."""
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from mysql_db import conexion
from reporte_xlsx import libro_xlsx
from usuarios import identidad

router = APIRouter(prefix='/api/panel')
Usuario = Annotated[dict, Depends(identidad)]
LIMA = timezone(timedelta(hours=-5))
MESES = ('Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre')
FECHA_FICHA = "JSON_UNQUOTE(JSON_EXTRACT(datos,'$.ficha.fecha'))"


def calcular_estadisticas(anio=None):
    """Composición del archivo aprobado: por año, por tipo (con emitidos y recibidos), por mes del
    documento (si se elige un año) y folios. Todo se resuelve en MySQL con los índices de documentos."""
    filtro, valores = ("estado='aprobado'" + (' AND anio=%s' if anio else ''), (anio,) if anio else ())
    with conexion() as sql:
        sql.execute("SELECT anio,COUNT(*) cantidad FROM documentos WHERE estado='aprobado' AND anio IS NOT NULL GROUP BY anio ORDER BY anio")
        por_anio = [{'anio': f['anio'], 'cantidad': f['cantidad']} for f in sql.fetchall()]
        sql.execute('SELECT tipo,movimiento,COUNT(*) cantidad FROM documentos WHERE ' + filtro + ' GROUP BY tipo,movimiento', valores)
        tipos = {}
        for f in sql.fetchall():
            fila = tipos.setdefault(f['tipo'] or 'Sin tipo', {'tipo': f['tipo'] or 'Sin tipo', 'cantidad': 0, 'emitidos': 0, 'recibidos': 0})
            fila['cantidad'] += f['cantidad']
            if f['movimiento'] == 'Emitido':
                fila['emitidos'] += f['cantidad']
            elif f['movimiento'] == 'Recibido':
                fila['recibidos'] += f['cantidad']
        sql.execute("SELECT COUNT(*) total,COALESCE(SUM(JSON_LENGTH(datos,'$.paginas')),0) folios,"
                    f"SUM({FECHA_FICHA} IS NULL OR {FECHA_FICHA} IN ('','null')) sin_fecha FROM documentos WHERE " + filtro, valores)
        totales = sql.fetchone()
        por_mes = []
        if anio:
            sql.execute(f"SELECT CAST(SUBSTRING({FECHA_FICHA},6,2) AS UNSIGNED) mes,COUNT(*) cantidad FROM documentos "
                        f"WHERE {filtro} AND {FECHA_FICHA} LIKE %s GROUP BY mes", (*valores, f'{anio}-%'))
            cuenta = {f['mes']: f['cantidad'] for f in sql.fetchall()}
            por_mes = [{'mes': i + 1, 'nombre': MESES[i], 'cantidad': cuenta.get(i + 1, 0)} for i in range(12)]
    por_tipo = sorted(tipos.values(), key=lambda t: (-t['cantidad'], t['tipo']))
    return {'anio': anio, 'total': int(totales['total'] or 0), 'folios': int(totales['folios'] or 0),
            'sin_fecha': int(totales['sin_fecha'] or 0), 'por_anio': por_anio, 'por_tipo': por_tipo, 'por_mes': por_mes,
            'emitidos': sum(t['emitidos'] for t in por_tipo), 'recibidos': sum(t['recibidos'] for t in por_tipo)}


@router.get('/estadisticas')
def estadisticas(usuario: Usuario, anio: int | None = Query(None, ge=1900, le=2100)):
    return calcular_estadisticas(anio)


@router.get('/estadisticas/excel')
def estadisticas_excel(usuario: Usuario, anio: int | None = Query(None, ge=1900, le=2100)):
    if usuario['rol'] not in ('admin', 'revisor'):
        raise HTTPException(403, 'Solo administradores y revisores pueden exportar reportes.')
    datos = calcular_estadisticas(anio)
    total = max(1, datos['total'])
    filas = [[t['tipo'], t['cantidad'], t['emitidos'], t['recibidos'], f"{t['cantidad'] / total * 100:.1f}%"] for t in datos['por_tipo']]
    filas.append(['TOTAL', datos['total'], datos['emitidos'], datos['recibidos'], '100%' if datos['total'] else '0%'])
    filas.append([])
    filas.append(['Folios digitalizados', datos['folios']])
    filas.append(['Documentos sin fecha en la ficha', datos['sin_fecha']])
    if datos['por_mes']:
        filas.append([])
        filas.append(['Mes del documento', 'Cantidad'])
        filas += [[m['nombre'], m['cantidad']] for m in datos['por_mes']]
    else:
        filas.append([])
        filas.append(['Año', 'Cantidad'])
        filas += [[a['anio'], a['cantidad']] for a in datos['por_anio']]
    contenido = libro_xlsx(['Tipo documental', 'Total', 'Emitidos', 'Recibidos', 'Porcentaje'], filas,
                           hoja=f'Estadísticas {anio}' if anio else 'Estadísticas')
    nombre = f"estadisticas-archivo-{anio or 'todos'}-{datetime.now(LIMA):%Y%m%d}.xlsx"
    return Response(contenido, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': f'attachment; filename="{nombre}"'})


@router.get('/notificaciones')
def notificaciones(usuario: Usuario):
    """Avisos para la persona según su rol. Cada aviso lleva un id que cambia cuando cambia su
    contenido: así el navegador sabe cuáles ya vio y vuelve a resaltar los que se actualizan."""
    from respaldos import respaldos_existentes
    rol, uid = usuario['rol'], usuario['uid']
    ahora = datetime.now(LIMA)
    hoy = ahora.date()
    avisos = []
    with conexion() as sql:
        if rol in ('admin', 'revisor'):
            sql.execute("SELECT COUNT(*) total,SUM(m.creado<UTC_TIMESTAMP()-INTERVAL 30 DAY) antiguos FROM documentos d "
                        "LEFT JOIN documento_metricas m ON m.documento_id=d.id WHERE d.estado='pendiente'")
            fila = sql.fetchone()
            total, antiguos = int(fila['total'] or 0), int(fila['antiguos'] or 0)
            if total:
                avisos.append({'id': f'pendientes-{total}', 'nivel': 'info', 'icono': 'fact_check', 'destino': 'carga',
                               'titulo': f'{total} documento{"s" if total != 1 else ""} por revisar',
                               'detalle': 'Fichas cargadas que esperan tu aprobación.'})
            if antiguos:
                avisos.append({'id': f'antiguos-{antiguos}', 'nivel': 'atencion', 'icono': 'hourglass_bottom', 'destino': 'carga',
                               'titulo': f'{antiguos} pendiente{"s" if antiguos != 1 else ""} hace más de 30 días',
                               'detalle': 'Conviene priorizar su revisión.'})
        else:
            sql.execute("SELECT COUNT(*) total FROM documentos d JOIN documento_metricas m ON m.documento_id=d.id "
                        "WHERE d.estado='pendiente' AND m.creado_por=%s", (uid,))
            total = int(sql.fetchone()['total'] or 0)
            if total:
                avisos.append({'id': f'mis-pendientes-{total}', 'nivel': 'info', 'icono': 'pending_actions', 'destino': 'carga',
                               'titulo': f'{total} documento{"s" if total != 1 else ""} tuyo{"s" if total != 1 else ""} en revisión',
                               'detalle': 'Los cargaste y aún esperan la aprobación de un revisor.'})
        sql.execute("SELECT e.id,e.codigo,e.titulo,e.vence FROM expedientes e WHERE e.estado<>'concluido' AND e.vence<=%s "
                    + ('' if rol in ('admin', 'revisor') else 'AND e.responsable_id=%s ') + 'ORDER BY e.vence LIMIT 5',
                    (hoy + timedelta(days=7),) + (() if rol in ('admin', 'revisor') else (uid,)))
        for e in sql.fetchall():
            dias = (e['vence'] - hoy).days
            cuando = f'venció hace {-dias} día{"s" if dias != -1 else ""}' if dias < 0 else 'vence hoy' if dias == 0 else f'vence en {dias} día{"s" if dias != 1 else ""}'
            avisos.append({'id': f'expediente-{e["id"]}-{e["vence"]}', 'nivel': 'urgente' if dias < 0 else 'atencion', 'icono': 'event_busy',
                           'destino': 'expedientes', 'titulo': f'Expediente {e["codigo"]} {cuando}', 'detalle': e['titulo']})
        sql.execute('SELECT creado FROM codigos_recuperacion WHERE usuario_id=%s', (uid,))
        if not sql.fetchone():
            avisos.append({'id': 'sin-codigo-recuperacion', 'nivel': 'atencion', 'icono': 'password', 'destino': 'perfil',
                           'titulo': 'Genera tu código de recuperación',
                           'detalle': 'Te permitirá cambiar tu contraseña si un día la olvidas.'})
        if rol == 'admin':
            sql.execute('SELECT objetivo FROM metas_digitalizacion WHERE mes=%s', (ahora.strftime('%Y-%m'),))
            meta = sql.fetchone()
            if meta:
                inicio = ahora.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).replace(tzinfo=None)
                sql.execute("SELECT COUNT(*) n FROM documento_metricas m JOIN documentos d ON d.id=m.documento_id "
                            "WHERE d.estado='aprobado' AND m.aprobado>=%s", (inicio,))
                hechos = int(sql.fetchone()['n'] or 0)
                avance = round(hechos / meta['objetivo'] * 100)
                avisos.append({'id': f'meta-{ahora:%Y-%m}-{min(avance, 100) // 25}', 'nivel': 'exito' if avance >= 100 else 'info',
                               'icono': 'flag', 'destino': 'avance', 'titulo': f'Meta del mes: {avance}% cumplida',
                               'detalle': f'{hechos} de {meta["objetivo"]} documentos aprobados este mes.'})
    if rol == 'admin':
        try:
            respaldos = list(respaldos_existentes())
        except OSError:
            respaldos = []
        ultimo = max((p.stat().st_mtime for p in respaldos), default=None)
        dias = None if ultimo is None else (ahora - datetime.fromtimestamp(ultimo, LIMA)).days
        if dias is None or dias >= 7:
            avisos.append({'id': f'respaldo-{dias}', 'nivel': 'urgente' if dias is None or dias >= 14 else 'atencion',
                           'icono': 'backup', 'destino': 'gestion',
                           'titulo': 'Aún no hay respaldos del archivo' if dias is None else f'El último respaldo tiene {dias} días',
                           'detalle': 'Crea uno desde Administración para proteger los documentos.'})
    orden = {'urgente': 0, 'atencion': 1, 'info': 2, 'exito': 3}
    avisos.sort(key=lambda a: orden[a['nivel']])
    return {'items': avisos, 'generado': ahora.isoformat(timespec='seconds')}
