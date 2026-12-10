"""Genera el script completo y repetible para DBeaver desde los esquemas del backend."""
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))  # módulos del backend

from pathlib import Path


def generar():
    backend = Path(__file__).resolve().parent.parent
    raiz = backend.parent
    cabecera = ('-- Archivo Digital de Gerencia. MySQL / MariaDB 10.4 (XAMPP).\n'
                '-- Ejecutar el archivo completo como SCRIPT en DBeaver: Alt+X.\n'
                '-- No borra registros ni cambia los PDF existentes.\n'
                'CREATE DATABASE IF NOT EXISTS sgd_tamburco CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;\n'
                'USE sgd_tamburco;\nSET NAMES utf8mb4;\n\n')
    partes = [cabecera, (backend / 'esquema_mysql.sql').read_text(encoding='utf-8')]
    partes.append('\n'.join(linea for linea in (raiz / 'ampliar_sgd_tamburco.sql').read_text(encoding='utf-8').splitlines()
                           if not linea.lstrip().startswith(('--','USE ','SET NAMES'))))
    partes.append((backend / 'gestion_mysql.sql').read_text(encoding='utf-8'))
    partes.append((backend / 'ia_mysql.sql').read_text(encoding='utf-8'))
    for esquema in ('metas_digitalizacion.sql', 'operaciones_sistema.sql'):
        partes.append((raiz / esquema).read_text(encoding='utf-8'))
    destino = raiz / 'actualizar_sistema_xampp.sql'
    destino.write_text('\n\n'.join(partes) + '\n', encoding='utf-8')
    return destino


if __name__ == '__main__':
    print(generar())
