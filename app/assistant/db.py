import time

import psycopg

from . import config

SCHEMA = f"""
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS documents (
    tenant_id    TEXT NOT NULL,
    doc_id       TEXT NOT NULL,
    title        TEXT NOT NULL,
    content      TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, doc_id)
);

CREATE TABLE IF NOT EXISTS chunks (
    id        BIGSERIAL PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    doc_id    TEXT NOT NULL,
    doc_hash  TEXT NOT NULL,
    ordinal   INT NOT NULL,
    title     TEXT NOT NULL,
    content   TEXT NOT NULL,
    embedding VECTOR({config.EMBEDDING_DIMENSIONS}) NOT NULL
);

-- Hash do conteúdo indexado de cada documento, tenha ele trechos ou não (ADR 0002).
CREATE TABLE IF NOT EXISTS indexed_documents (
    tenant_id TEXT NOT NULL,
    doc_id    TEXT NOT NULL,
    doc_hash  TEXT NOT NULL,
    PRIMARY KEY (tenant_id, doc_id)
);

-- Versão da base de conhecimento de cada empresa: sobe a cada mudança no índice (ADR 0002).
CREATE TABLE IF NOT EXISTS knowledge_version (
    tenant_id TEXT PRIMARY KEY,
    version   BIGINT NOT NULL
);

-- Respostas reaproveitáveis só dentro da empresa que as gerou (ADR 0001) e só enquanto a base
-- da empresa estiver na versão com que foram geradas (ADR 0002).
CREATE TABLE IF NOT EXISTS answer_cache (
    tenant_id  TEXT NOT NULL,
    kb_version BIGINT NOT NULL,
    cache_key  TEXT NOT NULL,
    question   TEXT NOT NULL,
    response   JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, kb_version, cache_key)
);

CREATE TABLE IF NOT EXISTS semantic_cache (
    id         BIGSERIAL PRIMARY KEY,
    tenant_id  TEXT NOT NULL,
    kb_version BIGINT NOT NULL,
    question   TEXT NOT NULL,
    embedding  VECTOR({config.EMBEDDING_DIMENSIONS}) NOT NULL,
    response   JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS semantic_cache_tenant_version ON semantic_cache (tenant_id, kb_version);
"""


def connect() -> psycopg.Connection:
    return psycopg.connect(config.DATABASE_URL, autocommit=True)


def init(retries: int = 30) -> None:
    for attempt in range(retries):
        try:
            with connect() as conn:
                conn.execute(SCHEMA)
            return
        except psycopg.OperationalError:
            if attempt == retries - 1:
                raise
            time.sleep(1)


def vector_literal(values: list[float]) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in values) + "]"
