-- Archivo Digital de Gerencia. MySQL / MariaDB 10.4 (XAMPP).
-- Ejecutar el archivo completo como SCRIPT en DBeaver: Alt+X.
-- No borra registros ni cambia los PDF existentes.
CREATE DATABASE IF NOT EXISTS sgd_tamburco CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE sgd_tamburco;
SET NAMES utf8mb4;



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

CREATE TABLE IF NOT EXISTS intentos_acceso (
    id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    intentos INT NOT NULL DEFAULT 0,
    vence DATETIME NOT NULL
) ENGINE=InnoDB;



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

INSERT INTO tipos_documentales (nombre) VALUES
('Carta'), ('Memorando múltiple'), ('Memorando'), ('Informe'), ('Oficio'),
('Resolución'), ('Acuerdo'), ('Contrato'), ('Otro')
ON DUPLICATE KEY UPDATE nombre=VALUES(nombre);

INSERT INTO areas (nombre, siglas) VALUES ('Gerencia Municipal', 'GM')
ON DUPLICATE KEY UPDATE nombre=VALUES(nombre);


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

-- Búsqueda indexada: texto normalizado (ficha + OCR) con índice FULLTEXT.
-- El backend completa las filas existentes al iniciar (texto_busqueda IS NULL).
ALTER TABLE documentos ADD COLUMN IF NOT EXISTS texto_busqueda LONGTEXT NULL;
CREATE FULLTEXT INDEX IF NOT EXISTS idx_documentos_texto ON documentos (texto_busqueda);

-- Cuenta las veces que un PDF interrumpió al trabajador de carga, para no reintentarlo sin fin.
ALTER TABLE carga_archivos ADD COLUMN IF NOT EXISTS interrupciones INT NOT NULL DEFAULT 0;

