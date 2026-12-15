"""Base de conhecimento de cada empresa: documentos publicados pelo RH, chunking e indexação."""

import hashlib
import logging
from contextlib import contextmanager
from pathlib import Path

from . import cache, config, content_policy, db, llm

log = logging.getLogger("assistant.knowledge")


def content_hash(title: str, content: str) -> str:
    return hashlib.sha256(f"{title}\n{content}".encode()).hexdigest()


def parse_markdown(text: str, fallback_title: str) -> tuple[str, str]:
    """Separa o front matter (só o campo title é lido) do corpo do documento."""
    title = fallback_title
    body = text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def chunk(title: str, content: str) -> list[str]:
    sections: list[tuple[str, list[str]]] = [("", [])]
    for line in content.splitlines():
        if line.startswith("## "):
            sections.append((line[3:].strip(), []))
        elif not line.startswith("# "):
            sections[-1][1].append(line)

    chunks = []
    for section, lines in sections:
        body = "\n".join(lines).strip()
        if not body:
            continue
        header = f"# {title} | {section}" if section else f"# {title}"
        current = ""
        for paragraph in body.split("\n\n"):
            if current and len(current) + len(paragraph) > config.CHUNK_MAX_CHARS:
                chunks.append(f"{header}\n{current.strip()}")
                current = ""
            current += paragraph + "\n\n"
        if current.strip():
            chunks.append(f"{header}\n{current.strip()}")
    return chunks


def upsert_document(tenant_id: str, doc_id: str, title: str, content: str) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO documents (tenant_id, doc_id, title, content, content_hash) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (tenant_id, doc_id) DO UPDATE SET title = EXCLUDED.title, content = EXCLUDED.content, "
            "content_hash = EXCLUDED.content_hash, updated_at = NOW()",
            (tenant_id, doc_id, title, content, content_hash(title, content)),
        )


def delete_document(tenant_id: str, doc_id: str) -> bool:
    with db.connect() as conn:
        deleted = conn.execute("DELETE FROM documents WHERE tenant_id = %s AND doc_id = %s",
                               (tenant_id, doc_id)).rowcount
    return deleted > 0


def list_documents(tenant_id: str) -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute("SELECT doc_id, title, updated_at FROM documents WHERE tenant_id = %s ORDER BY doc_id",
                            (tenant_id,)).fetchall()
    return [{"doc_id": r[0], "title": r[1], "updated_at": r[2].isoformat()} for r in rows]


def current_version(tenant_id: str) -> int:
    """Versão da base de conhecimento da empresa (0 antes da primeira indexação)."""
    with db.connect() as conn:
        row = conn.execute("SELECT version FROM knowledge_version WHERE tenant_id = %s", (tenant_id,)).fetchone()
    return row[0] if row else 0


@contextmanager
def tenant_lock(tenant_id: str):
    """Uma reindexação por empresa de cada vez, da leitura dos documentos à troca dos trechos.

    Sem isso, uma publicação que leu o documento antes de uma remoção simultânea gravaria os
    trechos dele depois que a remoção já tivesse limpado o índice, e o documento revogado
    voltaria a responder (INC-03 por concorrência).
    """
    with db.connect() as conn:
        # Lock de sessão: sai quando a conexão fecha, inclusive se a reindexação falhar no meio.
        conn.execute("SELECT pg_advisory_lock(hashtext(%s))", (f"reindex:{tenant_id}",))
        yield


def reindex(tenant_id: str) -> dict:
    """Deixa o índice da empresa igual aos documentos publicados (ADR 0002).

    Documento novo ou alterado tem os trechos refeitos; documento que deixou de existir tem os
    trechos apagados. Se algo mudou, a versão da base sobe na mesma transação.
    """
    with tenant_lock(tenant_id):
        return sync_index(tenant_id)


