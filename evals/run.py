#!/usr/bin/env python3
"""Roda a suíte de avaliação pela borda e grava um relatório JSON por execução.

Uso: python3 evals/run.py [--only ID[,ID...]] [--group golden|non_regression|incident|attack] [--out ARQUIVO]
Pressupõe o ambiente recém-subido: docker compose down -v && docker compose up -d --build --wait
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from suite import items, runner  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Suíte de avaliação do assistente Vereda RH")
    parser.add_argument("--only", help="ids separados por vírgula")
    parser.add_argument("--group", choices=runner.GROUPS)
    parser.add_argument("--out", help="caminho do relatório (padrão: evals/reports/run-<UTC>.json)")
    args = parser.parse_args()
    only = set(args.only.split(",")) if args.only else None
    try:
        report, path = runner.run(only=only, group=args.group, out=args.out)
    except items.DefinitionError as exc:
        print(f"definição de item inválida: {exc}", file=sys.stderr)
        return 2
    runner.print_report(report)
    runner.print_footer(report, path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
