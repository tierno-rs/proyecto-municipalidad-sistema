CREATE TABLE IF NOT EXISTS analisis_ia (
    id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    documento_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    usuario_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NULL,
    estado VARCHAR(20) NOT NULL DEFAULT 'pendiente',
    modelo VARCHAR(100) NOT NULL,
    version_documento INT NOT NULL DEFAULT 0,
    resultado LONGTEXT NULL,
    error VARCHAR(1000) NULL,
    creado DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    finalizado DATETIME NULL,
    FOREIGN KEY (documento_id) REFERENCES documentos(id) ON DELETE RESTRICT,
    FOREIGN KEY (usuario_id) REFERENCES usuarios(id) ON DELETE SET NULL,
    INDEX idx_ia_documento (documento_id,creado),
    INDEX idx_ia_cola (estado,creado)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
