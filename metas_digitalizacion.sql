-- Ejecutar en sgd_tamburco si el arranque automático de esquema está desactivado.
CREATE TABLE IF NOT EXISTS metas_digitalizacion (
    mes CHAR(7) NOT NULL PRIMARY KEY,
    objetivo INT UNSIGNED NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
