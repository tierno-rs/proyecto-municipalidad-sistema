"""Centro de notificaciones de cada persona."""
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends

from mysql_db import conexion
from usuarios import identidad

router = APIRouter(prefix='/api/panel')
Usuario = Annotated[dict, Depends(identidad)]
LIMA = timezone(timedelta(hours=-5))


@router.get('/notificaciones')
def notificaciones(usuario: Usuario):
    """Avisos para la persona según su rol. Cada aviso lleva un id que cambia cuando cambia su
    contenido: así el navegador sabe cuáles ya vio y vuelve a resaltar los que se actualizan."""
    from respaldos import respaldos_existentes
    rol, uid = usuario['rol'], usuario['uid']
    ahora = datetime.now(LIMA)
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
        sql.execute('SELECT creado FROM codigos_recuperacion WHERE usuario_id=%s', (uid,))
        if not sql.fetchone():
            avisos.append({'id': 'sin-codigo-recuperacion', 'nivel': 'atencion', 'icono': 'password', 'destino': 'perfil',
                           'titulo': 'Genera tu código de recuperación',
                           'detalle': 'Te permitirá cambiar tu contraseña si un día la olvidas.'})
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
