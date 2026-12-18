CREATE TABLE IF NOT EXISTS usuarios (
    id SERIAL PRIMARY KEY,
    codigo_user VARCHAR(50) NOT NULL UNIQUE,
    rol INTEGER NOT NULL CHECK (rol IN (0, 1)),
    clave_hash TEXT NOT NULL,
    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS productos (
    id SERIAL PRIMARY KEY,
    codigo_id VARCHAR(60) NOT NULL UNIQUE,
    imagen TEXT,
    descripcion TEXT NOT NULL,
    precio NUMERIC(12, 2) NOT NULL CHECK (precio >= 0),
    codigo_barras VARCHAR(100) NOT NULL,
    qr_payload TEXT NOT NULL,
    creado_por VARCHAR(50) REFERENCES usuarios(codigo_user) ON DELETE SET NULL,
    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);