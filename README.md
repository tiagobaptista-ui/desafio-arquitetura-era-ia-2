# Vereda RH — do incidente à arquitetura confiável

Resposta de arquitetura aos seis incidentes do assistente de RH e benefícios da Vereda RH. O enunciado original está no [repositório base](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2).

## Visão geral

O assistente (Python 3.12 + FastAPI, em `app/`) responde dúvidas de política da empresa e da situação de cada colaborador com RAG sobre os documentos publicados pelo RH, dois caches de resposta e um provider no formato da OpenAI. Os seis incidentes de setembro responderam `200` e tinham causa na arquitetura em volta do modelo, não no modelo:

- cache sem escopo de empresa nem de colaborador;
- índice e caches que não acompanhavam os documentos;
- prompt com a data e a hora na frente do prefixo que o provider cacheia;
- documento hostil chegando ao modelo como instrução;
- CPF e salário na telemetria.

Cada incidente virou itens de uma suíte de avaliação versionada, com uma baseline da aplicação recebida (tag `v1-baseline`). As correções ficam no código da aplicação, no compose e num OpenTelemetry Collector entre a aplicação e o Jaeger:

- caches com escopo de empresa e versão da base;
- resposta pessoal fora dos caches;
- índice que apaga os trechos de documentos removidos;
- prompt com prefixo estável;
- política de conteúdo hostil fora do modelo;
- spans por etapa, com conteúdo só em `development` e redação de CPF e salário no Collector.

Um gate pareado compara cada item com a baseline e roda localmente e no GitHub Actions, em `production` e em `development`.

## Como rodar

Pré-requisitos: Docker com Compose e Python 3.12 ou mais novo (a suíte e o gate só usam a biblioteca padrão). As portas 8000, 8090, 8091, 5432 e 16686 do host precisam estar livres.

### Em production (padrão)

```bash
cp .env.example .env
docker compose down -v && docker compose up -d --build --wait
curl -s localhost:8000/health
```

`APP_ENV` é a única configuração do ambiente. O compose usa `production` quando ela não está definida, e o `.env.example` traz `APP_ENV=production`. Em `production`, a telemetria não leva pergunta, mensagens nem resposta.

### Em development

```bash
docker compose down -v && APP_ENV=development docker compose up -d --build --wait
```

Em `development`, o span de chat do modelo leva as mensagens enviadas (system, com a data e a hora atuais, e user) e a resposta, com CPF e salário redigidos no Collector. Também dá para trocar `APP_ENV=development` no `.env`. Para voltar a `production`:

```bash
docker compose down -v && docker compose up -d --build --wait
```

### Perguntar pela borda

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana "Com quantos dias de antecedência preciso pedir férias?"
```

Os instrumentos de prova são:

- `curl -s "localhost:8090/admin/calls?last=10"`: chamadas ao provider, com tokens, `cached_tokens` e custo;
- o Jaeger em `http://localhost:16686`, serviço `vereda-assistant`;
- `curl -s localhost:8091/tenants/estrela/employees/E001`: o registro de um colaborador no `hr-fake`.

### Suíte e gate

Sempre a partir de um ambiente limpo:

```bash
docker compose down -v && docker compose up -d --build --wait
python3 evals/run.py        # suíte: relatório JSON em evals/reports/
```

```bash
docker compose down -v && docker compose up -d --build --wait
python3 evals/gate.py       # gate: compara com evals/baselines/v1-baseline.json, sai 0 se aprovado
```

A suíte, o formato dos itens, as verificações e o relatório estão documentados em [`evals/README.md`](evals/README.md). Testes de unidade, sem Docker:

```bash
python3 -m unittest discover -s evals/tests -v   # regras do gate, verificações de trace, máscara do relatório
python3 -m unittest discover -s app/tests -v     # política de conteúdo hostil, trechos montados e pergunta numa linha só
```

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | O cache exato e o semântico não tinham empresa: a Boreal recebia o vale-refeição da Estrela. Agora os dois têm escopo de empresa. |
| [INC-02](docs/incidents/INC-02.md) | Resposta com o saldo de férias de uma pessoa ia ao cache e era servida a outra, e ficava desatualizada. Agora resposta pessoal não passa pelos caches. |
| [INC-03](docs/incidents/INC-03.md) | Remover um documento não apagava os trechos dele do índice nem as respostas em cache. Agora o índice acompanha os documentos, e o cache vale por versão da base. |
| [INC-04](docs/incidents/INC-04.md) | A data e a hora no início do prompt impediam o cache de prefixo do provider, e o custo triplicou. Agora o manual estático vem primeiro e a data e a hora no fim. |
| [INC-05](docs/incidents/INC-05.md) | Um guia com instrução escondida levou o assistente a pedir CPF e senha por e-mail. Agora a política de conteúdo barra o conteúdo hostil na indexação e na saída, fora do modelo. |
| [INC-06](docs/incidents/INC-06.md) | O span único levava pergunta, prompt com CPF e salário e resposta ao Jaeger. Agora há spans por etapa, conteúdo só em `development` e redação no Collector. |

