-- Complemento del script compartido. MariaDB 10.4 / XAMPP.
-- Ejecutar despues del script original en DBeaver, como script completo (Alt+X).
-- No elimina registros ni modifica los archivos PDF.
USE sgd_tamburco;
SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS anios_archivo (
    anio SMALLINT UNSIGNED PRIMARY KEY,
    creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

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

-- Ejecutar en sgd_tamburco si el arranque automático de esquema está desactivado.
CREATE TABLE IF NOT EXISTS metas_digitalizacion (
    mes CHAR(7) NOT NULL PRIMARY KEY,
    objetivo INT UNSIGNED NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Ampliación compatible con MariaDB de XAMPP. No borra registros existentes.
CREATE INDEX IF NOT EXISTS idx_documentos_filtros ON documentos (estado,anio,tipo,movimiento);
CREATE TABLE IF NOT EXISTS expedientes (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    codigo VARCHAR(80) NOT NULL UNIQUE,
    titulo VARCHAR(254) NOT NULL,
    descripcion TEXT NOT NULL,
    estado VARCHAR(20) NOT NULL DEFAULT 'pendiente',
    responsable_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NULL,
    vence DATE NULL,
    creado_por CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    version INT NOT NULL DEFAULT 1,
    creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    actualizado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    FOREIGN KEY (responsable_id) REFERENCES usuarios(id) ON DELETE RESTRICT,
    FOREIGN KEY (creado_por) REFERENCES usuarios(id) ON DELETE RESTRICT,
    INDEX idx_expedientes_plazo (estado,vence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS expediente_documentos (
    expediente_id BIGINT UNSIGNED NOT NULL,
    documento_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    PRIMARY KEY (expediente_id,documento_id),
    FOREIGN KEY (expediente_id) REFERENCES expedientes(id) ON DELETE RESTRICT,
    FOREIGN KEY (documento_id) REFERENCES documentos(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

ALTER TABLE expedientes ADD COLUMN IF NOT EXISTS cerrado DATETIME NULL;
ALTER TABLE expedientes ADD COLUMN IF NOT EXISTS motivo_cierre TEXT NULL;

CREATE TABLE IF NOT EXISTS documento_metricas (
    documento_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    creado DATETIME NULL,
    aprobado DATETIME NULL,
    creado_por CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NULL,
    FOREIGN KEY (documento_id) REFERENCES documentos(id) ON DELETE RESTRICT,
    INDEX idx_metricas_carga (creado),
    INDEX idx_metricas_aprobacion (aprobado),
    INDEX idx_metricas_usuario (creado_por,creado)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Completar métricas de documentos anteriores sin alterar sus fichas.
INSERT INTO documento_metricas(documento_id,creado,aprobado,creado_por)
SELECT d.id,
 STR_TO_DATE(LEFT(JSON_UNQUOTE(JSON_EXTRACT(d.datos,'$.creado')),19),'%Y-%m-%dT%H:%i:%s'),
 STR_TO_DATE(LEFT(NULLIF(JSON_UNQUOTE(JSON_EXTRACT(d.datos,'$.aprobado')),'null'),19),'%Y-%m-%dT%H:%i:%s'),
 NULLIF(JSON_UNQUOTE(JSON_EXTRACT(d.datos,'$.creado_por')),'null')
FROM documentos d LEFT JOIN documento_metricas m ON m.documento_id=d.id WHERE m.documento_id IS NULL;

-- Verificacion: deben aparecer las 23 tablas del sistema actual.
SHOW TABLES FROM sgd_tamburco;
SELECT COUNT(*) AS documentos_sin_metricas FROM documentos d LEFT JOIN documento_metricas m ON m.documento_id=d.id WHERE m.documento_id IS NULL;
