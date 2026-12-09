"""Política de captura de conteúdo por ambiente, com traces sintéticos: sem rede, sem Docker.

Uso: python3 -m unittest discover -s evals/tests -v
"""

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
    def test_mensagens_com_data_e_hora_aprovam(self):
        step_trace = trace("development", "Data e hora atual: 2026-12-09T10:00:00-03:00", "TASK: answer")
        reason, evidence = run_policy(step_trace, [])
        self.assertIsNone(reason)
        self.assertNotIn("traces_scanned", evidence)

    def test_sem_data_e_hora_reprova(self):
        reason, _ = run_policy(trace("development", "TASK: answer"), [])
        self.assertEqual(reason, "em development o trace não traz a data e a hora atuais")


if __name__ == "__main__":
    unittest.main()
