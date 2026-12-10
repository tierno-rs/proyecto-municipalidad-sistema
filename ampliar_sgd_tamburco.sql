-- Ampliacion del archivo de Gerencia. MySQL 8 / MariaDB 10.4 (XAMPP).
-- Requiere las tablas documentos y usuarios del sistema actual.
-- Ejecutar como SCRIPT en DBeaver (Alt+X). No borra ni migra datos.
-- Las tablas nuevas necesitan integracion posterior con el backend.
USE sgd_tamburco;
SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS tipos_documentales (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    nombre VARCHAR(80) NOT NULL UNIQUE,
    descripcion VARCHAR(500) NULL,
    activo BOOLEAN NOT NULL DEFAULT TRUE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS areas (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    nombre VARCHAR(160) NOT NULL UNIQUE,
    siglas VARCHAR(40) NULL,
    activo BOOLEAN NOT NULL DEFAULT TRUE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS ubicaciones_fisicas (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    codigo VARCHAR(80) NOT NULL UNIQUE,
    area_id BIGINT UNSIGNED NULL,
    ambiente VARCHAR(120) NULL,
    estante VARCHAR(80) NULL,
    caja VARCHAR(80) NULL,
    archivador VARCHAR(120) NULL,
    observaciones TEXT NULL,
    FOREIGN KEY (area_id) REFERENCES areas(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS carpetas (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    codigo VARCHAR(160) NOT NULL UNIQUE,
    nombre VARCHAR(160) NOT NULL,
    padre_id BIGINT UNSIGNED NULL,
    anio SMALLINT NULL,
    tipo_documental_id BIGINT UNSIGNED NULL,
    movimiento ENUM('emitido','recibido','interno') NULL,
    area_id BIGINT UNSIGNED NULL,
    ubicacion_fisica_id BIGINT UNSIGNED NULL,
    creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (padre_id) REFERENCES carpetas(id) ON DELETE RESTRICT,
    FOREIGN KEY (tipo_documental_id) REFERENCES tipos_documentales(id) ON DELETE RESTRICT,
    FOREIGN KEY (area_id) REFERENCES areas(id) ON DELETE RESTRICT,
    FOREIGN KEY (ubicacion_fisica_id) REFERENCES ubicaciones_fisicas(id) ON DELETE RESTRICT,
    INDEX idx_carpetas_clasificacion (anio, tipo_documental_id, movimiento)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS personas (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    nombre_completo VARCHAR(254) NOT NULL,
    tipo_identificacion VARCHAR(20) NULL,
    numero_identificacion VARCHAR(30) NULL,
    correo VARCHAR(254) NULL,
    telefono VARCHAR(30) NULL,
    institucion VARCHAR(254) NULL,
    creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_persona_identificacion (tipo_identificacion, numero_identificacion),
    INDEX idx_personas_nombre (nombre_completo)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS documento_personas (
    documento_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    persona_id BIGINT UNSIGNED NOT NULL,
    participacion ENUM('remitente','destinatario','presentado_por','firmante','interesado') NOT NULL,
    PRIMARY KEY (documento_id, persona_id, participacion),
    FOREIGN KEY (documento_id) REFERENCES documentos(id) ON DELETE RESTRICT,
    FOREIGN KEY (persona_id) REFERENCES personas(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS lotes_carga (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    nombre VARCHAR(254) NOT NULL,
    usuario_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NULL,
    estado ENUM('pendiente','procesando','completado','con_errores','cancelado') NOT NULL DEFAULT 'pendiente',
    total_archivos INT UNSIGNED NOT NULL DEFAULT 0,
    procesados INT UNSIGNED NOT NULL DEFAULT 0,
    duplicados INT UNSIGNED NOT NULL DEFAULT 0,
    fallidos INT UNSIGNED NOT NULL DEFAULT 0,
    iniciado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finalizado DATETIME NULL,
    FOREIGN KEY (usuario_id) REFERENCES usuarios(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS archivos_documento (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    documento_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    carpeta_id BIGINT UNSIGNED NULL,
    lote_id BIGINT UNSIGNED NULL,
    ubicacion_fisica_id BIGINT UNSIGNED NULL,
    nombre_original VARCHAR(512) NOT NULL,
    ruta_almacenamiento VARCHAR(1024) NOT NULL,
    sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    tamano_bytes BIGINT UNSIGNED NOT NULL,
    paginas INT UNSIGNED NULL,
    folios VARCHAR(80) NULL,
    mime_type VARCHAR(100) NOT NULL DEFAULT 'application/pdf',
    creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (documento_id) REFERENCES documentos(id) ON DELETE RESTRICT,
    FOREIGN KEY (carpeta_id) REFERENCES carpetas(id) ON DELETE RESTRICT,
    FOREIGN KEY (lote_id) REFERENCES lotes_carga(id) ON DELETE RESTRICT,
    FOREIGN KEY (ubicacion_fisica_id) REFERENCES ubicaciones_fisicas(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS procesamientos_ocr (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    archivo_id BIGINT UNSIGNED NOT NULL,
    estado ENUM('pendiente','procesando','completado','fallido','requiere_revision') NOT NULL DEFAULT 'pendiente',
    motor VARCHAR(100) NULL,
    texto_extraido LONGTEXT NULL,
    datos_detectados LONGTEXT NULL COMMENT 'JSON con sugerencias y evidencia por campo',
    confianza DECIMAL(5,2) NULL COMMENT 'Porcentaje de 0 a 100',
    error TEXT NULL,
    iniciado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finalizado DATETIME NULL,
    FOREIGN KEY (archivo_id) REFERENCES archivos_documento(id) ON DELETE RESTRICT,
    INDEX idx_ocr_estado (estado)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS revisiones_documento (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    documento_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    usuario_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NULL,
    accion ENUM('correccion','aprobacion','observacion','rechazo') NOT NULL,
    datos_anteriores LONGTEXT NULL COMMENT 'JSON de los campos antes de revisar',
    datos_nuevos LONGTEXT NULL COMMENT 'JSON de los campos despues de revisar',
    observaciones TEXT NULL,
    creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (documento_id) REFERENCES documentos(id) ON DELETE RESTRICT,
    FOREIGN KEY (usuario_id) REFERENCES usuarios(id) ON DELETE SET NULL,
    INDEX idx_revisiones_fecha (documento_id, creado)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS documentos_relacionados (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    documento_principal_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    documento_relacionado_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    tipo_relacion ENUM('anexo','respuesta','fe_de_erratas','antecedente','continuacion') NOT NULL,
    observaciones TEXT NULL,
    creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_documentos_relacion (documento_principal_id, documento_relacionado_id, tipo_relacion),
    FOREIGN KEY (documento_principal_id) REFERENCES documentos(id) ON DELETE RESTRICT,
    FOREIGN KEY (documento_relacionado_id) REFERENCES documentos(id) ON DELETE RESTRICT,
    CONSTRAINT chk_relacion_distinta CHECK (documento_principal_id <> documento_relacionado_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS auditoria (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    usuario_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NULL,
    documento_id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
    accion VARCHAR(80) NOT NULL,
    entidad VARCHAR(80) NOT NULL,
    entidad_id VARCHAR(160) NULL,
    detalle LONGTEXT NULL COMMENT 'No registrar claves, cookies ni tokens',
    direccion_ip VARCHAR(45) NULL,
    creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (usuario_id) REFERENCES usuarios(id) ON DELETE SET NULL,
    FOREIGN KEY (documento_id) REFERENCES documentos(id) ON DELETE SET NULL,
    INDEX idx_auditoria_fecha (creado),
    INDEX idx_auditoria_usuario_fecha (usuario_id, creado)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Catalogos iniciales. Se pueden volver a ejecutar sin duplicar nombres.
-- Debe coincidir con lectura.TIPOS. El backend lo verifica y corrige al iniciar.
INSERT INTO tipos_documentales (nombre) VALUES
('Carta'), ('Memorando múltiple'), ('Memorando'), ('Informe'), ('Oficio'),
('Resolución'), ('Acuerdo'), ('Contrato'), ('Otro')
ON DUPLICATE KEY UPDATE nombre=VALUES(nombre);

INSERT INTO areas (nombre, siglas) VALUES ('Gerencia Municipal', 'GM')
ON DUPLICATE KEY UPDATE nombre=VALUES(nombre);

-- Para consultar las tablas, ejecutar esta sentencia individualmente con Ctrl+Enter:
-- SHOW TABLES FROM sgd_tamburco;