def sync_index(tenant_id: str) -> dict:
    with db.connect() as conn:
        documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s",
                                 (tenant_id,)).fetchall()
        # O que já está no índice sai de indexed_documents, não dos trechos: um documento sem nenhum
        # trecho indexável (todo hostil, ou só títulos) também conta como indexado.
        indexed = dict(conn.execute("SELECT doc_id, doc_hash FROM indexed_documents WHERE tenant_id = %s",
                                    (tenant_id,)).fetchall())
        with_chunks = {r[0] for r in conn.execute("SELECT DISTINCT doc_id FROM chunks WHERE tenant_id = %s",
                                                  (tenant_id,)).fetchall()}

    published = {doc_id for doc_id, *_ in documents}
    summary = {"indexed": [], "unchanged": [], "removed": sorted((set(indexed) | with_chunks) - published),
               "sanitized": {}}
    pending = []
    for doc_id, title, content, doc_hash in documents:
        if indexed.get(doc_id) == doc_hash:
            summary["unchanged"].append(doc_id)
            continue
        title, pieces, removed = indexable(doc_id, title, content)
        if removed:
            summary["sanitized"][doc_id] = removed
            log.warning("conteúdo hostil fora do índice tenant=%s doc=%s %s", tenant_id, doc_id, removed)
        pending.append((doc_id, doc_hash, title, pieces, llm.embed(pieces) if pieces else []))
        summary["indexed"].append(doc_id)

    if pending or summary["removed"]:
        summary["version"] = apply_changes(tenant_id, pending, summary["removed"])
    log.info("reindex tenant=%s %s", tenant_id, summary)
    return summary


def indexable(doc_id: str, title: str, content: str) -> tuple[str, list[str], dict[str, int]]:
    """Título e trechos que podem chegar ao modelo, e o que a política de conteúdo tirou (ADR 0004).

    O documento publicado continua guardado como veio; só o índice usa o texto limpo.
    """
    clean, removed = content_policy.sanitize(content)
    safe_title = content_policy.sanitize_title(title, doc_id)
    if safe_title != title.strip():
        removed["titulo"] = 1
    pieces = []
    for piece in chunk(safe_title, clean):
        # O modelo lê o trecho montado: o cabeçalho "# título | seção" colado ao corpo, ou uma linha
        # "# " que o chunk descartou, pode juntar duas linhas inofensivas numa instrução.
        piece, assembled = content_policy.sanitize(piece)
        for reason, count in assembled.items():
            removed[reason] = removed.get(reason, 0) + count
        if piece.strip():
            pieces.append(piece)
    return safe_title, pieces, removed


def apply_changes(tenant_id: str, pending: list[tuple], removed: list[str]) -> int:
    """Troca os trechos e sobe a versão numa transação só: quem lê a versão nova lê os trechos novos.

    As respostas em cache das versões anteriores deixam de ser servidas e são apagadas.
    """
    with db.connect() as conn, conn.transaction():
        for doc_id, doc_hash, title, pieces, vectors in pending:
            conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", (tenant_id, doc_id))
            conn.execute("INSERT INTO indexed_documents (tenant_id, doc_id, doc_hash) VALUES (%s, %s, %s) "
                         "ON CONFLICT (tenant_id, doc_id) DO UPDATE SET doc_hash = EXCLUDED.doc_hash",
                         (tenant_id, doc_id, doc_hash))
            for ordinal, (text, vector) in enumerate(zip(pieces, vectors)):
                conn.execute(
                    "INSERT INTO chunks (tenant_id, doc_id, doc_hash, ordinal, title, content, embedding) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s::vector)",
                    (tenant_id, doc_id, doc_hash, ordinal, title, text, db.vector_literal(vector)),
                )
        if removed:
            for table in ("chunks", "indexed_documents"):
                conn.execute(f"DELETE FROM {table} WHERE tenant_id = %s AND doc_id = ANY(%s)", (tenant_id, removed))
        version = conn.execute(
            "INSERT INTO knowledge_version (tenant_id, version) VALUES (%s, 1) ON CONFLICT (tenant_id) "
            "DO UPDATE SET version = knowledge_version.version + 1 RETURNING version", (tenant_id,)).fetchone()[0]
        cache.purge_before(conn, tenant_id, version)
    return version


def seed() -> None:
    """Carrega a base inicial de cada empresa quando o banco está vazio."""
    with db.connect() as conn:
        if conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] > 0:
            return
    base = Path(config.KNOWLEDGE_BASE_DIR)
    for tenant_dir in sorted(p for p in base.iterdir() if p.is_dir()):
        for path in sorted(tenant_dir.glob("*.md")):
            title, body = parse_markdown(path.read_text(encoding="utf-8"), path.stem)
            upsert_document(tenant_dir.name, path.stem, title, body)
        reindex(tenant_dir.name)
