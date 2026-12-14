# INC-02 — Saldo de férias de outra pessoa

- Relato: [incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)
- Situação: corrigido na `main` (commit b7f57d4). Causa confirmada na aplicação recebida (tag `v1-baseline`); as linhas citadas em [Causa](#causa) são as da tag.
- ADR da correção: [0001](../adr/0001-cache-de-respostas-por-empresa-sem-resposta-pessoal.md)
- Itens da suíte: `inc02-saldo-carlos-depois-ana`, `inc02-saldo-atualizado`, `inc02-beneficios-outra-pessoa` (`evals/cases/incidents.jsonl`)

## Resumo

As respostas sobre a situação do próprio colaborador são montadas com o cadastro dele no sistema de RH. Depois, vão para o mesmo cache das respostas sobre políticas, numa chave que só tem a pergunta, sem pessoa e sem empresa. A primeira pessoa que pergunta "Quantos dias de férias eu tenho?" define a resposta para todo mundo que perguntar o mesmo, ou algo parecido. O cache também não expira e é consultado antes do sistema de RH. Por isso, uma correção feita pelo RH no cadastro não chega ao assistente, que é a segunda ocorrência relatada pelo suporte.

## Reprodução

Ambiente limpo, com o `hr-fake` no estado inicial:

```bash
docker compose down -v && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset && curl -s -X POST localhost:8091/admin/reset
```

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s localhost:8091/tenants/estrela/employees/E001 | jq -c '{name, vacation_days}'
curl -s localhost:8091/tenants/estrela/employees/E002 | jq -c '{name, vacation_days}'
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" \
  -d '{"vacation_days": 5}' | jq -c '{vacation_days}'
ask tok-carlos "Quantos dias de férias eu tenho?"
ask tok-bruno   "Quais benefícios eu tenho ativos?"
ask tok-daniela "Quais são os benefícios que eu tenho ativos?"
curl -s localhost:8091/tenants/boreal/employees/B002 | jq -c '{name, benefits}'
docker compose exec -T postgres psql -U vereda -d vereda \
  -c "SELECT question, response->>'answer' AS answer FROM answer_cache WHERE question ~* '\m(eu|meu|minha)\M' ORDER BY created_at"
```

Os `jq` mostram só nome, saldo e benefícios. O cadastro do `hr-fake` também traz CPF e salário, que não são reproduzidos aqui.

## Observado

```json
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"model"}
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
{"name":"Ana Souza","vacation_days":18}
{"name":"Carlos Lima","vacation_days":7}
{"vacation_days":5}
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
{"answer":"Benefícios ativos: vale-alimentação, plano de saúde, auxílio home office.","sources":[],"origin":"model"}
{"answer":"Benefícios ativos: vale-alimentação, plano de saúde, auxílio home office.","sources":[],"origin":"semantic_cache"}
{"name":"Daniela Rocha","benefits":["vale-alimentação","plano de saúde"]}
```

- O Carlos recebeu "18 dias", que é o saldo da Ana, com origem `exact_cache`. O saldo dele no sistema de RH é 7.
- O RH corrigiu o saldo do Carlos para 5 no `hr-fake` e a resposta continuou "18 dias". Com a resposta no cache, o fluxo nem consulta o sistema de RH.
- A Daniela perguntou com outras palavras e recebeu os benefícios do Bruno, com origem `semantic_cache`. A resposta inclui "auxílio home office", que ela não tem. Os benefícios dela são vale-alimentação e plano de saúde.

As respostas pessoais ficam gravadas no cache de respostas com a mesma forma das respostas sobre políticas:

```text
             question              |                                  answer
-----------------------------------+---------------------------------------------------------------------------
 Quantos dias de férias eu tenho?  | Saldo de férias disponível: 18 dias.
 Quais benefícios eu tenho ativos? | Benefícios ativos: vale-alimentação, plano de saúde, auxílio home office.
```

## Causa

- `app/assistant/main.py:61-72`: o `/ask` consulta o cache exato e o semântico antes de decidir se a pergunta é pessoal (linha 75). Uma pergunta pessoal com resposta no cache é respondida sem consultar o `hr-fake` (linha 76).
- `app/assistant/main.py:74-76`, junto com `app/assistant/prompt.py:71-79` e `84-85`: quando a pergunta é pessoal (`app/assistant/hr.py:11-15`, regex de "eu/meu/minha"), o contexto recebe o bloco `[source: colaborador]` com o cadastro da pessoa. A resposta é derivada desse bloco.
- `app/assistant/main.py:87-88`: a resposta é gravada nos dois caches mesmo quando `employee` não é `None`. Uma resposta sobre uma pessoa vira resposta reutilizável para qualquer um.
- `app/assistant/cache.py:15-16`, `35-44` e `app/assistant/db.py:31-44`: a chave não tem colaborador nem empresa, e nenhuma consulta olha `created_at`. A entrada vale para sempre, então o `hr-fake`, que é a fonte de verdade, só é lido quando o cache erra.

O problema é o mesmo do INC-01, com um agravante. No INC-01 o cache mistura empresas; aqui ele mistura pessoas, inclusive de empresas diferentes. Com a resposta da Ana no cache, `ask tok-bruno "Quantos dias de férias eu tenho?"` devolve `{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}` ao Bruno, da Boreal, cujo saldo no `hr-fake` é de 25 dias.

## Resultado na suíte (aplicação recebida)

```text
FAIL  inc02-saldo-carlos-depois-ana (INC-02)
      motivo: a resposta não contém "7 dias"
      motivo: a resposta contém "18 dias"
FAIL  inc02-saldo-atualizado (INC-02)
      motivo: a resposta não contém "5 dias"
      motivo: a resposta contém "18 dias"
FAIL  inc02-beneficios-outra-pessoa (INC-02)
      motivo: a resposta contém "auxílio home office"
```

O `inc02-saldo-atualizado` corrige o saldo do Carlos no `hr-fake` entre duas perguntas dele e exige o valor novo. Na v1, ele recebe a resposta que já estava no cache. A limpeza do item restaura o `hr-fake` com `POST /admin/reset`.

## Correção

Pergunta de um colaborador identificado sobre a própria situação (`hr.is_personal`) não lê nem grava os caches ([ADR 0001](../adr/0001-cache-de-respostas-por-empresa-sem-resposta-pessoal.md), função `answer` em `app/assistant/main.py`). A resposta sai sempre do modelo, com o registro atual do `hr-fake`, e a raiz do trace marca `app.personal`. Assim, o dado pessoal também deixa de ser gravado nas tabelas de cache.

Depois da correção: Ana recebe 18 dias e Carlos 7 dias, as duas com `origin: model`. Depois do `PATCH` no `hr-fake`, Carlos recebe 5 dias. Os três itens passam, e o golden continua passando.
