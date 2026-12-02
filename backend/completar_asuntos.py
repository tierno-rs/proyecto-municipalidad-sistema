"""Actualiza sugerencias de asunto de pendientes sin aprobar documentos."""
import json
from datetime import datetime
from pathlib import Path

from lectura import sugerir, leer_pdf
from repositorio_mysql import MySQL


def main():
    repo = MySQL()
    documentos = list(repo.listar('pendiente', True))
    respaldo = Path(__file__).parent / 'data' / ('pendientes-antes-asuntos-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '.json')
    respaldo.write_text(json.dumps(documentos, ensure_ascii=False, indent=2), encoding='utf-8')
    completos = 0
    for doc in documentos:
        ficha, evidencia = sugerir(doc.get('paginas', []))
        if not ficha.get('asunto'):
            try:
                ficha, evidencia, paginas, avisos = leer_pdf(repo.pdf(doc['id']))
                if ficha.get('asunto'):
                    doc['paginas'] = paginas
                    doc['avisos'] = avisos
            except Exception as error:
                print(doc['id'], 'No se pudo releer:', type(error).__name__, flush=True)
        if ficha.get('asunto'):
            doc['ficha']['asunto'] = ficha['asunto']
            doc['evidencia']['asunto'] = evidencia['asunto']
            if repo.guardar_pendiente(doc):
                completos += 1
            print(doc['id'], 'asunto guardado', flush=True)
        else:
            print(doc['id'], 'requiere revision del escaneo', flush=True)
    print(f'Asuntos detectados: {completos}/{len(documentos)}. Respaldo: {respaldo.name}', flush=True)


if __name__ == '__main__':
    main()
