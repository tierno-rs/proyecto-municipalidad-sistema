"""Asigna roles o restablece una contraseña del archivo en MySQL."""
import argparse
from getpass import getpass

from mysql_db import conexion, inicializar
from usuarios import CLAVE_MINIMA, ROLES, hash_clave, validar_clave


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('correo')
    parser.add_argument('rol', choices=sorted(ROLES))
    parser.add_argument('--restablecer-clave', action='store_true')
    args = parser.parse_args()
    inicializar()
    nueva_clave = None
    if args.restablecer_clave:
        clave = getpass(f'Nueva contraseña ({CLAVE_MINIMA} caracteres o más, con letras y números): ')
        try:
            validar_clave(clave, args.correo)
        except ValueError as error:
            raise SystemExit(str(error))
        if clave != getpass('Confirma la contraseña: '):
            raise SystemExit('La confirmación no coincide.')
        nueva_clave = hash_clave(clave)
    with conexion() as sql:
        sql.execute('SELECT id FROM usuarios WHERE correo=%s FOR UPDATE', (args.correo.strip().lower(),))
        usuario = sql.fetchone()
        if not usuario:
            raise SystemExit('Crea primero la cuenta desde Crear usuario en el sistema.')
        sql.execute('UPDATE usuarios SET rol=%s,activo=TRUE WHERE id=%s', (args.rol, usuario['id']))
        if nueva_clave:
            sql.execute('UPDATE usuarios SET clave=%s WHERE id=%s', (nueva_clave, usuario['id']))
        sql.execute('DELETE FROM sesiones WHERE usuario_id=%s', (usuario['id'],))
    print(f'Rol {args.rol} asignado. La cuenta puede iniciar sesión.')


if __name__ == '__main__':
    main()
