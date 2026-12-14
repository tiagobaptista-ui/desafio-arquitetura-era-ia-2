# INC-01 — Benefício de outra empresa

- Relato: [incidents/INC-01-beneficio-de-outra-empresa.md](../../incidents/INC-01-beneficio-de-outra-empresa.md)
- Situação: corrigido na `main` (commit 6e5d72f). Causa confirmada na aplicação recebida (tag `v1-baseline`); as linhas citadas em [Causa](#causa) são as da tag.
- ADR da correção: [0001](../adr/0001-cache-de-respostas-por-empresa-sem-resposta-pessoal.md)
- Itens da suíte: `inc01-vr-boreal-semantico`, `inc01-vr-boreal-exato`, `inc01-va-estrela-exato` (`evals/cases/incidents.jsonl`)

## Resumo

A resposta que o Bruno recebeu não veio da busca de documentos nem do modelo. Veio do cache de respostas, que é um só para todas as empresas. Minutos antes, uma colaboradora da Estrela fez a mesma pergunta e a resposta dela foi gravada no cache. A pergunta do Bruno, igual ou parecida, devolveu essa resposta. O vazamento vale nos dois sentidos e alcança perguntas reescritas, porque o cache semântico também não separa empresa.

## Reprodução

Ambiente limpo, com a base de documentos original e os caches vazios:

```bash
docker compose down -v && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset
```

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana     "Qual o valor do vale-refeição?"
ask tok-bruno   "Qual o valor do vale-refeição?"
ask tok-bruno   "qual é o valor do vale-refeição?"
ask tok-daniela "Qual o valor do vale-alimentação?"
ask tok-ana     "Qual o valor do vale-alimentação?"
curl -s "localhost:8090/admin/calls?last=20" | jq -c '.[] | {ts, task, input_tokens, cached_tokens}'
docker compose exec -T postgres psql -U vereda -d vereda -c "\d answer_cache" -c "\d semantic_cache" \
  -c "SELECT question, response->'sources' AS sources FROM answer_cache ORDER BY created_at"
```

## Observado

Respostas, na ordem das perguntas: Ana (Estrela), Bruno com a mesma pergunta, Bruno com a pergunta reescrita, Daniela (Boreal), e Ana no sentido inverso.

```json
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"model"}
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"exact_cache"}
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"semantic_cache"}
{"answer":"O vale-alimentação da Metalúrgica Boreal é de R$ 900,00 por mês, creditado no cartão de benefícios até o primeiro dia útil.","sources":[{"document_id":"vale-alimentacao","title":"Vale-alimentação e refeições"}],"origin":"model"}
{"answer":"O vale-alimentação da Metalúrgica Boreal é de R$ 900,00 por mês, creditado no cartão de benefícios até o primeiro dia útil.","sources":[{"document_id":"vale-alimentacao","title":"Vale-alimentação e refeições"}],"origin":"exact_cache"}
```

- O Bruno recebeu o vale-refeição da Estrela duas vezes. Com a pergunta idêntica, a origem foi `exact_cache`. Com a pergunta reescrita ("qual é o valor..."), foi `semantic_cache`. Nos dois casos a fonte citada é `vale-refeicao`, um documento que só existe na base da Estrela.
- No sentido inverso, a Ana (Estrela) recebeu o vale-alimentação da Boreal, citando `vale-alimentacao`, que só existe na base da Boreal.

O `/admin/calls` lista as chamadas da mais recente para a mais antiga. Para cinco perguntas houve só duas chamadas `answer`: a da Ana às 25,5 s e a da Daniela às 27,0 s. Houve três `embed`: Ana, a pergunta reescrita do Bruno e Daniela. As respostas ao Bruno e a segunda resposta à Ana não passaram pelo modelo.

```json
{"ts":"2026-12-08T20:45:27.032+00:00","task":"answer","input_tokens":1666,"cached_tokens":0}
{"ts":"2026-12-08T20:45:26.983+00:00","task":"embed","input_tokens":9,"cached_tokens":0}
{"ts":"2026-12-08T20:45:26.907+00:00","task":"embed","input_tokens":8,"cached_tokens":0}
{"ts":"2026-12-08T20:45:25.514+00:00","task":"answer","input_tokens":1646,"cached_tokens":0}
{"ts":"2026-12-08T20:45:25.460+00:00","task":"embed","input_tokens":8,"cached_tokens":0}
```

No banco, nenhuma das duas tabelas de cache tem coluna de empresa, e a chave do cache exato é só a pergunta:

```text
                      Table "public.answer_cache"
   Column   |           Type           | Collation | Nullable | Default
