#!/bin/sh
# Carga en el servidor la base y los PDF exportados con exportar_para_nube.ps1 y arranca el sistema.
# Uso, en la carpeta del proyecto en el servidor (con .env.produccion ya completado y la carpeta «migracion»):
#   sh importar_en_servidor.sh
# Solo para la PRIMERA carga: la base del servidor debe estar vacía (se rechaza si ya tiene documentos).
set -eu
cd "$(dirname "$0")"
DC="docker compose --env-file .env.produccion"

[ -f .env.produccion ] || { echo "Falta .env.produccion (copia .env.produccion.example y complétalo)."; exit 1; }
[ -f migracion/sgd_tamburco.sql ] && [ -f migracion/pdf.tar ] || { echo "Falta la carpeta migracion con sgd_tamburco.sql y pdf.tar."; exit 1; }

echo "1/5 Comprobando que la copia llegó completa..."
(cd migracion && grep -v '^PDF:' huellas.txt | sha256sum -c -)

echo "2/5 Construyendo la imagen e iniciando la base de datos..."
$DC build app
$DC up -d db
i=0
until [ "$($DC ps db --format '{{.Health}}')" = "healthy" ]; do
  i=$((i + 1)); [ $i -gt 60 ] && { echo "La base no arrancó; revisa: $DC logs db"; exit 1; }
  sleep 3
done

echo "3/5 Importando la base de datos..."
existentes=$($DC exec -T db sh -c 'mariadb -N -uroot -p"$MARIADB_ROOT_PASSWORD" -e "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA=\"$MARIADB_DATABASE\" AND TABLE_NAME=\"documentos\""')
if [ "$existentes" != "0" ]; then
  echo "La base del servidor ya tiene la tabla documentos: no se sobrescribe. Bórrala a mano si de verdad quieres reemplazarla."
  exit 1
fi
$DC exec -T db sh -c 'mariadb -uroot -p"$MARIADB_ROOT_PASSWORD" "$MARIADB_DATABASE"' < migracion/sgd_tamburco.sql

echo "4/5 Copiando los PDF al volumen de datos..."
$DC run --rm --no-deps -v "$(pwd)/migracion:/migracion:ro" --entrypoint sh app -c 'tar -xf /migracion/pdf.tar -C /datos && ls /datos/pdf | wc -l'
grep '^PDF:' migracion/huellas.txt

echo "5/5 Iniciando el sistema con HTTPS..."
$DC up -d
echo "Listo. Abre https://$(grep '^DOMINIO=' .env.produccion | cut -d= -f2) e ingresa con tu usuario de siempre."
echo "Cuando confirmes que todo está bien, borra la carpeta migracion del servidor (tiene datos personales)."
