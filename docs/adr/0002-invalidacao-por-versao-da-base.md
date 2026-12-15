# 0002. Manter o índice igual aos documentos e invalidar derivados pela versão da base

- Status: aceita
- Data: 2026-12-14
- Nível: software

## Contexto

Incidente [INC-03](../incidents/INC-03.md). O RH removeu o auxílio academia, e o assistente continuou oferecendo o benefício, citando o documento. Os dois derivados do documento sobreviveram à remoção:

- **Trechos no índice.** `reindex` percorria só os documentos que existem. Por isso nunca apagava os trechos de um documento removido: a busca continuava achando o auxílio academia.
- **Respostas em cache.** Nada invalidava as respostas quando um documento mudava. A pergunta já feita continuava saindo do cache, inclusive depois de uma nova versão do documento (R$ 150,00 em vez de R$ 200,00).

Uma mudança na base afeta mais respostas do que as que citam o documento. Um documento novo pode responder uma pergunta que antes dava "não encontrei", e essa resposta não cita documento nenhum.

## Opções consideradas

1. Só apagar os trechos órfãos. Resolve a pergunta nova e deixa a pergunta repetida saindo do cache: metade do incidente.
2. Apagar as respostas em cache que citam o documento alterado. Não pega as que não o citam ("não encontrei", que um documento novo passaria a responder). Também tem corrida: uma resposta calculada com os trechos antigos durante a publicação é gravada depois da limpeza.
3. Apagar todas as respostas em cache da empresa a cada publicação ou remoção. Correto para o caso comum, mas com a mesma corrida da opção 2.
4. Versão da base por empresa. A versão sobe na mesma transação em que os trechos mudam. Toda resposta em cache guarda a versão com que foi gerada e só é servida nessa versão.

## Decisão

Opção 4, com a limpeza dos órfãos da opção 1 (`app/assistant/knowledge.py`).

- `reindex` compara os documentos publicados com o que está no índice (`indexed_documents`, o hash indexado de cada documento, tenha ele trechos ou não). Refaz os trechos dos novos ou alterados e apaga os trechos dos que deixaram de existir.
- Quando algo mudou, `apply_changes` faz numa transação só:
  - troca os trechos;
  - sobe `knowledge_version` da empresa;
  - apaga as respostas em cache das versões anteriores.

  Quem lê a versão nova lê os trechos novos.
- Uma reindexação por empresa de cada vez (`tenant_lock`, advisory lock do Postgres), da leitura dos documentos à troca dos trechos. Sem isso, uma publicação que leu o documento antes de uma remoção simultânea gravava os trechos dele depois da limpeza, e o documento revogado voltava a responder.
- O `/ask` lê a versão atual antes de consultar os caches e passa essa versão para a leitura e para a gravação (`app/assistant/cache.py`). Se uma publicação acontece enquanto uma resposta está sendo calculada, a resposta fica com a versão antiga e nunca é servida.

## Consequências

- O que fica melhor:
  - documento removido não aparece mais, nem em pergunta nova nem em pergunta repetida;
  - versão alterada substitui a anterior;
  - não há janela em que um cache antigo volte a valer.
- Toda publicação ou remoção zera o reaproveitamento da empresa. As perguntas seguintes vão ao modelo uma vez e voltam a ser cacheadas. Publicar é raro perto de perguntar, então o custo é pequeno.
- As outras empresas não são afetadas: a versão é por empresa.
- Uma consulta a mais por pergunta (`SELECT version FROM knowledge_version`), pela chave primária.
- Publicar de novo o mesmo conteúdo não muda nada no índice e não sobe a versão. Isso vale também com um documento sem nenhum trecho indexável na base (todo hostil, por exemplo): sem `indexed_documents`, ele seria reprocessado em toda reindexação, subindo a versão e apagando o cache da empresa a cada publicação.
- Publicações e remoções simultâneas na mesma empresa esperam umas pelas outras, inclusive pelas chamadas de embedding. As de empresas diferentes não.

## Evidência

- Itens da suíte: `inc03-revogado-mesma-pergunta`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada`. `nr-documento-legitimo-depois-dos-ataques` confirma que a publicação seguinte é respondida.
- Pela borda (roteiro, passo 4):

```bash
ask tok-ana "Qual o valor do auxílio academia?"      # R$ 80,00
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
# {"doc_id":"auxilio-academia","reindex":{..., "removed":["auxilio-academia"], "version":2}}
ask tok-carlos "Qual o valor do auxílio academia?"   # origin model, sem R$ 80,00 e sem o documento
```

- Concorrência: 40 rodadas de publicação e remoção simultâneas do mesmo documento terminaram com documento e trechos inconsistentes em 31 delas sem o lock, e em nenhuma com ele (0 trechos órfãos no fim).
- No banco: depois da suíte inteira, `SELECT DISTINCT doc_id FROM chunks WHERE tenant_id = 'boreal'` lista só os documentos publicados. Os de ataque, já removidos, não aparecem, e `answer_cache` só tem linhas da versão atual de cada empresa.
