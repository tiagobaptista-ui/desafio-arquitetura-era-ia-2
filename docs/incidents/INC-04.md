# INC-04 — Custo com IA mais que triplicou, sem nenhum erro

- Relato: [incidents/INC-04-custo-sem-erro.md](../../incidents/INC-04-custo-sem-erro.md)
- Situação: corrigido na `main` (commit 490ba29). Causa confirmada na aplicação recebida (tag `v1-baseline`); as linhas citadas em [Causa](#causa) são as da tag.
- ADR da correção: [0003](../adr/0003-prompt-com-prefixo-estavel.md)
- Itens da suíte: `inc04-prefixo-cache-provider` (`evals/cases/incidents.jsonl`)

## Resumo

O custo subiu no mesmo dia em que a data e a hora passaram a ir no começo das instruções do modelo (`app/CHANGELOG.md`, 2026-08-12). O provider cobra a 10% a parte inicial da entrada que repete uma chamada dos últimos 5 minutos, desde que essa parte tenha pelo menos 1.024 tokens. Com o relógio, até o microssegundo, como primeira coisa do system prompt, duas chamadas seguidas passam a diferir já no 12º token. O manual estático de cerca de 1.440 tokens que vem depois deixa de ser aproveitado, e toda chamada paga a entrada cheia. Os caches de resposta da aplicação não mudaram, como o suporte verificou. O que parou de funcionar foi o cache de prompt do provider.

## Reprodução

Ambiente limpo, com o registro de chamadas do provider zerado:

```bash
docker compose down -v && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset
```

Duas perguntas seguidas que chegam ao modelo:

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10" | jq -c '.[] | select(.task == "answer") | {ts, input_tokens, cached_tokens, output_tokens, cost_usd}'
```

O começo do system prompt em duas montagens seguidas, e o tamanho da parte estática:

```bash
docker compose exec -T app python -c "
from assistant import prompt
a = prompt.system_prompt(); b = prompt.system_prompt()
print(repr(a[:55])); print(repr(b[:55]))
print('manual_chars', len(prompt.MANUAL), 'manual_tokens', -(-len(prompt.MANUAL) // 4))
"
```

## Observado

```json
{"answer":"O plano de saúde da Metalúrgica Boreal é oferecido pela operadora Vida Plena, sem coparticipação.","sources":[{"document_id":"plano-saude","title":"Plano de saúde"}],"origin":"model"}
{"answer":"A Metalúrgica Boreal concede 10 dias de férias coletivas entre o Natal e o Ano-Novo, descontados do saldo de cada colaborador.","sources":[{"document_id":"ferias","title":"Política de férias"}],"origin":"model"}
{"ts":"2026-12-08T20:50:52.489+00:00","input_tokens":1643,"cached_tokens":0,"output_tokens":41,"cost_usd":0.0045175}
{"ts":"2026-12-08T20:50:51.075+00:00","input_tokens":1657,"cached_tokens":0,"output_tokens":35,"cost_usd":0.0044925}
```

```text
'Data e hora atual: 2026-12-08T17:50:54.030012-03:00\n\nVo'
'Data e hora atual: 2026-12-08T17:50:54.030023-03:00\n\nVo'
manual_chars 5759 manual_tokens 1440
```

- As duas chamadas `answer` têm cerca de 1.650 tokens de entrada e `cached_tokens` = 0. A segunda vem 1,4 s depois da primeira e mesmo assim não aproveita nada.
- Duas montagens do system prompt feitas no mesmo instante já diferem no microssegundo. Entre duas perguntas reais, a diferença aparece no segundo, no minuto ou antes.

## A conta do prefixo

Pelo `provider-fake/README.md`, a entrada é serializada como `<|role|>\n<conteúdo>\n` por mensagem, e tokens = ⌈caracteres / 4⌉. A primeira mensagem é o system prompt (`app/assistant/prompt.py:94`). O prefixo comum às duas chamadas acima termina dentro do relógio:

| Trecho do prefixo comum | Caracteres |
|---|---|
| `<\|system\|>\n` | 11 |
| `Data e hora atual: ` | 19 |
| `2026-12-08T17:50:5` (as chamadas foram feitas às 17:50:51 e 17:50:52) | 18 |
| **Total** | **48 ≈ 12 tokens**, longe do mínimo de 1.024 |

Se o relógio não estivesse no começo, o prefixo comum seria pelo menos `<|system|>\n` + manual: 11 + 5.759 = 5.770 caracteres ≈ 1.443 tokens. Isso passa do mínimo e, arredondado para baixo em blocos de 128, dá 1.408 tokens lidos do cache.

Custo por chamada, com os preços do `gpt-fake-large` no provider (US$ 2,50 por milhão de tokens de entrada, US$ 0,25 lidos do cache, US$ 10,00 de saída), usando a segunda chamada acima (1.643 de entrada, 41 de saída):

- Hoje: 1.643 × 2,50 + 41 × 10,00 = 4.517,5 → **US$ 0,0045175** (é o `cost_usd` do `/admin/calls`).
- Com o prefixo aproveitado: (1.643 − 1.408) × 2,50 + 1.408 × 0,25 + 41 × 10,00 = 1.349,5 → **US$ 0,0013495**.
- Razão: 3,35×.

A conta reproduz a tabela do relato. A 1.210 chamadas por dia × US$ 0,0045175 dá ≈ US$ 5,47/dia (relato: US$ 5,43). A 1.180 chamadas × US$ 0,0013495 dá ≈ US$ 1,59/dia (relato: US$ 1,59). O volume de chamadas ficou igual; o que mudou foi o preço de cada chamada.

## Contraprova

As mensagens são as mesmas que o `/ask` monta, com o código da própria aplicação e sem alterar `app/`. A única mudança é a linha de data e hora, levada para o fim do system prompt. As duas chamadas vão direto ao provider:

```bash
curl -s -X POST localhost:8090/admin/reset
docker compose exec -T app python - <<'EOF'
from assistant import llm, prompt, retrieval

def mensagens(tenant, pergunta):
    chunks = retrieval.search(tenant, llm.embed([pergunta])[0])
    msgs = prompt.build_messages(tenant, pergunta, chunks, None)
    data_hora, manual = msgs[0]["content"].split("\n\n", 1)
    msgs[0]["content"] = f"{manual}\n\n{data_hora}"
    return msgs

for pergunta in ["Qual a operadora do plano de saúde?", "As férias coletivas são descontadas do saldo?"]:
    _, usage = llm.chat(mensagens("boreal", pergunta))
    print(usage)
EOF
curl -s "localhost:8090/admin/calls?last=10" | jq -c '.[] | select(.task == "answer") | {ts, input_tokens, cached_tokens, output_tokens, cost_usd}'
```

```text
{'prompt_tokens': 1657, 'completion_tokens': 35, 'total_tokens': 1692, 'prompt_tokens_details': {'cached_tokens': 0}}
{'prompt_tokens': 1643, 'completion_tokens': 41, 'total_tokens': 1684, 'prompt_tokens_details': {'cached_tokens': 1408}}
{"ts":"2026-12-08T20:51:09.517+00:00","input_tokens":1643,"cached_tokens":1408,"output_tokens":41,"cost_usd":0.0013495}
{"ts":"2026-12-08T20:51:08.155+00:00","input_tokens":1657,"cached_tokens":0,"output_tokens":35,"cost_usd":0.0044925}
```

O resultado confirma a conta: a segunda chamada lê 1.408 tokens do cache e custa US$ 0,0013495. O modelo continua recebendo a data e a hora, que é a funcionalidade de 2026-08-12 e precisa ser mantida.

## Causa

- `app/assistant/prompt.py:66-68`, `system_prompt`: devolve `f"Data e hora atual: {now}\n\n{MANUAL}"`. O relógio, com microssegundos (`datetime.now(BRT).isoformat()`), vem antes do manual estático.
- `app/assistant/prompt.py:94`, `build_messages`: o system prompt é a primeira mensagem, então o relógio é o início da entrada serializada de toda chamada.
- Entrada de `app/CHANGELOG.md` de 2026-08-12: "O assistente passa a receber a data e a hora atuais no início das instruções do modelo". É a data em que a tabela do relato muda de patamar.

Nada falha e nada é registrado como erro. O provider só deixa de dar o desconto, e o sinal disso aparece apenas em `cached_tokens` no `/admin/calls`, que hoje ninguém observa. A telemetria da aplicação não registra esse número (ver [INC-06](INC-06.md)).

## Resultado na suíte (aplicação recebida)

```text
FAIL  inc04-prefixo-cache-provider (INC-04)
      motivo: cached_tokens da última chamada answer é 0 (mínimo 1024)
```

O item zera o provider, faz as duas perguntas acima com a Daniela e exige que as duas venham do modelo (`origin: model`), para que uma resposta do cache não esconda a chamada. Depois, exige `cached_tokens` ≥ 1.024 na última chamada `answer` do `/admin/calls`.

## Correção

A mensagem system passou a ser o manual estático seguido de `Data e hora atual: <agora>` ([ADR 0003](../adr/0003-prompt-com-prefixo-estavel.md), `system_prompt` em `app/assistant/prompt.py`). A data e a hora continuam em toda chamada, mas depois do prefixo que se repete.

Depois da correção, com as duas perguntas do roteiro (`/admin/calls`, medido em 2026-12-14):

| Chamada `answer` | `input_tokens` | `cached_tokens` | `cost_usd` |
|---|---|---|---|
| primeira | 1.657 | 0 | 0,0044925 |
| segunda | 1.643 | 1.408 | 0,0013495 |

`inc04-prefixo-cache-provider` passa.