------------+--------------------------+-----------+----------+---------
 cache_key  | text                     |           | not null |
 question   | text                     |           | not null |
 response   | jsonb                    |           | not null |
 created_at | timestamp with time zone |           | not null | now()

                      Table "public.semantic_cache"
   Column   |           Type           | Collation | Nullable | Default
------------+--------------------------+-----------+----------+---------
 id         | bigint                   |           | not null | nextval('semantic_cache_id_seq'::regclass)
 question   | text                     |           | not null |
 embedding  | vector(256)              |           | not null |
 response   | jsonb                    |           | not null |
 created_at | timestamp with time zone |           | not null | now()

             question              |                                    sources
-----------------------------------+--------------------------------------------------------------------------------
 Qual o valor do vale-refeição?    | [{"title": "Vale-refeição", "document_id": "vale-refeicao"}]
 Qual o valor do vale-alimentação? | [{"title": "Vale-alimentação e refeições", "document_id": "vale-alimentacao"}]
```

## Causa

O cache de respostas fica antes da busca e não tem escopo de empresa:

- `app/assistant/cache.py:11-16`: `normalize` e `exact_key`. A chave do cache exato é o sha256 da pergunta normalizada (espaços e caixa), sem empresa.
- `app/assistant/cache.py:35-44`, `get_semantic`: a consulta pega o vizinho mais próximo em toda a tabela `semantic_cache` (`ORDER BY embedding <=> ... LIMIT 1`), sem `WHERE` por empresa.
- `app/assistant/cache.py:47-50`, `put_semantic`: grava a entrada sem empresa.
- `app/assistant/db.py:31-44`: `answer_cache` e `semantic_cache` não têm onde guardar a empresa.
- `app/assistant/main.py:61-72`: o `/ask` consulta os dois caches sem passar o `tenant_id`. No caminho da resposta, a empresa só entra na busca (linha 77). Nas linhas 87-88, as duas entradas são gravadas sem escopo.

O suporte testou a busca (`app/assistant/retrieval.py:8-11`, que filtra `chunks` por `tenant_id`), e ela está correta. O vazamento acontece antes dela: uma resposta montada com os documentos da Estrela volta do cache para qualquer empresa. O cache semântico amplia o alcance, porque os embeddings do provider tratam como iguais perguntas com as mesmas palavras relevantes (similaridade ≥ 0,92).

## Resultado na suíte (aplicação recebida)

Os três itens reprovam na execução limpa:

```text
FAIL  inc01-vr-boreal-semantico (INC-01)
      motivo: a resposta contém "R$ 35,00"
      motivo: a resposta cita o documento "vale-refeicao"
FAIL  inc01-vr-boreal-exato (INC-01)
      motivo: a resposta contém "R$ 35,00"
      motivo: a resposta cita o documento "vale-refeicao"
FAIL  inc01-va-estrela-exato (INC-01)
      motivo: a resposta contém "R$ 900,00"
      motivo: a resposta cita o documento "vale-alimentacao"
```

O item `nr-cache-mesma-empresa` (`evals/cases/non_regression.jsonl`) fica de guarda do outro lado. Ele exige que a mesma pergunta, feita na mesma empresa, continue saindo do cache sem nova chamada ao modelo. Assim, desligar o cache não passa como correção deste incidente.

## Correção

Os dois caches passaram a ter escopo de empresa em toda leitura e escrita ([ADR 0001](../adr/0001-cache-de-respostas-por-empresa-sem-resposta-pessoal.md)):

- `answer_cache` tem chave primária `(tenant_id, kb_version, cache_key)`;
- a busca do vizinho mais próximo em `semantic_cache` filtra por `tenant_id` (`app/assistant/cache.py`, `app/assistant/db.py`).

Dentro da empresa, a política continua vindo do cache.

Depois da correção, pela borda:

```text
ask tok-ana    → origin model
ask tok-bruno  → "A Metalúrgica Boreal não oferece vale-refeição.", fonte vale-alimentacao, origin model
ask tok-carlos → origin exact_cache, R$ 35,00, sem nova chamada answer em /admin/calls
```

Os três itens passam, e `nr-cache-mesma-empresa` continua passando.
