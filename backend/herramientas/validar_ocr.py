"""Compara OCR real con fichas aprobadas, sin modificar documentos ni enviar datos fuera."""
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))  # módulos del backend

import argparse
import json
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from lectura import leer_pdf, tesseract_ejecutable, completar_desde_archivo
from mysql_db import conexion


def normal(valor):
    return re.sub(r'\W+', '', ''.join(c for c in unicodedata.normalize('NFD',str(valor or '')).casefold() if unicodedata.category(c)!='Mn'))


def validar(muestra, destino):
    if not tesseract_ejecutable():
        raise RuntimeError('Tesseract no está disponible; no se puede validar OCR real.')
    with conexion() as sql:
        sql.execute("SELECT d.id,d.datos FROM documentos d JOIN (SELECT id,ROW_NUMBER() OVER(PARTITION BY tipo ORDER BY id) turno FROM documentos WHERE estado='aprobado') s ON s.id=d.id ORDER BY s.turno,d.tipo,d.id LIMIT %s", (muestra,))
        filas=sql.fetchall()
    resultados=[]
    for fila in filas:
        documento=json.loads(fila['datos'])
        esperado=documento['ficha']
        pdf=Path(__file__).resolve().parent.parent/'data'/'pdf'/fila['id']
        try:
            detectado,evidencia,paginas,avisos=leer_pdf(pdf.read_bytes())
            completar_desde_archivo(detectado,evidencia,documento['original'],documento['origen'],paginas)
            campos={}
            for campo in ('tipo','numero','anio','siglas','fecha','asunto','movimiento','remitente','destinatario'):
                referencia=normal(esperado.get(campo))
                if referencia:
                    valor=normal(detectado.get(campo))
                    equivalente=(referencia.lstrip('0') or '0')==(valor.lstrip('0') or '0') if campo=='numero' else referencia==valor
                    campos[campo]={'coincide': referencia==valor,'equivale':equivalente,'similitud':round(SequenceMatcher(None,referencia,valor).ratio(),3),'detectado':bool(valor)}
            resultados.append({'id':fila['id'],'paginas':len(paginas),'campos':campos,'avisos':avisos})
        except Exception as e:
            resultados.append({'id':fila['id'],'error':type(e).__name__})
        print(f'Evaluado {len(resultados)}/{len(filas)}',flush=True)
    comparados=sum(len(r.get('campos',{})) for r in resultados)
    exactos=sum(c['coincide'] for r in resultados for c in r.get('campos',{}).values())
    reporte={'criterio':'Comparación automática con fichas aprobadas; requiere revisión humana de las discrepancias. No certifica exactitud documental.',
             'documentos':len(resultados),'campos_comparados':comparados,'coincidencias_exactas':exactos,'equivalencias':sum(c['equivale'] for r in resultados for c in r.get('campos',{}).values()),'resultados':resultados}
    destino.parent.mkdir(parents=True,exist_ok=True);destino.write_text(json.dumps(reporte,ensure_ascii=False,indent=2),encoding='utf-8')
    print(f'Documentos evaluados: {len(resultados)}; campos comparados: {comparados}; coincidencias exactas: {exactos}. Reporte: {destino}')


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--muestra',type=int,default=5);p.add_argument('--salida',type=Path,default=Path(__file__).resolve().parent.parent/'data'/'validacion-ocr.json');a=p.parse_args()
    if not 1<=a.muestra<=100: p.error('La muestra debe estar entre 1 y 100.')
    validar(a.muestra,a.salida)
