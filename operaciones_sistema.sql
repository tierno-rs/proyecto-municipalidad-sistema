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
