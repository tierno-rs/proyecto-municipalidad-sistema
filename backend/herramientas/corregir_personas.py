"""Limpia remitentes y destinatarios de las fichas ya guardadas y llena el remitente de los documentos del SIGA.

- Funcionarios conocidos (personas.py): corrige el nombre y el cargo y quita los restos del sello «RECIBIDO».
- Órdenes y anexos del SIGA sin remitente: unidad ejecutora o centro de costo impreso.
Antes de guardar deja una copia JSON de las fichas que cambian en data/historial-correcciones/.
Uso:  python corregir_personas.py            (solo muestra lo que haría)
      python corregir_personas.py --aplicar  (guarda los cambios)
"""
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))  # módulos del backend

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from lectura import remitente_siga
from mysql_db import conexion
from personas import normalizar_persona, normalizar_personas
from repositorio_mysql import MySQL


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--aplicar', action='store_true')
    args = parser.parse_args()
    repo = MySQL()
    with conexion() as sql:
        sql.execute("SELECT id FROM usuarios WHERE rol='admin' AND activo=1 ORDER BY creado LIMIT 1")
        actor = sql.fetchone()['id']
        sql.execute("SELECT id, estado FROM documentos WHERE estado IN ('aprobado','pendiente')")
        filas = sql.fetchall()
    cambios = []
    for fila in filas:
        doc = repo.get(fila['id'])
        ficha, evidencia = doc['ficha'], doc.setdefault('evidencia', {})
        antes = dict(ficha)
        for campo in ('remitente', 'destinatario'):
            if ficha.get(campo) and (limpio := normalizar_personas(ficha[campo])) != ficha[campo]:
                ficha[campo] = limpio
                evidencia.setdefault(campo, {})['normalizado'] = 'Nombre y cargo corregidos con el directorio de funcionarios'
        if not ficha.get('remitente') and str(ficha.get('tipo', '')).startswith(('Orden de', 'Anexo')) \
                and (emisor := remitente_siga((doc.get('paginas') or [''])[0])):
            ficha['remitente'], evidencia['remitente'] = emisor
        if ficha != antes:
            cambios.append((doc, fila['estado'], antes))
            for campo in ('remitente', 'destinatario'):
                if ficha.get(campo) != antes.get(campo):
                    print(f"{doc['original'].split('/')[-1]} · {campo}: {antes.get(campo) or '(vacío)'}\n    → {ficha[campo]}")
    print(f'\n{len(cambios)} fichas con cambios')
    if not args.aplicar:
        print('(vista previa: usa --aplicar para guardar)')
        return
    carpeta = Path(__file__).resolve().parent.parent / 'data' / 'historial-correcciones'
    carpeta.mkdir(parents=True, exist_ok=True)
    copia = carpeta / f"personas-antes-{datetime.now():%Y%m%d-%H%M%S}.json"
    copia.write_text(json.dumps({d['id']: a for d, _, a in cambios}, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'Copia de las fichas anteriores: {copia}')
    guardados = sum(repo.guardar(d, estado, actor, 'Limpieza de remitente/destinatario', 'correccion') for d, estado, _ in cambios)
    print(f'Guardadas: {guardados} de {len(cambios)}')


if __name__ == '__main__':
    main()
