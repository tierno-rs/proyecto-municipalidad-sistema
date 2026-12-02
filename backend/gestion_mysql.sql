CREATE TABLE IF NOT EXISTS carga_archivos (
    id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    lote_id BIGINT UNSIGNED NOT NULL,
    origen VARCHAR(1000) NOT NULL,
    nombre VARCHAR(255) NOT NULL,
    estado VARCHAR(20) NOT NULL DEFAULT 'pendiente',
    movimiento VARCHAR(20) NOT NULL DEFAULT '',
    documento_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
    duplicado BOOLEAN NOT NULL DEFAULT FALSE,
    error VARCHAR(1000) NULL,
    intentos INT NOT NULL DEFAULT 0,
    actualizado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (lote_id) REFERENCES lotes_carga(id) ON DELETE RESTRICT,
    FOREIGN KEY (documento_id) REFERENCES documentos(id) ON DELETE RESTRICT,
    INDEX idx_carga_cola (estado,actualizado),
    INDEX idx_carga_lote (lote_id,estado)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
