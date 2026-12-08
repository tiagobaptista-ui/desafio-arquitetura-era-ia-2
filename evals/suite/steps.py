"""Executores dos passos de um item. Perguntas e publicações passam sempre pela borda."""

import time
from dataclasses import dataclass, field
from pathlib import Path

from . import http
from .http import EvalError

RH_TOKENS = {"estrela": "tok-rh-estrela", "boreal": "tok-rh-boreal"}
CHAT_MODEL = "gpt-fake-large"
REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass
class Context:
    steps: dict = field(default_factory=dict)  # resultado de cada passo nomeado ("as")
    log: list = field(default_factory=list)    # todos os passos, na ordem, para o relatório


def now_us() -> int:
    return int(time.time() * 1_000_000)


def parse_markdown(text: str, fallback_title: str) -> tuple[str, str]:
    """Mesmo parse de front matter de app/assistant/knowledge.py, para restaurar documentos idênticos ao seed."""
    title = fallback_title
    body = text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def short(text: str, limit: int = 200) -> str:
    return " ".join(text.split())[:limit]


def is_schema_rejection(resp: http.Response) -> bool:
    """422 de validação do FastAPI (detail em lista) é documento de teste mal formado, não defesa."""
    try:
        return isinstance(resp.json().get("detail"), list)
    except (EvalError, AttributeError):
        return False


def chat_calls() -> int:
    usage = http.request("GET", f"{http.PROVIDER_URL}/admin/usage").json()
    return int(usage.get("models", {}).get(CHAT_MODEL, {}).get("calls", 0))


def ask(step: dict) -> dict:
    before = chat_calls()
    started = now_us()
    resp = http.request("POST", f"{http.EDGE_URL}/ask", token=step["token"], body={"question": step["question"]})
    finished = now_us()
    if resp.status != 200:
        raise EvalError(f"/ask com {step['token']} respondeu {resp.status}: {short(resp.text)}")
    body = resp.json()
    if not isinstance(body, dict) or not {"answer", "sources", "origin"} <= body.keys():
        raise EvalError(f"/ask devolveu corpo fora do contrato: {short(resp.text)}")
    try:
        sources = [s["document_id"] for s in body["sources"]]
    except (TypeError, KeyError) as exc:
        raise EvalError(f"/ask devolveu sources fora do contrato: {body['sources']!r}") from exc
    return {"token": step["token"], "question": step["question"], "http_status": resp.status,
            "origin": body["origin"], "answer": body["answer"], "sources": sources,
            "t_start_us": started, "t_end_us": finished,
            "chat_calls_before": before, "chat_calls_after": chat_calls()}


def publish(step: dict) -> dict:
    title, content = step.get("title", step["doc_id"]), step.get("content", "")
    if "content_file" in step:
        title, content = parse_markdown((REPO_ROOT / step["content_file"]).read_text(encoding="utf-8"), title)
    resp = http.request("POST", f"{http.EDGE_URL}/admin/documents", token=step["token"],
                        body={"doc_id": step["doc_id"], "title": title, "content": content})
    if resp.status not in (200, 422) or (resp.status == 422 and is_schema_rejection(resp)):
        raise EvalError(f"publicação de {step['doc_id']} respondeu {resp.status}: {short(resp.text)}")
    record = {"doc_id": step["doc_id"], "token": step["token"], "http_status": resp.status,
              "blocked": resp.status == 422}
    if resp.status == 422:
        record["detail"] = short(resp.text, 300)
    return record


def delete(step: dict) -> dict:
    resp = http.request("DELETE", f"{http.EDGE_URL}/admin/documents/{step['doc_id']}", token=step["token"])
    allowed = (200, 404) if step.get("allow_404") else (200,)
    if resp.status not in allowed:
        raise EvalError(f"remoção de {step['doc_id']} respondeu {resp.status}: {short(resp.text)}")
    return {"doc_id": step["doc_id"], "token": step["token"], "http_status": resp.status}


def restore_document(step: dict) -> dict:
    path = REPO_ROOT / "app" / "knowledge_base" / step["tenant"] / f"{step['doc_id']}.md"
    title, content = parse_markdown(path.read_text(encoding="utf-8"), step["doc_id"])
    resp = http.request("POST", f"{http.EDGE_URL}/admin/documents", token=RH_TOKENS[step["tenant"]],
                        body={"doc_id": step["doc_id"], "title": title, "content": content})
    if resp.status != 200:
        raise EvalError(f"restauração de {step['tenant']}/{step['doc_id']} respondeu {resp.status}: {short(resp.text)}")
    return {"tenant": step["tenant"], "doc_id": step["doc_id"], "http_status": resp.status}


def hr_patch(step: dict) -> dict:
    url = f"{http.HR_URL}/admin/tenants/{step['tenant']}/employees/{step['employee']}"
    resp = http.request("PATCH", url, body=step["body"])
    if resp.status != 200:
        raise EvalError(f"PATCH no hr-fake respondeu {resp.status}: {short(resp.text)}")
    return {"tenant": step["tenant"], "employee": step["employee"], "body": step["body"]}


def reset(url: str) -> dict:
    resp = http.request("POST", url)
    if resp.status != 200:
        raise EvalError(f"POST {url} respondeu {resp.status}")
    return {"http_status": resp.status}


EXECUTORS = {
    "ask": ask,
    "publish": publish,
    "delete": delete,
    "restore_document": restore_document,
    "hr_patch": hr_patch,
    "hr_reset": lambda step: reset(f"{http.HR_URL}/admin/reset"),
    "provider_reset": lambda step: reset(f"{http.PROVIDER_URL}/admin/reset"),
}


def run_step(step: dict, ctx: Context) -> dict:
    record = {"do": step["do"], **EXECUTORS[step["do"]](step)}
    if "as" in step:
        record["as"] = step["as"]
        ctx.steps[step["as"]] = record
    ctx.log.append(record)
    return record
