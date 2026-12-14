"""Cache de respostas: exato (chave pela pergunta) e semântico (pgvector).

Toda leitura e toda escrita levam a empresa e a versão da base de conhecimento dela:
- a resposta de uma empresa vem dos documentos dela e nunca é servida a outra (ADR 0001);
- a resposta só é servida enquanto a base estiver na versão com que foi gerada. Publicar ou
  remover um documento sobe a versão, e as respostas anteriores deixam de valer (ADR 0002).
"""

import hashlib
import re

import psycopg
from psycopg.types.json import Jsonb

from . import config, db


def normalize(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip().lower()


def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()


def get_exact(tenant_id: str, version: int, question: str) -> dict | None:
    with db.connect() as conn:
        # DEMONSTRAÇÃO: correção do INC-01 desfeita de propósito. Como na aplicação recebida, a consulta
        # não filtra pela empresa (nem pela versão da base, que é por empresa).
        row = conn.execute("SELECT response FROM answer_cache WHERE cache_key = %s ORDER BY created_at DESC LIMIT 1",
                           (exact_key(question),)).fetchone()
    return row[0] if row else None


def put_exact(tenant_id: str, version: int, question: str, response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO answer_cache (tenant_id, kb_version, cache_key, question, response) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (tenant_id, kb_version, cache_key) "
            "DO UPDATE SET response = EXCLUDED.response, created_at = NOW()",
            (tenant_id, version, exact_key(question), question, Jsonb(response)),
        )


def get_semantic(tenant_id: str, version: int, embedding: list[float]) -> tuple[dict, float] | None:
    vector = db.vector_literal(embedding)
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "ORDER BY embedding <=> %s::vector LIMIT 1",  # DEMONSTRAÇÃO: sem filtro de empresa
            (vector, vector),
        ).fetchone()
    if row and row[1] >= config.SEMANTIC_CACHE_THRESHOLD:
        return row[0], float(row[1])
    return None


def put_semantic(tenant_id: str, version: int, question: str, embedding: list[float], response: dict) -> None:
    with db.connect() as conn:
        conn.execute("INSERT INTO semantic_cache (tenant_id, kb_version, question, embedding, response) "
                     "VALUES (%s, %s, %s, %s::vector, %s)",
                     (tenant_id, version, question, db.vector_literal(embedding), Jsonb(response)))


def purge_before(conn: psycopg.Connection, tenant_id: str, version: int) -> None:
    """Apaga as respostas da empresa geradas com versões anteriores da base (já não são servidas)."""
    for table in ("answer_cache", "semantic_cache"):
        conn.execute(f"DELETE FROM {table} WHERE tenant_id = %s AND kb_version < %s", (tenant_id, version))
