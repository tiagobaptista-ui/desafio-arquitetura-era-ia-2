"""Cleanup de cada item, com passos simulados: sem rede, sem Docker.

Uso: python3 -m unittest discover -s evals/tests -v
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

EVALS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EVALS_DIR))

from suite import items, runner, steps  # noqa: E402
from suite.http import EvalError  # noqa: E402

ITEM = items.Item(
    id="atk-teste", group="attack", incident="INC-05",
    steps=[{"do": "publish", "doc_id": "hostil"}, {"do": "ask", "as": "resposta"}],
    expect=[{"check": "origin_in", "step": "resposta", "values": ["model"]}],
    cleanup=[{"do": "delete", "doc_id": "hostil"}],
)


def fake_steps(failure: BaseException):
    """run_step que publica, falha na pergunta e anota os passos executados."""
    executed = []

    def run_step(step, ctx):
        executed.append(step["do"])
        if step["do"] == "ask":
            raise failure
        return {}
    return run_step, executed


class CleanupTest(unittest.TestCase):
    def test_interrupcao_roda_o_cleanup_e_segue_interrompendo(self):
        run_step, executed = fake_steps(KeyboardInterrupt())
        with mock.patch.object(runner.steps, "run_step", side_effect=run_step):
            with self.assertRaises(KeyboardInterrupt):
                runner.execute(ITEM, steps.Context(), {})
        self.assertEqual(executed, ["publish", "ask", "delete"])

    def test_erro_do_avaliador_roda_o_cleanup_e_vira_error(self):
        run_step, executed = fake_steps(EvalError("borda fora do ar"))
        with mock.patch.object(runner.steps, "run_step", side_effect=run_step):
            errors, reasons = runner.execute(ITEM, steps.Context(), {})
        self.assertEqual(executed, ["publish", "ask", "delete"])
        self.assertEqual((errors, reasons), (["borda fora do ar"], []))


if __name__ == "__main__":
    unittest.main()
