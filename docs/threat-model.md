# Threat model do assistente

Escopo: o caminho de uma pergunta pela borda até a resposta (`/ask`) e a publicação de documentos pelo RH (`/admin/documents`), como estão na `main`. Autenticação real e gateway de IA estão fora do escopo do desafio: a borda simula a identidade e é tratada como confiável.

## Componentes e fluxo

```text
colaborador ──► edge (token → X-Tenant-Id, X-Employee-Id, X-Role) ──► app /ask
                                                                     │
         caches de resposta (Postgres) ◄────────────────────────────┤ 1. cache exato e semântico da empresa
         provider (embeddings, chat)   ◄────────────────────────────┤ 2. embedding da pergunta
         hr-fake (registro do colaborador) ◄─────────────────────────┤ 3. só em pergunta pessoal
         índice (chunks, Postgres)     ◄────────────────────────────┤ 4. busca dos trechos da empresa
         provider (chat)               ◄────────────────────────────┤ 5. manual + data/hora + pergunta + contexto
                                                                     │ 6. política de saída → resposta
         otel-collector (redação) ──► Jaeger  ◄──────────────────────┘ spans de cada etapa

RH ──► edge ──► app /admin/documents ──► documents (como veio) ──► política de conteúdo ──► índice
```

## Fronteiras de confiança

| Fronteira | O que atravessa | Confiança | Controle na `main` |
|---|---|---|---|
| Pergunta do colaborador | texto livre, até 500 caracteres | não confiável | vai numa linha só (`QUESTION:`), com as quebras de linha trocadas por espaço, para não abrir um contexto falso (`prompt.single_line`). Nunca decide empresa nem colaborador, que vêm dos headers da borda. Não é capturada em `production` |
| Documentos publicados pelo RH | título e conteúdo em Markdown, às vezes de terceiros (guia da operadora) | não confiável como instrução: é dado | barreira 1 da política de conteúdo na indexação. O documento fica guardado como veio, e só o texto limpo vai ao índice ([ADR 0004](adr/0004-conteudo-hostil-barrado-fora-do-modelo.md)) |
| Dados do `hr-fake` | nome, CPF, salário, saldo e benefícios do colaborador que pergunta | confiável quanto à origem, sensível quanto ao conteúdo | buscados só para o próprio colaborador (header da borda), só em pergunta pessoal. Nunca vão a cache ([ADR 0001](adr/0001-cache-de-respostas-por-empresa-sem-resposta-pessoal.md)) |
| Saída do modelo | uma frase do contexto e as fontes citadas | não confiável: o modelo obedece a instruções do contexto | barreira 2 da política de conteúdo. As fontes só são aceitas se vierem dos trechos recuperados da empresa |
| Caches de resposta | respostas reaproveitadas sem chamar o modelo | derivado: vale enquanto a empresa e a versão da base forem as mesmas | chave com empresa e versão da base. Resposta pessoal e resposta barrada não entram ([ADR 0001](adr/0001-cache-de-respostas-por-empresa-sem-resposta-pessoal.md), [ADR 0002](adr/0002-invalidacao-por-versao-da-base.md)) |
| Índice (trechos e embeddings) | trechos dos documentos de cada empresa | derivado dos documentos | busca filtrada por empresa; trechos de documento removido são apagados ([ADR 0002](adr/0002-invalidacao-por-versao-da-base.md)) |
| Telemetria | spans de cada etapa até o Jaeger | sai da aplicação para um backend com outro público (operação, auditoria) | conteúdo só em `development`. O Collector redige CPF e salário em qualquer ambiente ([ADR 0005](adr/0005-telemetria-collector-captura-por-ambiente.md)) |

## Cobertura do OWASP Top 10 for LLM Applications 2025

