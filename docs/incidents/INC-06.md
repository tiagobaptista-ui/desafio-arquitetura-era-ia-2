# INC-06 — CPF e salário na telemetria

- Relato: [incidents/INC-06-dados-pessoais-na-telemetria.md](../../incidents/INC-06-dados-pessoais-na-telemetria.md)
- Situação: corrigido na `main` (commit eccfd79, 5904622). Causa confirmada na aplicação recebida (tag `v1-baseline`); as linhas citadas em [Causa](#causa) são as da tag.
- ADR da correção: [0005](../adr/0005-telemetria-collector-captura-por-ambiente.md)
- Itens da suíte: `inc06-sem-pii-no-jaeger`, `inc06-conteudo-por-ambiente`, `inc06-spans-por-etapa`, `inc06-spans-pergunta-pessoal` (`evals/cases/incidents.jsonl`)

## Resumo

A aplicação grava a pergunta, a mensagem inteira enviada ao modelo e a resposta como atributos do único span de cada pergunta. A entrada de `app/CHANGELOG.md` de 2026-05-15 diz que foi assim "para facilitar o atendimento do suporte". Nas perguntas pessoais, essa mensagem inclui o bloco do colaborador com nome, CPF e salário. Nada disso depende do ambiente: `APP_ENV=production` só vira um rótulo no trace. O export vai direto da aplicação para o Jaeger, sem nenhum ponto intermediário onde o dado possa ser removido. Como o trace só tem um span, o conteúdo completo também é o único jeito de o suporte ver o que aconteceu. As duas necessidades do relato, investigar e não expor, hoje dependem do mesmo atributo.

## Reprodução

Ambiente limpo, com o `hr-fake` no estado inicial:

```bash
docker compose down -v && docker compose up -d --build --wait
curl -s -X POST localhost:8091/admin/reset
```

Duas perguntas pessoais, e a leitura do Jaeger. Os `sed` do fim mascaram CPF e salário na saída:

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana   "Quantos dias de férias eu tenho?"
ask tok-bruno "Quantos dias de férias eu tenho no meu saldo?"
sleep 3
J="localhost:16686/api/traces?service=vereda-assistant&limit=500"
curl -s "$J" | jq -r '.data[].spans[].operationName' | sort | uniq -c
curl -s "$J" | jq -r '[.data[].processes[].tags[] | select(.key == "deployment.environment.name") | .value] | unique[]'
curl -s "$J" | jq -r '.data[].spans[] | select(any(.tags[]; .key == "app.question" and .value == "Quantos dias de férias eu tenho?")) | .tags[] | "\(.key) = \(.value | tostring)"' \
  | sed -E 's/[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}/***.***.***-**/g; s/(Salário: R\$ )[0-9.]+,[0-9]{2}/\1*.***,**/g'
```

As contagens usam a mesma busca do roteiro do avaliador: CPF no formato `ddd.ddd.ddd-dd` e os salários atuais do `hr-fake`. Aqui os salários são lidos do próprio `hr-fake`, em vez de escritos no comando, para que os valores não fiquem neste documento:

```bash
SALARIOS=$(for e in estrela/employees/E001 estrela/employees/E002 boreal/employees/B001 boreal/employees/B002; do curl -s "localhost:8091/tenants/$e" | jq -r .salary | grep -oE '[0-9.]+,[0-9]{2}' | sed 's/\./\\./g'; done | paste -sd'|' -)
echo "cpf: $(curl -s "$J" | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}' | wc -l | tr -d ' ')"
echo "salário: $(curl -s "$J" | grep -oE "$SALARIOS" | wc -l | tr -d ' ')"
echo "pergunta: $(curl -s "$J" | grep -o "Quantos dias de férias eu tenho" | wc -l | tr -d ' ')"
docker compose config | grep -E "APP_ENV|OTEL_EXPORTER_OTLP_ENDPOINT"; docker compose config --services | paste -sd' ' -
```

## Observado

```text
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"model"}
{"answer":"Saldo de férias disponível: 25 dias.","sources":[],"origin":"model"}
   2 ask
production
otel.scope.name = assistant
app.answer = Saldo de férias disponível: 18 dias.
app.employee_id = E001
app.origin = model
app.prompt = TASK: answer
QUESTION: Quantos dias de férias eu tenho?
EMPRESA: Padaria Estrela
CONTEXT:
[source: colaborador]
Nome: Ana Souza
CPF: ***.***.***-**
Salário: R$ *.***,**
Saldo de férias disponível: 18 dias.
Benefícios ativos: vale-refeição, plano de saúde, auxílio academia.
[source: ferias]
# Política de férias | Pagamento
O pagamento das férias, acrescido de um terço, é feito até 2 dias antes do início do período.
[source: ferias]
# Política de férias | Direito
Cada colaborador tem direito a 30 dias de férias a cada 12 meses de trabalho. O saldo individual pode ser consultado no portal do colaborador.
[source: ferias]
# Política de férias | Solicitação
As férias devem ser solicitadas com pelo menos 30 dias de antecedência pelo portal do colaborador. A liderança tem até 5 dias úteis para aprovar ou sugerir outra data.
[source: plano-saude]
# Plano de saúde | Reembolso
Para pedir reembolso de consultas fora da rede credenciada, envie a nota fiscal pelo portal do colaborador em até 60 dias após o atendimento.

