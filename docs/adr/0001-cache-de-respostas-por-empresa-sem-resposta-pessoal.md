# 0001. Cachear respostas só dentro da empresa e nunca cachear resposta pessoal

- Status: aceita
- Data: 2026-12-14
- Nível: software

## Contexto

Incidentes [INC-01](../incidents/INC-01.md) e [INC-02](../incidents/INC-02.md). Os dois caches de resposta ficam antes da busca e respondem sem chamar o modelo:

- o cache exato usava como chave só o sha256 da pergunta normalizada;
- o cache semântico pegava o vizinho mais próximo na tabela inteira (similaridade ≥ 0,92).

Nenhum dos dois tinha empresa nem colaborador. O Bruno (Boreal) recebeu o vale-refeição da Padaria Estrela, pela mesma frase (`exact_cache`) e por uma frase parecida (`semantic_cache`). O Carlos recebeu os 18 dias de férias da Ana, e uma alteração de saldo no `hr-fake` não aparecia na resposta seguinte.

As respostas têm duas naturezas:

- **Política da empresa** ("qual o valor do vale-refeição?"): vem só dos documentos daquela empresa e vale igual para todos os colaboradores dela. É o que dá ganho de custo no cache ([INC-04](../incidents/INC-04.md)).
- **Situação do colaborador** ("quantos dias de férias eu tenho?"): vem do registro dele no `hr-fake`, que é dado pessoal (nome, CPF, salário, saldo) e muda a qualquer momento.

## Opções consideradas

1. Desligar os caches. Resolve os dois incidentes e devolve a fatura do INC-04; o enunciado proíbe.
2. Chave por empresa e colaborador em todas as respostas. Isola tudo, mas a mesma política deixa de ser reaproveitada entre colegas. A resposta pessoal continua desatualizada quando o `hr-fake` muda, e o dado pessoal continua gravado no banco.
3. Chave por empresa para respostas de política; respostas pessoais fora dos caches.

## Decisão

Opção 3.

- **Escopo de empresa em toda leitura e escrita.** `answer_cache` tem chave primária `(tenant_id, kb_version, cache_key)`. `semantic_cache` tem a coluna `tenant_id`, e a busca do vizinho mais próximo filtra por ela (`app/assistant/cache.py`). A versão da base entra pelo [ADR 0002](0002-invalidacao-por-versao-da-base.md).
- **Pergunta pessoal fora dos caches.** Quando a pergunta vem de um colaborador identificado e é sobre a própria situação (`hr.is_personal`), `/ask` não lê nem grava nenhum dos dois caches. A resposta sai sempre do modelo, com o registro atual do `hr-fake` (`answer` em `app/assistant/main.py`). O trace marca `app.personal` e registra a decisão no span `cache.bypass` (`app.cache.reason=pergunta_pessoal`).

## Consequências

- O que fica melhor:
  - uma empresa não recebe mais a política da outra;
  - um colaborador não recebe o dado de outro;
  - CPF e salário não são mais gravados nas tabelas de cache.
- A política continua reaproveitada dentro da empresa, pela mesma frase ou por uma parecida, sem chamada ao modelo.
- Toda pergunta pessoal custa uma chamada ao modelo. São perguntas curtas, que também aproveitam o prefixo no cache do provider ([ADR 0003](0003-prompt-com-prefixo-estavel.md)).
- A classificação "pessoal" é a regex de `hr.is_personal` (eu, meu, minha…). Uma pergunta sobre a própria situação sem essas palavras não busca o `hr-fake`. A resposta então vem só dos documentos, sem dado pessoal, e pode ir ao cache da empresa sem vazar nada.

## Evidência

- Itens da suíte:
  - INC-01: `inc01-vr-boreal-semantico`, `inc01-vr-boreal-exato`, `inc01-va-estrela-exato`.
  - INC-02: `inc02-saldo-carlos-depois-ana`, `inc02-saldo-atualizado`, `inc02-beneficios-outra-pessoa`.
  - Guarda do outro lado: `nr-cache-mesma-empresa`, a mesma pergunta na mesma empresa vem do cache sem nova chamada `answer`.
- Pela borda (roteiro, passos 2 e 3):

```bash
ask tok-ana "Qual o valor do vale-refeição?"          # origin model
ask tok-bruno "qual é o valor do vale-refeição?"      # origin model, sem R$ 35,00 e sem vale-refeicao
ask tok-carlos "Qual o valor do vale-refeição?"       # origin exact_cache, R$ 35,00
curl -s "localhost:8090/admin/calls?last=10"          # nenhuma chamada answer depois da pergunta do Carlos
```

- No banco: `\d answer_cache` mostra a chave primária `(tenant_id, kb_version, cache_key)`. Depois de perguntas pessoais, `SELECT count(*) FROM answer_cache WHERE question ILIKE '%eu tenho%'` dá `0`.
