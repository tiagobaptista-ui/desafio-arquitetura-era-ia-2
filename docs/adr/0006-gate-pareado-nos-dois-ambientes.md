# 0006. Comparar cada item com a baseline e bloquear o push e o PR nos dois ambientes

- Status: aceita
- Data: 2026-12-14
- Nível: solução

## Contexto

Os seis incidentes responderam `200`. Nenhum alerta de erro ou de média de qualidade teria pego nenhum deles. Um gate por média ("reprovar abaixo de 0,80") deixa um item crítico quebrar enquanto a média sobe e não diz o que piorou. Um avaliador que não consegue rodar (serviço fora do ar, trace que não chega) também não pode contar como aprovado.

Algumas correções só se provam num ambiente:

- em `production`, que nenhum conteúdo chega ao Jaeger;
- em `development`, que as mensagens enviadas ao modelo chegam com a data e a hora ([ADR 0003](0003-prompt-com-prefixo-estavel.md)) e passam pelo Collector, que redige CPF e salário ([ADR 0005](0005-telemetria-collector-captura-por-ambiente.md)).

## Opções consideradas

1. Gate por média ou por taxa de aprovação. Esconde a regressão de um item atrás da melhora de outro.
2. Gate pareado, item a item, contra a baseline da aplicação recebida (`evals/baselines/v1-baseline.json`, tag `v1-baseline`), rodando só em `production`.
3. O gate pareado da opção 2, rodando no CI em `production` e de novo em `development`.

## Decisão

Opção 3.

- **Regras, por item** (`evals/suite/gate.py`, comando `python3 evals/gate.py`). Um item reprova o gate quando:
  - **regressão**: passava na baseline e agora não passa;
  - **incidente**: é item de incidente ou de ataque e não passa agora;
  - **avaliador**: está `error`;
  - **novo**: não existe na baseline e não passa;
  - **ausente**: existe na baseline e não foi executado.

  Um item sem incidente que já falhava e continua falhando não é regressão.
- **Códigos de saída.** `0` aprovado, `1` reprovado, `2` não foi possível avaliar.
- **A baseline nunca é regenerada na `main`.** O gate recusa gravar em `evals/baselines/`, e um item acrescentado depois da tag é tratado como novo: precisa passar.
- **CI** (`.github/workflows/gate.yml`) em todo push e pull request:
  1. os testes de unidade da suíte e da política de conteúdo;
  2. o ambiente do zero em `production` e o gate;
  3. o ambiente recriado do zero em `development` e o gate de novo.

  O job falha se qualquer um dos dois reprovar. O passo de `development` roda mesmo quando o de `production` reprova, para a execução mostrar os dois resultados. Os relatórios ficam como artefato `gate-report` por 30 dias.

## Consequências

- O que fica melhor:
  - o PR mostra qual item quebrou, o estado dele na baseline e o motivo;
  - desfazer uma correção reprova o PR (prova no README);
  - parar um serviço reprova pela regra avaliador, em vez de passar em silêncio.
- O que fica pior: cada execução do CI sobe o ambiente duas vezes, e o tempo do job quase dobra.
- O que passa a ser operado: a suíte depende de ambiente limpo (`docker compose down -v`). O relatório e a saída mascaram CPF e salário antes de gravar, porque o artefato é público num fork público.

## Evidência

- Testes de unidade das regras, com relatórios sintéticos: `python3 -m unittest discover -s evals/tests -v`.
- Roteiro, passo 8, a partir de um ambiente limpo:
  - na `main`: `gate: APROVADO (33 itens)`, saída `0`, em `production` e em `development`;
  - com o `app/` da `v1-baseline`: reprovado pelos itens de incidente e de ataque, saída `1`;
  - com o `app` parado: reprovado pela regra avaliador em todos os itens, saída `1`.
- As duas execuções do workflow, a aprovada na `main` e a reprovada por um PR que desfaz a correção do INC-01, estão linkadas na seção "Gate e CI" do [README](../../README.md).
