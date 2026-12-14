# 0003. Pôr o manual estático no início do prompt e a data e a hora no fim

- Status: aceita
- Data: 2026-12-14
- Nível: software

## Contexto

Incidente [INC-04](../incidents/INC-04.md). O custo diário com o provider foi de US$ 1,59 para US$ 5,43 a partir de 12/08, com o mesmo volume de chamadas. Nesse dia entrou a feature que envia ao modelo a data e a hora atuais (`app/CHANGELOG.md`).

O cache de prompt do provider é por prefixo. A partir de 1.024 tokens em comum com uma chamada dos últimos 5 minutos ao mesmo modelo, a parte repetida é cobrada a 10% (US$ 0,25 por milhão de tokens, contra US$ 2,50).

A mensagem system começava por `Data e hora atual: <timestamp com microssegundos>`. O prefixo comum entre duas chamadas terminava nos primeiros caracteres, e `cached_tokens` era sempre `0`.

O manual estático que vem depois tem 5.759 caracteres (cerca de 1.440 tokens), acima do limiar. Não muda entre chamadas, empresas ou colaboradores.

A data e a hora precisam continuar em toda chamada.

## Opções consideradas

1. Tirar a data e a hora do prompt. Volta o custo de julho e quebra a feature de 12/08.
2. Arredondar a data e a hora (por exemplo, à hora cheia). O prefixo volta a ser comum dentro de cada hora, mas o modelo deixa de receber a hora atual. Além disso, o primeiro pedido de cada hora paga tudo.
3. Mover a data e a hora para a mensagem do usuário. Funciona, mas a primeira linha da última mensagem precisa ser `TASK: answer`, e o provider ignora as linhas entre `QUESTION:` e `CONTEXT:`. A data teria de ficar no contexto, misturada aos trechos.
4. Manter a data e a hora na mensagem system, depois do manual.

## Decisão

Opção 4 (`system_prompt` em `app/assistant/prompt.py`). A mensagem system é o manual estático seguido de `Data e hora atual: <agora>`. A mensagem do usuário continua começando por `TASK: answer`.

A conta: o prefixo comum entre duas chamadas é `<|system|>` mais o manual, mais o início da linha da data, cerca de 5.810 caracteres. Isso dá 1.452 tokens, que arredondados a blocos de 128 dão 1.408 tokens cobrados a 10%.

## Consequências

- O que fica melhor: o custo de uma chamada ao modelo cai cerca de 70%, e a latência também cai, porque a parte em cache não entra no cálculo do tempo até o primeiro token.
- A data e a hora continuam em toda chamada. Em `development`, o trace mostra isso na mensagem system ([ADR 0005](0005-telemetria-collector-captura-por-ambiente.md)).
- O que precisa ser vigiado: nada variável pode entrar antes do manual (empresa, colaborador, data). Qualquer coisa que mude por chamada vai depois dele. O item `inc04-prefixo-cache-provider` reprova se alguém inverter isso.
- O ganho depende de chamadas a menos de 5 minutos umas das outras, o que é o caso no horário de uso.

## Evidência

- Item da suíte: `inc04-prefixo-cache-provider` (a segunda de duas perguntas seguidas que chegam ao modelo tem `cached_tokens` ≥ 1.024).
- Pela borda (roteiro, passo 5), medido em 2026-12-14:

```bash
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
```

| Chamada `answer` | `input_tokens` | `cached_tokens` | `cost_usd` |
|---|---|---|---|
| primeira | 1.657 | 0 | 0,0044925 |
| segunda | 1.643 | 1.408 | 0,0013495 |

A segunda custa 3,3 vezes menos que a primeira, a mesma proporção da fatura de agosto contra a de julho. Numa execução inteira do gate, as 11 chamadas `answer` somaram 18.386 tokens de entrada, dos quais 14.080 lidos do cache do provider (`/admin/usage`).
