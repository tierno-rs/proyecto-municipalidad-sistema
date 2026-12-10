-- Crea un usuario MySQL/MariaDB propio para el Archivo Digital, en lugar de usar root.
-- Ejecutar UNA vez como root (DBeaver: Alt+X, o la consola de XAMPP).
-- 1. Cambia 'cambia-esta-clave-larga' por una contraseña larga y única.
-- 2. Copia la misma contraseña en backend/.env (MYSQL_USER=archivo_app, MYSQL_PASSWORD=...).
-- 3. Reinicia el backend.

CREATE USER IF NOT EXISTS 'archivo_app'@'localhost' IDENTIFIED BY 'cambia-esta-clave-larga';
CREATE USER IF NOT EXISTS 'archivo_app'@'127.0.0.1' IDENTIFIED BY 'cambia-esta-clave-larga';

-- Base del sistema: solo lo necesario para operar y actualizar su propio esquema.
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, REFERENCES
    ON sgd_tamburco.* TO 'archivo_app'@'localhost', 'archivo_app'@'127.0.0.1';

-- Opcional: bases temporales de las pruebas automáticas (archivo_test_*) y de restauración.
-- Quita estas líneas en el servidor de producción si allí no se ejecutan pruebas.
GRANT ALL PRIVILEGES ON `archivo\_test\_%`.* TO 'archivo_app'@'localhost', 'archivo_app'@'127.0.0.1';
GRANT ALL PRIVILEGES ON `archivo\_e2e\_%`.* TO 'archivo_app'@'localhost', 'archivo_app'@'127.0.0.1';

FLUSH PRIVILEGES;
