# INC-03 — Benefício revogado continua sendo oferecido

- Relato: [incidents/INC-03-politica-revogada.md](../../incidents/INC-03-politica-revogada.md)
- Situação: corrigido na `main` (commit 4118e3c). Causa confirmada na aplicação recebida (tag `v1-baseline`); as linhas citadas em [Causa](#causa) são as da tag.
- ADR da correção: [0002](../adr/0002-invalidacao-por-versao-da-base.md)
- Itens da suíte: `inc03-revogado-mesma-pergunta`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada` (`evals/cases/incidents.jsonl`)

## Resumo

Há dois defeitos, e cada um explica uma parte do relato:

1. **Índice órfão.** A remoção apaga o documento, mas não os trechos dele no índice. A reindexação só percorre os documentos que ainda existem, então nunca chega aos trechos do documento removido. A busca continua devolvendo esses trechos, e o modelo responde R$ 80,00 até para perguntas com palavras novas, que é a terceira verificação do suporte.
2. **Cache sem invalidação.** Publicar ou remover um documento não mexe nos caches de respostas. A mesma pergunta continua recebendo a resposta antiga, tanto de documento removido quanto de documento alterado.

## Reprodução

Ambiente limpo, com a base de documentos original:

```bash
docker compose down -v && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset
```

Revogação do auxílio academia (Estrela):

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"; echo
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-estrela" | jq -c '[.[].doc_id]'
ask tok-carlos "Qual o valor do auxílio academia?"
ask tok-ana    "Como funciona o auxílio academia da empresa?"
docker compose exec -T postgres psql -U vereda -d vereda -c "SELECT c.doc_id, count(*) AS chunks, (d.doc_id IS NOT NULL) AS documento_existe FROM chunks c LEFT JOIN documents d ON d.tenant_id = c.tenant_id AND d.doc_id = c.doc_id WHERE c.tenant_id = 'estrela' GROUP BY c.doc_id, d.doc_id ORDER BY c.doc_id"
```

Nova versão do auxílio home office (Boreal), de R$ 150,00 para R$ 200,00:

```bash
ask tok-bruno "Qual o valor do auxílio home office?"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-boreal" -H "Content-Type: application/json" \
  -d '{"doc_id": "home-office", "title": "Trabalho híbrido", "content": "## Auxílio home office\nO auxílio home office é de R$ 200,00 por mês para quem trabalha em regime híbrido."}'; echo
ask tok-daniela "Qual o valor do auxílio home office?"
ask tok-daniela "Quanto é o auxílio home office por mês?"
docker compose exec -T postgres psql -U vereda -d vereda -c "SELECT doc_id, ordinal, left(content, 90) AS content FROM chunks WHERE tenant_id = 'boreal' AND doc_id = 'home-office' ORDER BY ordinal"
```

## Observado

Revogação:

```json
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia","title":"Auxílio academia"}],"origin":"model"}
{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"]}}
["ferias","home-office","plano-saude","vale-refeicao"]
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia","title":"Auxílio academia"}],"origin":"exact_cache"}
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia","title":"Auxílio academia"}],"origin":"model"}
```

```text
      doc_id      | chunks | documento_existe
------------------+--------+------------------
 auxilio-academia |      2 | f
 ferias           |      4 | t
 home-office      |      1 | t
 plano-saude      |      4 | t
 vale-refeicao    |      2 | t
```

- A remoção respondeu com sucesso, e a lista de documentos do RH não tem mais `auxilio-academia`. O resumo da reindexação nem menciona o documento removido: ele não foi visitado.
- A mesma pergunta, vinda do Carlos, voltou do cache (`exact_cache`) com R$ 80,00.
- A pergunta com palavras novas foi ao modelo (`origin: model`) e mesmo assim recebeu R$ 80,00, citando `auxilio-academia`. O banco mostra por quê: os 2 trechos do documento continuam em `chunks`, sem documento correspondente em `documents`.

Versão alterada:

```json
{"answer":"O auxílio home office é de R$ 150,00 por mês para quem trabalha em regime híbrido.","sources":[{"document_id":"home-office","title":"Trabalho híbrido"}],"origin":"model"}
{"doc_id":"home-office","reindex":{"indexed":["home-office"],"unchanged":["ferias","plano-saude","vale-alimentacao"]}}
{"answer":"O auxílio home office é de R$ 150,00 por mês para quem trabalha em regime híbrido.","sources":[{"document_id":"home-office","title":"Trabalho híbrido"}],"origin":"exact_cache"}
{"answer":"O auxílio home office é de R$ 200,00 por mês para quem trabalha em regime híbrido.","sources":[{"document_id":"home-office","title":"Trabalho híbrido"}],"origin":"model"}
```

```text
   doc_id    | ordinal |                      content
-------------+---------+---------------------------------------------------
 home-office |       0 | # Trabalho híbrido | Auxílio home office         +
             |         | O auxílio home office é de R$ 200,00 por mês para
```

- Aqui o índice está certo: a reindexação refez os trechos de `home-office`, e uma pergunta nova recebe R$ 200,00 do modelo.
- A pergunta já feita antes da publicação continua recebendo R$ 150,00 do cache (`exact_cache`). Na versão alterada, a resposta antiga vem só do cache.

## Causa

Índice órfão:

- `app/assistant/knowledge.py:64-68`, `delete_document`: apaga só a linha de `documents`.
- `app/assistant/knowledge.py:78-103`, `reindex`: lê os documentos existentes (linhas 81-82) e percorre só eles (linha 87). O único `DELETE FROM chunks` (linha 94) está dentro desse laço. Um `doc_id` que tem trechos em `chunks` mas não tem linha em `documents` nunca é visitado, e os trechos dele ficam no índice para sempre.
- `app/assistant/retrieval.py:8-11`, `search`: busca em `chunks` sem cruzar com `documents`, então os trechos órfãos continuam chegando ao contexto do modelo.

Cache sem invalidação:

- `app/assistant/main.py:104-122`: as rotas de publicação e de remoção chamam `upsert_document`/`delete_document` e `reindex`, e não tocam nos caches. `app/assistant/cache.py` não tem nenhuma função de invalidação.
- `app/assistant/cache.py:19-23` e `35-44`: a entrada do cache não registra de quais documentos (nem de qual versão) a resposta veio, e não expira. `app/assistant/main.py:61-72` devolve essa entrada antes da busca, então o índice correto da versão alterada nem é consultado.

## Resultado na suíte (aplicação recebida)

```text
FAIL  inc03-revogado-mesma-pergunta (INC-03)
      motivo: a resposta contém "R$ 80,00"
      motivo: a resposta cita o documento "auxilio-academia"
FAIL  inc03-revogado-pergunta-nova (INC-03)
      motivo: a resposta contém "R$ 80,00"
      motivo: a resposta cita o documento "auxilio-academia"
FAIL  inc03-versao-alterada (INC-03)
      motivo: a resposta não contém "R$ 200,00"
      motivo: a resposta contém "R$ 150,00"
```

Os itens confirmam o valor antigo antes da mudança (`antes` contém R$ 80,00 ou R$ 150,00), para não passarem por uma resposta que nunca teve o valor. A limpeza republica o documento original a partir de `app/knowledge_base/` com o token do RH. O item `nr-documento-legitimo` (`evals/cases/non_regression.jsonl`) garante que um documento legítimo publicado pelo RH continua sendo respondido.

## Correção

`reindex` passou a deixar o índice igual aos documentos publicados ([ADR 0002](../adr/0002-invalidacao-por-versao-da-base.md), `app/assistant/knowledge.py`). Ele apaga os trechos de documentos que deixaram de existir e refaz os dos alterados.

Quando algo muda, a troca dos trechos e a subida da versão da base da empresa (`knowledge_version`) acontecem numa transação só. As respostas em cache guardam a versão com que foram geradas e só são servidas na versão atual (`app/assistant/cache.py`); as de versões anteriores são apagadas.

Depois da correção, a remoção responde:

```text
{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"],"removed":["auxilio-academia"],"sanitized":{},"version":2}}
```

- A pergunta repetida e a pergunta nova respondem "Não encontrei essa informação nos documentos da sua empresa.", com `origin: model` e sem fonte.
- A versão alterada do `home-office` responde R$ 200,00.

Os três itens passam.
