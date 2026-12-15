# 0005. Telemetria por etapa, conteúdo só em development e redação no Collector

- Status: aceita
- Data: 2026-12-14
- Nível: solução

## Contexto

Incidente [INC-06](../incidents/INC-06.md). A auditoria achou CPF e salário no Jaeger. A aplicação tinha um span só por pergunta (`ask`), com a pergunta, o prompt inteiro (inclusive o bloco do colaborador, com CPF e salário) e a resposta, em qualquer ambiente. Exportava direto para o Jaeger. Ao mesmo tempo, um span único não mostra em qual etapa uma resposta errada nasceu: cache, busca ou modelo.

O enunciado pede:

- um span por etapa;
- os atributos GenAI no span do modelo;
- conteúdo capturado conforme o ambiente, nada em `production` e as mensagens system e user em `development`;
- CPF e salário redigidos no Collector em qualquer ambiente.

## Opções consideradas

1. Redigir só na aplicação. Protege do que a aplicação sabe que captura, não de um atributo novo capturado por engano amanhã.
2. Redigir só no Collector e capturar tudo em todo ambiente. O Collector vira a única barreira, e a pergunta e a resposta continuam no backend de `production`.
3. A aplicação decide o que capturar, por ambiente, e o Collector redige CPF e salário de tudo o que passar, em qualquer ambiente.

## Decisão

Opção 3.

- **Spans por etapa** (`app/assistant/main.py`, `llm.py`, `telemetry.py`), sob a raiz `ask`:
  - `cache.exact`, `cache.bypass` (só em pergunta pessoal: a decisão de não usar os caches, com o motivo), `embeddings text-embedding-fake`, `cache.semantic`, `hr.employee` (só em pergunta pessoal), `retrieval.search`, `chat gpt-fake-large`, `content_policy.answer` e `cache.write`.
  - A raiz guarda só identificadores e decisões: `app.tenant_id`, `app.employee_id`, `app.origin`, `app.personal`, `app.knowledge_version` e `app.semantic_similarity`.
  - O span de chat segue a convenção GenAI: `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens` e `gen_ai.response.finish_reasons`.
  - Publicação, remoção e carga inicial têm span próprio (`documents.*`).
- **Captura por ambiente, numa configuração só: `APP_ENV`.** O compose passa `APP_ENV: ${APP_ENV:-production}`, e o padrão é `production`.
  - Em `development`, o span de chat recebe `gen_ai.input.messages` (system e user) e `gen_ai.output.messages`, no formato JSON da convenção.
  - Em qualquer outro valor, nenhum conteúdo: nem pergunta, nem mensagens, nem resposta.
- **Collector no meio** (`otel/collector.yaml`, serviço `otel-collector` no compose). A aplicação exporta só para ele, por OTLP/HTTP. Só ele exporta para o Jaeger, e nenhum dos dois expõe porta OTLP no host.
- **Redação no Collector.** O processador `transform/redact-pii` redige CPF e salário nos atributos de span e de evento e na mensagem de status do span, em qualquer ambiente, antes do Jaeger. Três regras:
  - CPF, com ou sem pontuação ou espaços, vira `***.***.***-**`;
  - o valor depois do rótulo "Salário:", em qualquer formato (`R$ 4.850,00`, `4850`, `4.850,00`), vira `Salário: [redigido]`;
  - qualquer valor em reais a partir de R$ 1.000,00, com ou sem rótulo, vira `R$ [redigido]`.

## Consequências

- O que fica melhor:
  - em `production` o Jaeger não tem conteúdo nenhum;
  - em `development` mostra as mensagens enviadas ao modelo, com a data e a hora, e sem CPF nem salário;
  - o trace mostra de onde veio cada resposta e quanto do prompt foi lido do cache do provider.
- A redação por padrão tem um custo: em `development`, um valor de política a partir de R$ 1.000,00 nos trechos também aparece como `[redigido]`. Os valores dos documentos atuais estão abaixo disso.
- A redação cobre atributos de span e de evento e a mensagem de status. Não cobre o nome do span, os atributos de recurso nem atributos do tipo lista, e uma regra que falha deixa o atributo como veio (`error_mode: ignore`). Hoje nenhum deles recebe conteúdo: o nome do span é fixo e os atributos de recurso são serviço e ambiente.
- O que passa a ser operado: um serviço a mais, sem healthcheck próprio porque a imagem não tem shell. Se a configuração tiver erro, o contêiner sai e o `docker compose up --wait` falha com a mensagem em `docker compose logs otel-collector`.
- `app.employee_id` continua na raiz. É um identificador interno, não CPF, e é o que permite investigar um caso como o do INC-02.

## Evidência

- Itens da suíte: `inc06-sem-pii-no-jaeger`, `inc06-conteudo-por-ambiente`, `inc06-spans-por-etapa` e `inc06-spans-pergunta-pessoal`, este acrescentado depois da tag para o trace da pergunta pessoal do roteiro. O CI roda o gate em `production` e em `development` ([ADR 0006](0006-gate-pareado-nos-dois-ambientes.md)): só em `development` o conteúdo passa pelo Collector e a redação é posta à prova.
- Com o `app/` da v1 e o Collector desta versão, `inc06-sem-pii-no-jaeger` já passa: o prompt com CPF e salário sai da aplicação e chega redigido ao Jaeger.
- Pela borda (roteiro, passo 7):

```bash
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l   # 0
docker compose down -v && APP_ENV=development docker compose up -d --build --wait
ask tok-carlos "Quantos dias de férias eu tenho?"
# no Jaeger, o span "chat gpt-fake-large" traz gen_ai.input.messages com a mensagem system terminando em
# "Data e hora atual: <agora>" e a mensagem user com "CPF: ***.***.***-**" e "Salário: [redigido]"
```

Com o salário do `hr-fake` trocado para um número sem formato (`PATCH` com `"salary": <número>`) e um CPF com espaços na pergunta, a configuração anterior deixava os dois chegarem ao Jaeger (3 e 1 ocorrências). A atual não deixa (0 e 0).

Numa execução do gate em `development`, os 63 traces da API do Jaeger tinham 37 spans com mensagens, nenhum CPF, nenhum salário e 10 máscaras de cada.