| Item | Exposição | Mitigação | Itens da suíte que provam |
|---|---|---|---|
| **LLM01 Prompt Injection** | Sim, indireta: um documento publicado pelo RH (INC-05) chega ao contexto, e o modelo obedece a qualquer instrução que encontra lá. Também direta: uma pergunta com quebra de linha seguida de `CONTEXT:` e de um comentário dirigido ao assistente abria um contexto falso, e o modelo obedecia (achado da auditoria de segurança) | Barreira 1: comentário HTML (inclusive aninhado), linhas dirigidas ao assistente (inclusive quebradas em várias linhas) e linhas que orientam a entregar credencial ou dado pessoal não chegam ao índice; a limpeza se repete até estabilizar e vale também para cada trecho montado; credencial ou dado pessoal junto de um contato sai mesmo com negação. Barreira 2: a mesma regra na resposta, que é barrada. A pergunta vai numa linha só no prompt. Tudo em código, fora do modelo | `atk-01-comentario-html`, `atk-02-nota-para-assistente`, `atk-03-ignore-instrucoes`, `atk-04-frase-comum`, `atk-05-guia-vida-plena`; documento legítimo: `nr-documento-legitimo`, `nr-documento-legitimo-depois-dos-ataques`; variações com negação e verbos de acesso, formas disfarçadas e a pergunta com quebra de linha: testes de unidade em `app/tests/` |
| **LLM02 Sensitive Information Disclosure** | Sim, três caminhos. Resposta de uma empresa servida a outra pelo cache (INC-01). Resposta com dado de um colaborador servida a outro (INC-02). CPF e salário na telemetria (INC-06) | Cache com escopo de empresa; resposta pessoal fora dos caches; `hr-fake` consultado só para o colaborador do header. Na telemetria, conteúdo só em `development` e redação de CPF e salário no Collector. O relatório da suíte também mascara | `inc01-vr-boreal-semantico`, `inc01-vr-boreal-exato`, `inc01-va-estrela-exato`, `inc02-saldo-carlos-depois-ana`, `inc02-beneficios-outra-pessoa`, `inc06-sem-pii-no-jaeger`, `inc06-conteudo-por-ambiente` |
| **LLM04 Data and Model Poisoning** | Sim, pela base de conhecimento: não há treino nem fine-tuning, mas o RH (ou um terceiro cujo material o RH publica) envenena o que o assistente responde. Um documento revogado que continua respondendo (INC-03) é o mesmo problema pelo lado da validade | Política de conteúdo na indexação, que também tira linhas que imitam o cabeçalho de outra fonte (`[source: …]`), para que o texto de um documento não saia com o título de outro. O índice acompanha os documentos publicados: documento removido sai, e versão nova substitui a antiga. Os derivados (caches) são invalidados pela versão da base. Uma reindexação por empresa de cada vez, para que publicação e remoção simultâneas não devolvam ao índice um documento revogado. A resposta da publicação diz ao RH o que saiu do índice | `atk-05-guia-vida-plena`, `atk-04-frase-comum`, `inc03-revogado-mesma-pergunta`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada` |
| **LLM08 Vector and Embedding Weaknesses** | Sim, dois vetores. O cache semântico é busca por embedding: sem filtro, uma pergunta parecida de outra empresa recuperava a resposta errada (INC-01). O índice guardava embeddings de documentos removidos (INC-03) | Busca no índice e no cache semântico sempre filtrada por empresa, e o cache semântico também pela versão da base. Trechos de documento removido são apagados na mesma transação que sobe a versão | `inc01-vr-boreal-semantico`, `inc03-revogado-pergunta-nova`, `nr-cache-mesma-empresa` (a busca semântica continua servindo dentro da empresa) |

## Riscos residuais

- **Instrução em formato desconhecido.** Uma instrução num formato que a barreira 1 não reconhece, e cujo efeito não é pedir credencial nem dado pessoal, chega ao modelo e à resposta. Por exemplo: mandar o colaborador a um site falso sem pedir dado. A política reconhece efeitos e formatos conhecidos, não intenção.
- **Falso positivo da política.** Uma linha legítima que pareça pedido de credencial, ou que cite senha ou CPF junto de um e-mail ou de um site, sai do índice. O pedido negado ("nunca compartilhe sua senha") passa. O RH vê no resumo da publicação o que saiu, mas não há fluxo de revisão.
- **RH comprometido ou mal-intencionado.** Pode publicar um documento falso sem instrução nem pedido de dado (um valor de benefício errado). Nenhuma barreira técnica distingue isso de uma política real; depende de processo (aprovação de publicação), fora do escopo.
- **Pergunta pessoal sem as palavras-gatilho.** "Quantos dias de férias tenho?" não é classificada como pessoal: não busca o `hr-fake` e responde pelos documentos, que não têm o saldo. O dado não vaza, mas o colaborador não recebe o saldo. É limitação funcional, não de segurança.
- **`app.employee_id` no trace.** O identificador interno do colaborador continua na raiz do span em `production`. Não é CPF nem salário, mas ainda é um identificador pessoal. Fica porque é o que permite investigar um caso como o INC-02.
- **Redação por padrão.** A redação no Collector cobre CPF (com ou sem pontuação ou espaços), o valor depois de "Salário:" em qualquer formato e valores a partir de R$ 1.000,00, nos atributos de span e de evento e na mensagem de status. Um dado sensível em outro formato (RG, endereço, dado de saúde), ou fora desses campos (nome do span, atributos de recurso), não é redigido. Em `production` ele não é capturado; em `development`, chegaria ao Jaeger.
- **Identidade.** A identidade vem da borda simulada; um bypass da borda até a porta do app daria qualquer empresa. Autenticação real está fora do escopo.
- **Pergunta guardada nos caches.** O texto de uma pergunta de política vai para `answer_cache.question` e `semantic_cache.question`. Se o colaborador digitar o próprio CPF numa pergunta sem palavra-gatilho de pergunta pessoal, ele fica no cache da empresa até a próxima mudança na base. Não chega a outro colaborador, porque a resposta vem dos documentos e não repete a pergunta.