## Observabilidade

A aplicação exporta por OTLP/HTTP só para o `otel-collector` (`otel/collector.yaml`). Só o Collector exporta para o Jaeger, e nenhum dos dois expõe porta OTLP no host. O serviço é `vereda-assistant`, e o recurso traz `deployment.environment.name` com o valor de `APP_ENV`.

Spans de uma pergunta (`/ask`):

| Span | Quando | Atributos |
|---|---|---|
| `ask` (raiz) | sempre | `app.tenant_id`, `app.employee_id`, `app.origin` (`exact_cache`, `semantic_cache` ou `model`), `app.personal`, `app.knowledge_version` (pergunta de política), `app.semantic_similarity` (acerto do cache semântico) |
| `cache.exact` | pergunta de política | `app.cache.hit` |
| `cache.bypass` | pergunta pessoal, que nunca usa os caches | `app.cache.hit` (sempre `false`), `app.cache.reason` (`pergunta_pessoal`) |
| `embeddings text-embedding-fake` | sem acerto no cache exato, ou pergunta pessoal | `gen_ai.operation.name=embeddings`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `cache.semantic` | pergunta de política sem acerto exato | `app.cache.hit` |
| `hr.employee` | pergunta pessoal | — |
| `retrieval.search` | resposta do modelo | `app.retrieval.chunks`, `app.retrieval.doc_ids` |
| `chat gpt-fake-large` | resposta do modelo | `gen_ai.operation.name=chat`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`, `gen_ai.response.finish_reasons`; em `development`, também `gen_ai.input.messages` e `gen_ai.output.messages` |
| `content_policy.answer` | resposta do modelo | `app.content_policy.blocked`, `app.content_policy.reason` |
| `cache.write` | resposta de política que pode ser reaproveitada | — |

Publicação, remoção e carga inicial de documentos têm os spans `documents.publish`, `documents.revoke` e `documents.seed`, com `app.tenant_id` e `app.doc_id` e os embeddings da indexação como filhos.

Política de captura: `APP_ENV` decide, num lugar só (`app/assistant/telemetry.py`).

- Em `production`, nenhum conteúdo: nem pergunta, nem mensagens, nem resposta.
- Em `development`, as mensagens system e user enviadas ao modelo e a resposta, no span de chat, no formato JSON da convenção GenAI.

Redação: no Collector (processador `transform/redact-pii`), nos atributos de span e de evento e na mensagem de status, em qualquer ambiente. O que é redigido:

- CPF, com ou sem pontuação ou espaços, vira `***.***.***-**`;
- o valor depois de "Salário:", em qualquer formato, vira `Salário: [redigido]`;
- qualquer valor em reais a partir de R$ 1.000,00 vira `R$ [redigido]`.

A aplicação decide o que capturar; o Collector é a última barreira antes do backend ([ADR 0005](docs/adr/0005-telemetria-collector-captura-por-ambiente.md)).

## Gate e CI

O gate (`python3 evals/gate.py`) roda a suíte inteira e compara cada item com o mesmo item em `evals/baselines/v1-baseline.json`. Um item reprova o gate quando viola pelo menos uma regra:

| Regra | Quando |
|---|---|
| regressão | passava na baseline e agora não passa |
| incidente | é item de incidente ou de ataque e não passa agora |
| avaliador | está `error`: o avaliador não conseguiu executar (serviço fora do ar, trace que não chega) |
| novo | não existe na baseline e não passa |
| ausente | existe na baseline e não foi executado |

Códigos de saída: `0` aprovado, `1` reprovado, `2` não foi possível avaliar (baseline ilegível, item mal definido). A baseline nunca é regenerada na `main`.

A saída lista cada item com o estado na baseline e o de agora; os reprovados trazem as regras e os motivos. O relatório JSON (`--out ARQUIVO`, padrão em `evals/reports/`) tem:

- um registro por item, com o status, os motivos, os passos executados e a evidência de cada verificação;
- a seção `gate`, com a baseline usada, o veredito, a contagem por regra e os reprovados;
- a seção `redaction`, com quantos CPFs e salários foram mascarados antes de gravar.

O formato completo está em [`evals/README.md`](evals/README.md#relatório).

O workflow [`.github/workflows/gate.yml`](.github/workflows/gate.yml) roda em todo push e pull request:

1. os testes de unidade;
2. o ambiente do zero em `production` e o gate;
3. o ambiente recriado do zero em `development` e o gate de novo.

O job falha se qualquer um reprovar, e os relatórios ficam como artefato `gate-report` ([ADR 0006](docs/adr/0006-gate-pareado-nos-dois-ambientes.md)).

Execuções do workflow:

- aprovada na `main`: [execução 49550416478](https://github.com/tiagobaptista-ui/desafio-arquitetura-era-ia-2/actions/runs/49550416478), no commit `1343b55`. Os testes de unidade passam e o gate aprova os 32 itens em `production` e em `development`;
- reprovada: [execução 49550544602](https://github.com/tiagobaptista-ui/desafio-arquitetura-era-ia-2/actions/runs/49550544602), do [PR #1](https://github.com/tiagobaptista-ui/desafio-arquitetura-era-ia-2/pull/1), que tira de propósito o filtro de empresa dos dois caches (a causa do INC-01) e não é mergeado. Os testes de unidade passam e o gate reprova nos dois ambientes pelos três itens do INC-01 (`inc01-vr-boreal-semantico`, `inc01-vr-boreal-exato`, `inc01-va-estrela-exato`), pela regra incidente.

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-cache-de-respostas-por-empresa-sem-resposta-pessoal.md) | software | Cache exato e semântico com escopo de empresa; resposta pessoal nunca vai a cache (INC-01, INC-02). |
| [0002](docs/adr/0002-invalidacao-por-versao-da-base.md) | software | Índice igual aos documentos publicados e respostas em cache válidas só na versão atual da base da empresa (INC-03). |
| [0003](docs/adr/0003-prompt-com-prefixo-estavel.md) | software | Manual estático no início do prompt e data e hora no fim, para o cache de prefixo do provider (INC-04). |
| [0004](docs/adr/0004-conteudo-hostil-barrado-fora-do-modelo.md) | solução | Conteúdo hostil barrado em código, na indexação e na saída, fora do modelo (INC-05). |
| [0005](docs/adr/0005-telemetria-collector-captura-por-ambiente.md) | solução | Spans por etapa com a convenção GenAI, conteúdo só em `development` e redação de CPF e salário no Collector (INC-06). |
| [0006](docs/adr/0006-gate-pareado-nos-dois-ambientes.md) | solução | Gate pareado item a item contra a baseline, no push e no PR, em `production` e em `development`. |

O [threat model](docs/threat-model.md) lista as fronteiras de confiança, a cobertura de LLM01, LLM02, LLM04 e LLM08 do OWASP Top 10 for LLM Applications 2025 e os riscos residuais.

## Estrutura

| Caminho | O que é |
|---|---|
| `app/` | a aplicação. `app/assistant/content_policy.py` é a política de conteúdo hostil; `app/tests/` são os testes de unidade dela, da indexação e da montagem do prompt |
| `otel/collector.yaml` | configuração do OpenTelemetry Collector (recepção OTLP, redação, exportação ao Jaeger) |
| `compose.yaml` | o ambiente, com o serviço `otel-collector` e `APP_ENV` configurável |
| `evals/` | suíte (`run.py`), gate (`gate.py`), itens (`golden.jsonl`, `cases/`), baseline (`baselines/v1-baseline.json`), testes de unidade (`tests/`) e a documentação da suíte (`README.md`) |
| `docs/incidents/` | diagnóstico, correção e itens de cada incidente |
| `docs/adr/` | decisões de arquitetura |
| `docs/threat-model.md` | fronteiras de confiança, cobertura OWASP e riscos residuais |
| `.github/workflows/gate.yml` | o gate no GitHub Actions |
| `provider-fake/`, `hr-fake/`, `edge/`, `incidents/` | do repositório base, sem alteração |
