"""Sube a Backblaze B2 (o cualquier S3) los PDF de data/pdf que todavía no estén en el bucket.

Uso: .venv/Scripts/python.exe subir_pdf_a_nube.py
Lee la configuración ARCHIVO_S3_* de .env.nube. Se puede repetir: salta los que ya subió.
"""
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dotenv import load_dotenv

AQUI = Path(__file__).parent
load_dotenv(AQUI / '.env.nube', override=True)
sys.path.insert(0, str(AQUI))
import almacen_pdf  # noqa: E402


def main():
    if not almacen_pdf.bucket():
        sys.exit('Falta ARCHIVO_S3_BUCKET en .env.nube')
    s3 = almacen_pdf.cliente()
    ya = set()
    for pagina in s3.get_paginator('list_objects_v2').paginate(Bucket=almacen_pdf.bucket(), Prefix='pdf/'):
        ya.update(o['Key'][4:] for o in pagina.get('Contents', []))
    pendientes = [r for r in sorted(almacen_pdf.carpeta().iterdir()) if r.is_file() and len(r.name) == 64 and r.name not in ya]
    print(f'En el bucket: {len(ya)}. Por subir: {len(pendientes)}', flush=True)
    errores = 0
    with ThreadPoolExecutor(4) as hilos:
        tareas = {hilos.submit(almacen_pdf.subir, r.name, r): r for r in pendientes}
        for n, tarea in enumerate(as_completed(tareas), 1):
            try:
                tarea.result()
            except Exception as error:  # noqa: BLE001
                errores += 1
                print('Error', tareas[tarea].name[:12], error, flush=True)
            if n % 250 == 0:
                print(f'{n}/{len(pendientes)}', flush=True)
    print(f'Terminado. Errores: {errores}')


if __name__ == '__main__':
    main()
