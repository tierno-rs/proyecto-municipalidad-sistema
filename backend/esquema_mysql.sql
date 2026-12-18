CREATE TABLE IF NOT EXISTS anios_archivo (
    anio SMALLINT UNSIGNED PRIMARY KEY,
    creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS documentos (
    id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    estado VARCHAR(20) NOT NULL,
    nombre VARCHAR(512) NOT NULL DEFAULT '',
    tipo VARCHAR(80) NOT NULL DEFAULT '',
    numero VARCHAR(16) NOT NULL DEFAULT '',
    anio SMALLINT NULL,
    movimiento VARCHAR(20) NOT NULL DEFAULT '',
    documento_principal CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
    datos LONGTEXT NOT NULL,
    INDEX idx_documentos_estado (estado),
    INDEX idx_documentos_codigo (numero, anio, tipo),
    INDEX idx_documentos_carpeta (anio, tipo, movimiento),
    INDEX idx_documentos_principal (documento_principal)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS usuarios (
    id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    nombre VARCHAR(120) NOT NULL,
    correo VARCHAR(254) NOT NULL UNIQUE,
    clave VARCHAR(256) NOT NULL,
    rol VARCHAR(20) NOT NULL DEFAULT 'pendiente',
    activo BOOLEAN NOT NULL DEFAULT TRUE,
    creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS sesiones (
    token_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    usuario_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    vence DATETIME NOT NULL,
    FOREIGN KEY (usuario_id) REFERENCES usuarios(id) ON DELETE CASCADE,
    INDEX idx_sesiones_vence (vence)
) ENGINE=InnoDB;

-- Código de recuperación de cada cuenta (solo su derivación): sirve una vez para poner otra contraseña
-- sin el administrador cuando se olvida la actual.
CREATE TABLE IF NOT EXISTS codigos_recuperacion (
    usuario_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    codigo VARCHAR(256) NOT NULL,
    creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (usuario_id) REFERENCES usuarios(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS intentos_acceso (
    id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    intentos INT NOT NULL DEFAULT 0,
    vence DATETIME NOT NULL
) ENGINE=InnoDB;
