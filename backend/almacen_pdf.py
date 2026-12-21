"""Dónde viven los PDF: en disco (data/pdf) y, si se configura, también en un bucket S3
compatible (Backblaze B2, etc.).

Sin ARCHIVO_S3_BUCKET todo queda como siempre: solo disco. Con bucket, cada PDF nuevo se
sube al guardarse y, si en disco no está (servidor en la nube con disco temporal), se
descarga del bucket la primera vez que se pide y queda en disco como caché.
"""
import hashlib
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

_cliente = None


def carpeta():
    ruta = Path(os.getenv('ARCHIVO_DATA', Path(__file__).parent / 'data')) / 'pdf'
    ruta.mkdir(parents=True, exist_ok=True)
    return ruta


def bucket():
    return os.getenv('ARCHIVO_S3_BUCKET', '').strip()


def cliente():
    global _cliente
    if _cliente is None:
        import boto3
        from botocore.config import Config
        _cliente = boto3.client(
            's3', endpoint_url=os.getenv('ARCHIVO_S3_ENDPOINT'),
            aws_access_key_id=os.getenv('ARCHIVO_S3_CLAVE_ID'),
            aws_secret_access_key=os.getenv('ARCHIVO_S3_CLAVE'),
            # Equipos cuyo antivirus intercepta HTTPS: ruta a un PEM con sus certificados raíz.
            verify=os.getenv('ARCHIVO_S3_CA') or None,
            config=Config(retries={'max_attempts': 4, 'mode': 'standard'}, connect_timeout=10, read_timeout=60))
    return _cliente


def subir(clave, ruta=None):
    """Copia el PDF de disco al bucket (si hay bucket configurado)."""
    if bucket():
        cliente().upload_file(str(ruta or carpeta() / clave), bucket(), 'pdf/' + clave,
                              ExtraArgs={'ContentType': 'application/pdf'})


def local(clave):
    """Ruta en disco del PDF; si falta y hay bucket, lo descarga. None si no existe."""
    if not re.fullmatch(r'[a-f0-9]{64}', clave):
        return None
    ruta = carpeta() / clave
    if ruta.is_file() or not bucket():
        return ruta if ruta.is_file() else None
    from botocore.exceptions import ClientError
    with NamedTemporaryFile(dir=carpeta(), delete=False) as temporal:
        temporal_ruta = Path(temporal.name)
    try:
        cliente().download_file(bucket(), 'pdf/' + clave, str(temporal_ruta))
        if hashlib.sha256(temporal_ruta.read_bytes()).hexdigest() != clave:
            return None
        temporal_ruta.replace(ruta)
        return ruta
    except ClientError:
        return None
    finally:
        temporal_ruta.unlink(missing_ok=True)
