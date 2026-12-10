"""Contrasta correlativos sospechosos con el PDF. Sin --aplicar no modifica fichas."""
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))  # módulos del backend

import argparse
import copy
import json
from datetime import datetime
from pathlib import Path

import app
from lectura import leer_pdf, sugerir
from mysql_db import conexion


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--aplicar',action='store_true')
    args=parser.parse_args()
    with conexion() as sql:
        sql.execute("SELECT datos FROM documentos WHERE numero REGEXP '^2[0-9]{4,7}$' AND estado IN ('aprobado','pendiente')")
        documentos=[json.loads(r['datos']) for r in sql.fetchall()]
        sql.execute("SELECT id FROM usuarios WHERE activo=1 AND rol='admin' ORDER BY creado LIMIT 1")
        actor=sql.fetchone()
    if args.aplicar and not actor:raise RuntimeError('No hay administrador activo.')
    if args.aplicar:
        respaldo=Path(__file__).resolve().parent.parent/'data'/('antes-correlativos-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'.json')
        respaldo.write_text(json.dumps(documentos,ensure_ascii=False,indent=2),encoding='utf-8')
        print('Respaldo:',respaldo.name,flush=True)
    resultados=[]
    for original in documentos:
        ficha,evidencia,paginas,avisos=leer_pdf(app.repo.pdf(original['id']))
        referencia,_=sugerir([Path(original['original']).stem])
        numero=str(ficha.get('numero',''))
        probado=evidencia.get('numero',{}).get('validacion') in ('consenso_ocr','geometria_superindice')
        coherente=all(str(ficha.get(k,'')).lower()==str(original['ficha'].get(k,'')).lower() for k in ('tipo','anio'))
        coincide=numero.lstrip('0')==str(referencia.get('numero','')).lstrip('0')
        corregible=bool(numero and probado and coherente and coincide and numero!=original['ficha']['numero'])
        resultado={'id':original['id'],'anterior':original['ficha']['numero'],'reconocido':numero,'validacion':evidencia.get('numero',{}).get('validacion'),'corregible':corregible,'aplicado':False}
        if args.aplicar and corregible:
            doc=copy.deepcopy(original);doc['ficha']['numero']=numero;doc['paginas']=paginas
            for campo in ('tipo','numero','anio','siglas'):
                if evidencia.get(campo):doc['evidencia'][campo]=evidencia[campo]
            if doc['estado']=='aprobado':
                aprobado,por=doc.get('aprobado'),doc.get('aprobado_por')
                app.archivar(doc,app.Ficha.model_validate(doc['ficha']),{'uid':actor['id'],'rol':'admin'})
                doc.update(aprobado=aprobado,aprobado_por=por)
            resultado['aplicado']=app.repo.guardar(doc,original['estado'],actor['id'],
                'Corrección de correlativo contrastada con el PDF y OCR verificado; se conserva aprobación y contenido original.')
        resultados.append(resultado)
        print(json.dumps(resultado,ensure_ascii=False),flush=True)
    destino=Path(__file__).resolve().parent.parent/'data'/'verificacion-correlativos.json'
    destino.write_text(json.dumps(resultados,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Correcciones aplicadas:',sum(r['aplicado'] for r in resultados),flush=True)


if __name__=='__main__':main()
