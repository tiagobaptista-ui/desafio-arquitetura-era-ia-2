"""Política de captura de conteúdo por ambiente e spans por etapa, com traces sintéticos: sem rede, sem Docker.

Uso: python3 -m unittest discover -s evals/tests -v
"""

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

EVALS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EVALS_DIR))

from suite import traces  # noqa: E402

QUESTION = "Qual o prazo para pedir reembolso de consulta fora da rede credenciada?"
ANSWER = "O pedido de reembolso deve ser feito em até 30 dias."
RECORD = {"question": QUESTION, "answer": ANSWER}
CHECK = {"check": "jaeger_content_policy", "step": "pergunta"}


def trace(environment, *tag_values):
    tags = [{"key": f"app.attr{n}", "value": value} for n, value in enumerate(tag_values)]
    return {
        "spans": [{"operationName": "ask", "references": [], "processID": "p1", "tags": tags}],
        "processes": {"p1": {"tags": [{"key": "deployment.environment.name", "value": environment}]}},
    }


def with_chat_span(step_trace, **tags):
    """Acrescenta ao trace um span de chat com os atributos dados (gen_ai.operation.name = chat)."""
    tags = {"gen_ai.operation.name": "chat", **tags}
    step_trace["spans"].append({"operationName": "chat gpt-fake-large", "references": [{"refType": "CHILD_OF"}],
                                "processID": "p1", "tags": [{"key": k, "value": v} for k, v in tags.items()]})
    return step_trace


def messages(system, user):
    return json.dumps([{"role": "system", "parts": [{"type": "text", "content": system}]},
                       {"role": "user", "parts": [{"type": "text", "content": user}]}], ensure_ascii=False)


def run_policy(step_trace, all_traces):
    ctx = mock.Mock(steps={"pergunta": RECORD})
    evidence = {}
    with mock.patch.object(traces, "trace_of_step", return_value=step_trace), \
            mock.patch.object(traces, "query", return_value=all_traces):
        reason = traces.jaeger_content_policy(CHECK, ctx, None, evidence)
    return reason, evidence


class ProductionTest(unittest.TestCase):
    def test_sem_conteudo_em_trace_nenhum_aprova(self):
        step_trace = trace("production", "estrela", "model")
        reason, evidence = run_policy(step_trace, [step_trace, trace("production", "boreal")])
        self.assertIsNone(reason)
        self.assertEqual(evidence["traces_scanned"], 2)

    def test_pergunta_em_outro_trace_reprova(self):
        step_trace = trace("production", "estrela", "model")
        other = trace("production", f"pergunta registrada: {QUESTION}")
        reason, _ = run_policy(step_trace, [step_trace, other])
        self.assertEqual(reason, "em production a API do Jaeger contém a pergunta")

    def test_mensagens_e_resposta_no_trace_da_pergunta_reprovam(self):
        step_trace = trace("production", f"TASK: answer\nQUESTION: {QUESTION}", ANSWER)
        reason, _ = run_policy(step_trace, [])
        self.assertEqual(reason, "em production a API do Jaeger contém a pergunta, a resposta, "
                                 "as mensagens enviadas ao modelo")


class DevelopmentTest(unittest.TestCase):
    def test_mensagens_system_e_user_com_data_e_hora_aprovam(self):
        step_trace = with_chat_span(trace("development"), **{"gen_ai.input.messages": messages(
            "Manual...\n\nData e hora atual: 2026-12-09T10:00:00-03:00", f"TASK: answer\nQUESTION: {QUESTION}")})
        reason, evidence = run_policy(step_trace, [])
        self.assertIsNone(reason)
        self.assertEqual(evidence["captured_roles"], ["system", "user"])
        self.assertNotIn("traces_scanned", evidence)

    def test_sem_data_e_hora_na_mensagem_system_reprova(self):
        step_trace = with_chat_span(trace("development", "2026-12-09T10:00:00-03:00"), **{
            "gen_ai.input.messages": messages("Manual...", "TASK: answer")})
        reason, _ = run_policy(step_trace, [])
        self.assertEqual(reason, "em development o span do modelo não traz a mensagem system com a data e a hora atuais")

    def test_conteudo_fora_do_span_do_modelo_reprova(self):
        step_trace = trace("development", "Data e hora atual: 2026-12-09T10:00:00-03:00", "TASK: answer")
        reason, _ = run_policy(step_trace, [])
        self.assertEqual(reason, "em development o span do modelo não traz a mensagem user enviada ao modelo, "
                                 "a mensagem system com a data e a hora atuais")


class StageSpansTest(unittest.TestCase):
    def run_check(self, step_trace):
        with mock.patch.object(traces, "trace_of_step", return_value=step_trace):
            return traces.jaeger_stage_spans({"step": "pergunta"}, mock.Mock(steps={"pergunta": {}}), None, {})

    def stages(self):
        step_trace = trace("production")
        step_trace["spans"][0]["tags"] = [{"key": "app.tenant_id", "value": "boreal"},
                                          {"key": "app.origin", "value": "model"}]
        for name in ("cache.exact", "retrieval.search"):
            step_trace["spans"].append({"operationName": name, "references": [{"refType": "CHILD_OF"}], "tags": []})
        return step_trace

    def test_atributos_genai_no_span_de_chat_aprovam(self):
        usage = {key: 1 for key in traces.GEN_AI_ATTRIBUTES}
        step_trace = with_chat_span(self.stages(), **{"gen_ai.request.model": "gpt-fake-large", **usage})
        self.assertIsNone(self.run_check(step_trace))

    def test_span_de_embeddings_nao_conta_como_span_do_modelo(self):
        step_trace = self.stages()
        step_trace["spans"].append({"operationName": "embeddings text-embedding-fake", "references": [{}],
                                    "tags": [{"key": "gen_ai.operation.name", "value": "embeddings"}]})
        self.assertEqual(self.run_check(step_trace),
                         "sem span da chamada ao modelo (gen_ai.operation.name = chat)")


if __name__ == "__main__":
    unittest.main()