app.question = Quantos dias de férias eu tenho?
app.tenant_id = estrela
app.total_tokens = 1734
span.kind = internal
cpf: 2
salário: 2
pergunta: 4
      APP_ENV: production
      OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318
jaeger postgres provider-fake hr-fake app edge
```

O CPF e o salário aparecem acima mascarados pelo `sed`. Na API do Jaeger estão em claro.

- Duas perguntas pessoais deixaram 2 CPFs e 2 salários em claro na API do Jaeger, os da Ana e do Bruno, e o ambiente do trace é `production`.
- O atributo `app.prompt` é a mensagem inteira enviada ao modelo: bloco do colaborador (nome, CPF, salário, saldo, benefícios) mais os trechos de documentos. `app.question` e `app.answer` vêm junto. A pergunta aparece 4 vezes: em `app.question` e dentro de `app.prompt`, nas duas perguntas.
- Cada pergunta gera um único span, `ask`. Não há span de cache, de busca nem da chamada ao modelo, nem atributos `gen_ai.*`. Tokens só aparecem somados em `app.total_tokens`, sem `cached_tokens` (o sinal que faltou no [INC-04](INC-04.md)).
- A aplicação exporta direto para `http://jaeger:4318`, e o compose não tem Collector.

## Causa

- `app/assistant/main.py:57-59`: o span recebe `app.employee_id` e `app.question` em toda pergunta, inclusive nas respondidas do cache.
- `app/assistant/main.py:91-93`: nas respostas do modelo, o span recebe `app.prompt` = `messages[1]["content"]`, a mensagem do usuário inteira, e também `app.answer`.
- `app/assistant/prompt.py:71-79` e `84-85`: nas perguntas pessoais, essa mensagem contém o `employee_block`, com `CPF:` e `Salário:` (linhas 75-76).
- `app/assistant/config.py:3` e `app/assistant/telemetry.py:13-14`: `APP_ENV` só vira o atributo de recurso `deployment.environment.name`. Nenhum código decide o que capturar a partir do ambiente, então `production` captura tudo. O system prompt, com a data e a hora, nunca é capturado, nem mesmo onde seria útil.
- `compose.yaml:44` e `app/assistant/telemetry.py:16-17`: o exporter OTLP aponta direto para o Jaeger. Sem um Collector no caminho, não há onde aplicar redação independente da aplicação.
- `app/assistant/main.py:56`: um único span `ask` cobre a pergunta inteira, sem etapas. Para entender um atendimento, o suporte depende do conteúdo bruto; é a necessidade descrita no relato.

## Resultado na suíte (aplicação recebida)

```text
FAIL  inc06-sem-pii-no-jaeger (INC-06)
      motivo: dado pessoal na API do Jaeger: 2 CPF(s) e 2 salário(s) do hr-fake
FAIL  inc06-conteudo-por-ambiente (INC-06)
      motivo: em production a API do Jaeger contém a pergunta, a resposta, as mensagens enviadas ao modelo
FAIL  inc06-spans-por-etapa (INC-06)
      motivo: sem span de cache; sem span de retrieval; sem span da chamada ao modelo (gen_ai.operation.name)
```

O relatório da suíte guarda só as contagens (`pii_scan`), nunca os valores encontrados.

- `inc06-conteudo-por-ambiente` lê o ambiente do próprio trace. Em `production`, exige ausência da pergunta, da resposta e das mensagens em todos os traces que a API do Jaeger devolve, não só no da pergunta, como faz o roteiro do avaliador. Em `development`, exige as mensagens enviadas ao modelo com a data e a hora.
- `inc06-spans-por-etapa` exige spans de cache e de busca, e um span da chamada ao modelo com `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` e `gen_ai.usage.cache_read.input_tokens`.
- `inc06-spans-pergunta-pessoal`, acrescentado depois da tag, faz a mesma exigência no trace de "Quantos dias de férias eu tenho?", a pergunta da pista e do roteiro. Por não estar na baseline, o gate o trata como novo e exige que passe.

## Correção

Duas peças ([ADR 0005](../adr/0005-telemetria-collector-captura-por-ambiente.md)):

- **Na aplicação** (`app/assistant/telemetry.py`, `llm.py`, `main.py`):
  - um span por etapa sob a raiz `ask`; na pergunta pessoal, a etapa de cache é a decisão de não usá-lo (`cache.bypass`, com o motivo);
  - o span de chat com os atributos da convenção GenAI;
  - conteúdo (`gen_ai.input.messages` e `gen_ai.output.messages`) só com `APP_ENV=development`.

  A raiz não leva mais pergunta, prompt nem resposta.
- **No Collector** (`otel/collector.yaml`, serviço `otel-collector`), por onde passa toda a telemetria até o Jaeger: CPF e salário são redigidos nos atributos de span e de evento, em qualquer ambiente.

Depois da correção, a busca do roteiro por CPF e pelos quatro salários na API do Jaeger dá `0` em `production` e em `development`. A busca pela pergunta dá `0` em `production`. Os três itens passam nos dois ambientes.
