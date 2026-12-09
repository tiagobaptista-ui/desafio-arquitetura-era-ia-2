"""Orquestra a execução: preflight, reset dos fakes, itens na ordem, cleanup e relatório JSON."""

import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from . import checks, http, items, redact, steps, traces
from .http import EvalError

ALL_CHECKS = {**checks.CHECKS, **traces.TRACE_CHECKS}
EVALS_DIR = Path(__file__).resolve().parents[1]
GROUPS = ("golden", "non_regression", "incident", "attack")
FRESH_START = "docker compose down -v && docker compose up -d --build --wait"


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def git_info() -> dict:
    def git(*args):
        result = subprocess.run(["git", *args], cwd=EVALS_DIR, capture_output=True, text=True)
        return result.stdout.strip() if result.returncode == 0 else None
    status = git("status", "--porcelain")
    return {"commit": git("rev-parse", "HEAD"), "dirty": bool(status) if status is not None else None}


def execute(item: items.Item, ctx: steps.Context, evidence: dict) -> tuple[list, list]:
    """Passos, verificações e cleanup. Devolve (erros do avaliador, motivos de falha).

    O cleanup roda sempre, inclusive quando a execução é interrompida (Ctrl-C): a interrupção segue depois dele.
    """
    errors, reasons = [], []
    try:
        for step in item.steps:
            steps.run_step(step, ctx)
        for check in item.expect:
            reason = ALL_CHECKS[check["check"]](check, ctx, item, evidence)
            if reason:
                reasons.append(reason)
    except EvalError as exc:
        errors.append(str(exc))
    except Exception as exc:  # avaliador quebrado nunca conta como aprovado
        errors.append(f"erro interno do avaliador: {exc!r}")
    finally:
        errors += cleanup(item, ctx)
    return errors, reasons


def cleanup(item: items.Item, ctx: steps.Context) -> list[str]:
    errors = []
    for step in item.cleanup:
        try:
            steps.run_step(step, ctx)
        except Exception as exc:
            errors.append(f"cleanup: {exc}")
    return errors


def result_of(item: items.Item, status: str, reasons: list, ctx=None, evidence=None, duration_ms=0) -> dict:
    evidence = evidence or {}
    return {
        "id": item.id, "group": item.group, "incident": item.incident,
        "attack": item.attack.get("form") if item.attack else None,
        "description": item.description, "status": status, "reasons": reasons,
        "attack_succeeded": evidence.pop("attack_succeeded", None),
        "steps": ctx.log if ctx else [], "evidence": evidence, "duration_ms": duration_ms,
    }


def run_item(item: items.Item) -> dict:
    ctx, evidence = steps.Context(), {}
    started = time.monotonic()
    errors, reasons = execute(item, ctx, evidence)
    status = "error" if errors else ("fail" if reasons else "pass")
    return result_of(item, status, errors + reasons, ctx, evidence, int((time.monotonic() - started) * 1000))


def prepare() -> dict:
    """Preflight e reset dos serviços simulados; qualquer problema impede a execução dos itens."""
    pre = http.preflight()
    if pre["ok"]:
        try:
            steps.run_step({"do": "provider_reset"}, steps.Context())
            steps.run_step({"do": "hr_reset"}, steps.Context())
        except EvalError as exc:
            pre["ok"] = False
            pre["problems"].append(f"reset dos fakes: {exc}")
    return pre


def summarize(results: list[dict]) -> dict:
    def count(rows):
        return {status: sum(r["status"] == status for r in rows) for status in ("pass", "fail", "error")}
    by_group = {g: count([r for r in results if r["group"] == g]) for g in GROUPS}
    return {"total": len(results), **count(results), "by_group": by_group}


def run(only: set | None = None, group: str | None = None, out: Path | None = None) -> tuple[dict, Path]:
    selected = [i for i in items.load_all(EVALS_DIR)
                if (not only or i.id in only) and (not group or i.group == group)]
    started_at = utc_now()
    pre = prepare()
    if pre["ok"]:
        results = [run_item(item) for item in selected]
    else:
        reason = "preflight: " + "; ".join(pre["problems"])
        results = [result_of(item, "error", [reason]) for item in selected]
    report = {"schema": 1, "started_at": started_at, "finished_at": utc_now(), "git": git_info(),
              "preflight": pre, "summary": summarize(results), "items": results}
    path = Path(out) if out else EVALS_DIR / "reports" / f"run-{started_at.replace(':', '').replace('-', '')}.json"
    write(report, path)
    return report, path


def write(report: dict, path: Path) -> None:
    """Único ponto de saída do relatório: mascara CPF e salários no próprio dicionário antes de gravar."""
    redact.report_in_place(report, redact.current_salaries_or_none())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def print_report(report: dict) -> None:
    for result in report["items"]:
        label = f"{result['id']} ({result['incident']})" if result["incident"] else result["id"]
        print(f"{result['status'].upper():5} {label}")
        for reason in result["reasons"]:
            print(f"      motivo: {reason}")
    s = report["summary"]
    print(f"\nsuíte: {s['total']} itens, {s['pass']} pass, {s['fail']} fail, {s['error']} error")


def print_footer(report: dict, path: Path) -> None:
    """Fim da saída da suíte e do gate: o que foi mascarado e onde está o relatório."""
    masked = report.get("redaction", {})
    if masked.get("cpf") or masked.get("salaries"):
        print(f"dado pessoal mascarado no relatório e nesta saída: {masked['cpf']} CPF(s), "
              f"{masked['salaries']} salário(s)")
    print(f"relatório: {path}")
    print(f"antes da próxima execução: {FRESH_START}")
