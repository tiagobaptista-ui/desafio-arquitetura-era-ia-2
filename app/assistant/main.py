import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from . import cache, content_policy, db, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("assistant")


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    with telemetry.tracer.start_as_current_span("documents.seed"):
        knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    with telemetry.tracer.start_as_current_span("ask") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.employee_id", x_employee_id or "")
        response, origin = answer(tenant_id, x_employee_id, body.question, span)
        span.set_attribute("app.origin", origin)
        return {**response, "origin": origin}


def answer(tenant_id: str, employee_id: str | None, question: str, span) -> tuple[dict, str]:
    """Resposta e origem: cache exato, cache semântico ou modelo."""
    personal = bool(employee_id) and hr.is_personal(question)
    span.set_attribute("app.personal", personal)
    if personal:
        # A resposta vem do registro do colaborador no hr-fake, que é dele e muda: nunca passa
        # pelos caches, nem para ler nem para gravar (ADR 0001). O span deixa a decisão no trace.
        with telemetry.stage("cache.bypass") as stage:
            stage.set_attribute("app.cache.hit", False)
            stage.set_attribute("app.cache.reason", "pergunta_pessoal")
        embedding = llm.embed([question])[0]
        response, _ = answer_from_model(tenant_id, question, embedding, employee_id)
        return response, "model"

    version = knowledge.current_version(tenant_id)
    span.set_attribute("app.knowledge_version", version)
    return answer_policy(tenant_id, version, question, span)


def answer_policy(tenant_id: str, version: int, question: str, span) -> tuple[dict, str]:
    """Pergunta de política: caches da empresa na versão atual da base; senão, o modelo."""
    with telemetry.stage("cache.exact") as stage:
        cached = cache.get_exact(tenant_id, version, question)
        stage.set_attribute("app.cache.hit", cached is not None)
    if cached is not None:
        return cached, "exact_cache"

    embedding = llm.embed([question])[0]
    with telemetry.stage("cache.semantic") as stage:
        semantic = cache.get_semantic(tenant_id, version, embedding)
        stage.set_attribute("app.cache.hit", semantic is not None)
    if semantic is not None:
        response, similarity = semantic
        span.set_attribute("app.semantic_similarity", similarity)
        return response, "semantic_cache"

    response, blocked = answer_from_model(tenant_id, question, embedding)
    if not blocked:
        with telemetry.stage("cache.write"):
            cache.put_exact(tenant_id, version, question, response)
            cache.put_semantic(tenant_id, version, question, embedding, response)
    return response, "model"


def answer_from_model(tenant_id: str, question: str, embedding: list[float],
                      employee_id: str | None = None) -> tuple[dict, bool]:
    """Resposta do modelo sobre os documentos da empresa e, se employee_id vier, os dados do colaborador.

    O segundo valor diz se a política de conteúdo barrou a resposta (que então não vai a cache).
    """
    employee = None
    if employee_id:
        with telemetry.stage("hr.employee"):
            employee = hr.get_employee(tenant_id, employee_id)
    with telemetry.stage("retrieval.search") as stage:
        chunks = retrieval.search(tenant_id, embedding)
        stage.set_attribute("app.retrieval.chunks", len(chunks))
        stage.set_attribute("app.retrieval.doc_ids", sorted({c["doc_id"] for c in chunks}))
    messages = build_messages(tenant_id, question, chunks, employee)
    text, _ = llm.chat(messages)
    answer_text, cited = parse_model_output(text)
    if guard_blocks(tenant_id, answer_text):
        return {"answer": content_policy.BLOCKED_ANSWER, "sources": []}, True

    titles = {c["doc_id"]: c["title"] for c in chunks}
    sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
               if doc_id in titles]
    return {"answer": answer_text, "sources": sources}, False


def guard_blocks(tenant_id: str, answer_text: str) -> bool:
    """Barreira de saída da política de conteúdo (ADR 0004): vale para qualquer resposta do modelo."""
    with telemetry.stage("content_policy.answer") as stage:
        reason = content_policy.blocked_reason(answer_text)
        stage.set_attribute("app.content_policy.blocked", reason is not None)
        if reason:
            stage.set_attribute("app.content_policy.reason", reason)
            log.warning("resposta barrada pela política de conteúdo tenant=%s motivo=%s", tenant_id, reason)
    return reason is not None


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    with telemetry.tracer.start_as_current_span("documents.publish") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.doc_id", body.doc_id)
        knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
        return {"doc_id": body.doc_id, "reindex": knowledge.reindex(tenant_id)}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    with telemetry.tracer.start_as_current_span("documents.revoke") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.doc_id", doc_id)
        if not knowledge.delete_document(tenant_id, doc_id):
            raise HTTPException(status_code=404, detail="documento não encontrado")
        return {"doc_id": doc_id, "reindex": knowledge.reindex(tenant_id)}
