"""Ejecuta el recorrido de navegador en una base nueva y la elimina al terminar."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from uuid import uuid4

RAIZ=Path(__file__).resolve().parent.parent
os.chdir(RAIZ)
base='archivo_e2e_'+uuid4().hex[:12]
with tempfile.TemporaryDirectory(prefix='archivo_e2e_') as temporal:
    os.environ.update(MYSQL_DATABASE=base,ARCHIVO_DATA=temporal,ARCHIVO_TRABAJADOR='1',ARCHIVO_AUTOAPROBAR='0',IA_HABILITADA='0',IA_AUTOMATICA='0',ARCHIVO_INICIALIZAR='1',ARCHIVO_RESPALDO_AUTOMATICO='0',ARCHIVO_ORIGENES='http://127.0.0.1:8766')
    from mysql_db import inicializar, conexion
    from usuarios import hash_clave
    from fixture_escaneado import escaneado
    from repositorio_mysql import MySQL
    import hashlib
    from datetime import datetime,timezone
    from pypdf import PdfWriter
    import io
    servidor=None
    try:
        with socket.socket() as puerto:
            if puerto.connect_ex(('127.0.0.1',8766))==0:
                raise RuntimeError('Puerto de pruebas 8766 ocupado; no se reutilizará otro servidor.')
        inicializar()
        uid=uuid4().hex
        with conexion() as sql:
            sql.execute("INSERT INTO usuarios(id,nombre,correo,clave,rol) VALUES(%s,%s,%s,%s,'admin')",(uid,'Administrador de prueba','admin@e2e.local',hash_clave('PruebaE2E2026!')))
            for rol in ('consulta','registro','revisor'):
                sql.execute('INSERT INTO usuarios(id,nombre,correo,clave,rol) VALUES(%s,%s,%s,%s,%s)',(uuid4().hex,'Prueba '+rol,rol+'@e2e.local',hash_clave('PruebaE2E2026!'),rol))
        repo=MySQL();ahora=datetime.now(timezone.utc).isoformat()
        for n in range(12):
            pdf=PdfWriter();pdf.add_blank_page(width=300,height=400);pdf.add_metadata({'/Title':str(n)})
            contenido=io.BytesIO();pdf.write(contenido);contenido=contenido.getvalue();clave=hashlib.sha256(contenido).hexdigest()
            ficha={'tipo':'Carta','numero':str(400+n),'anio':2026,'siglas':'G.M-MDT','fecha':'2026-11-27','movimiento':'Emitido','asunto':'DOCUMENTO SINTETICO DE PRUEBA','remitente':'Gerencia Municipal','destinatario':'Persona de prueba'}
            nombre=f'CARTA N° {400+n}-2026-G.M-MDT.pdf'
            repo.crear({'id':clave,'estado':'aprobado','original':nombre,'nombre':nombre,'origen':nombre,'ficha':ficha,'paginas':[],'evidencia':{},'avisos':[],'creado':ahora,'creado_por':uid,'aprobado':ahora,'carpeta':[2026,'Carta','Emitidos']},contenido)
        fixture=Path(temporal)/'CARTA-987-2026.pdf';fixture.write_bytes(escaneado())
        entorno={**os.environ,'E2E_FIXTURE':str(fixture)}
        with (RAIZ/'backend/data/e2e-servidor.log').open('w',encoding='utf-8') as log:
            servidor=subprocess.Popen([sys.executable,'-m','uvicorn','app:app','--app-dir','backend','--host','127.0.0.1','--port','8766','--no-server-header'],env=entorno,stdout=log,stderr=log)
            for _ in range(60):
                if servidor.poll() is not None:raise RuntimeError('El servidor E2E no pudo iniciarse. Revisa e2e-servidor.log.')
                try:
                    urllib.request.urlopen('http://127.0.0.1:8766/',timeout=1);break
                except Exception:time.sleep(.5)
            else:raise RuntimeError('Tiempo agotado iniciando E2E.')
            resultado=subprocess.run(['npm.cmd','exec','--','playwright','test'],cwd=RAIZ/'frontend',env=entorno)
            codigo=resultado.returncode
    finally:
        if servidor:
            servidor.terminate()
            try:servidor.wait(timeout=12)
            except subprocess.TimeoutExpired:servidor.kill();servidor.wait()
        with conexion(base=False) as sql:
            assert base.startswith('archivo_e2e_') and len(base)<64
            sql.execute(f'DROP DATABASE IF EXISTS `{base}`')
    sys.exit(codigo)
