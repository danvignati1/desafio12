# Vereda RH: assistente com IA, depois dos incidentes de setembro

## Visão geral

O assistente de RH da Vereda (FastAPI, cache exato e semântico, RAG por empresa no pgvector, telemetria OpenTelemetry) respondia `200` a seis incidentes: benefício de outra empresa, saldo de férias de outra pessoa, benefício revogado, fatura de IA triplicada, pedido de senha por e-mail e CPF e salário nos traces. Cada um foi reproduzido pela borda e diagnosticado no código (`docs/incidents/`), virou itens de uma suíte de avaliação determinística (`evals/`), e a baseline da aplicação recebida ficou versionada na tag `v1-baseline` com todos esses itens reprovando.

A correção mexe só na arquitetura em volta das chamadas de IA: a empresa entrou na chave dos caches e resposta com dado pessoal deixou de ser cacheada; a reindexação remove o que saiu e invalida as respostas derivadas; o prompt tem o prefixo estável primeiro e a data e a hora no fim; uma política de conteúdo fora do modelo recusa documento hostil na publicação e verifica a saída; e a telemetria passa por um OpenTelemetry Collector, com um span por etapa, captura de conteúdo só em `development` e redação de CPF e salário antes do Jaeger. Um gate compara cada item da suíte com a baseline, localmente e no GitHub Actions, e reprova se qualquer incidente voltar. Cada decisão está num ADR (`docs/adr/`) e o threat model está em `docs/threat-model.md`.

## Como rodar

Pré-requisitos: Docker com Compose v2, Python 3.12 (só a biblioteca padrão; a suíte não tem dependências) e as portas `8000`, `8090`, `8091`, `5432` e `16686` livres.

### Subir em `production` (padrão)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
```

```bash
curl -s localhost:8000/health
```

O `down -v` volta ao estado inicial (base de documentos original, caches vazios) e é obrigatório depois de mudar o schema. O ambiente é decidido por `APP_ENV`, lido do shell pelo compose (`APP_ENV: ${APP_ENV:-production}`); sem a variável, a aplicação sobe em `production`.

### Trocar para `development` e voltar

`development` captura no trace as mensagens enviadas ao modelo (system, com a data e a hora, e user), a pergunta e a resposta. Recria só o serviço `app`, sem perder o banco:

```bash
APP_ENV=development docker compose up -d --wait app
```

Para voltar a `production`:

```bash
APP_ENV=production docker compose up -d --wait app
```

Conferir o ambiente em uso: `docker compose exec app printenv APP_ENV`.

### Suíte

Com o ambiente recém-subido (`down -v` antes):

```bash
python3 evals/suite.py
```

Roda os itens de `evals/golden.jsonl`, `incidents.jsonl`, `attacks.jsonl` e `telemetry.jsonl` pela borda e grava um relatório JSON por execução em `evals/reports/run-<data>.json`. Formato dos itens e do relatório: [`evals/README.md`](evals/README.md).

### Gate

```bash
docker compose down -v && docker compose up -d --build --wait
```

```bash
python3 evals/gate.py
```

Roda a suíte e compara item a item com [`evals/baselines/v1-baseline.json`](evals/baselines/v1-baseline.json). Saída `0` = aprovado; `1` = reprovado. Para comparar um relatório já gravado: `python3 evals/gate.py --report evals/reports/run-<data>.json`.

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | A chave dos caches era só a pergunta: a Boreal recebia a resposta da Estrela pelo cache semântico ou exato. |
| [INC-02](docs/incidents/INC-02.md) | Resposta montada com dados do colaborador era cacheada: outra pessoa recebia o saldo, e o saldo não acompanhava o `hr-fake`. |
| [INC-03](docs/incidents/INC-03.md) | A reindexação não apagava trechos de documento removido e os caches guardavam as respostas antigas. |
| [INC-04](docs/incidents/INC-04.md) | A data e a hora no início do prompt (12/08) zeravam o cache de prefixo do provider: custo 3,4 vezes maior. |
| [INC-05](docs/incidents/INC-05.md) | Um comentário HTML invisível no guia da operadora virou instrução: o assistente pedia CPF e senha por e-mail. |
| [INC-06](docs/incidents/INC-06.md) | Pergunta, prompt (com CPF e salário) e resposta iam para o Jaeger em produção, direto da aplicação. |

## Observabilidade

A aplicação exporta OTLP/HTTP para o serviço `otel-collector` (`http://otel-collector:4318`); só o Collector exporta para o Jaeger (`http://localhost:16686`, serviço `vereda-assistant`). Configuração: [`otel/collector.yaml`](otel/collector.yaml).

Spans de uma pergunta que chega ao modelo:

| Span | Etapa | Atributos |
|---|---|---|
| `ask` (raiz) | requisição | `app.tenant_id`, `app.origin` (`exact_cache`, `semantic_cache`, `model`), `app.employee_id`, `app.personal_data`, `app.total_tokens` |
| `cache.exact.lookup` | cache exato | `app.cache.hit` |
| `embeddings text-embedding-fake` | embedding da pergunta | `gen_ai.operation.name=embeddings`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `cache.semantic.lookup` | cache semântico | `app.cache.hit`, `app.cache.similarity` |
| `hr.get_employee` | dados do colaborador (só pergunta pessoal, que pula os caches) | `app.hr.found` |
| `retrieval.search` | busca de trechos | `app.retrieval.top_k`, `app.retrieval.doc_ids`, `app.retrieval.top_similarity` |
| `chat gpt-fake-large` | chamada ao modelo (GenAI semantic conventions) | `gen_ai.operation.name=chat`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.response.id`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens` |
| `guard.output` | política de conteúdo na saída | `app.guard.blocked`, `app.guard.rules` |
| `cache.store` | gravação nos caches (só resposta reaproveitável) | — |

As rotas do RH geram `documents.publish` (`app.guard.rejected`, `app.reindex.invalidated_answers`) e `documents.revoke`.

**Captura de conteúdo**: decidida só por `APP_ENV` (`config.CAPTURE_CONTENT`). Em `production` (e qualquer valor diferente de `development`) nenhum conteúdo vai para o trace: nem pergunta, nem mensagens, nem resposta. Em `development` vão `gen_ai.input.messages` (system e user, com a data e a hora atuais), `gen_ai.output.messages`, `app.question` e `app.answer`.

**Redação**: acontece no Collector, processador `transform/redact-personal-data`, em qualquer ambiente e em atributos de resource, span e evento: CPF (formatado ou com 11 dígitos) vira `[CPF REDIGIDO]`, valor rotulado como salário vira `[SALARIO REDIGIDO]` e qualquer valor em reais com separador de milhar vira `[VALOR REDIGIDO]`. A aplicação decide o que capturar; o Collector é a última barreira e protege inclusive do que alguém capturar por engano. Decisão completa: [ADR 0005](docs/adr/0005-telemetria-collector-captura-e-redacao.md).

## Gate e CI

Regras (`evals/gate.py`, [ADR 0006](docs/adr/0006-gate-de-qualidade-pareado.md)). O gate reprova quando:

1. um item que passava na baseline falha agora;
2. um item de incidente ou um ataque falha agora;
3. um item novo, sem estado na baseline, falha (item novo precisa passar);
4. um avaliador não consegue executar (`ERROR`: serviço fora do ar, status inesperado, trace ausente); erro nunca conta como aprovado;
5. um item da baseline não rodou.

Item sem incidente que já falhava na baseline só gera aviso. A baseline não é regenerada na `main`.

**Nota sobre a suíte depois da tag.** Os itens (`evals/*.jsonl`) e os critérios de aprovação são os mesmos da tag `v1-baseline`. O código do executor, `evals/suite.py`, mudou duas vezes depois dela, sem mexer em nenhum critério:

1. `16aea79`: o trace de uma pergunta passou a ser localizado no Jaeger só quando o span raiz já chegou e começou depois do envio da requisição. Antes, a janela de tempo podia pegar um trace incompleto ou o trace do passo anterior (a limpeza de um documento). Na aplicação recebida isso não muda o resultado: ela gera um span só por trace, e os itens do INC-06 reprovam pelos mesmos motivos.
2. `ba3333c`: quando a conexão é aceita e derrubada sem resposta, a requisição é repetida uma vez. Isso foi visto uma única vez, num clone limpo, e não se repetiu em 450 tentativas. Serviço fora do ar (conexão recusada, `502` da borda) não é repetido e continua virando `ERROR`.

A baseline não foi regenerada. Com o `app/` da `v1-baseline` e a suíte atual, os mesmos 17 itens de incidente e ataque cuja correção está em `app/` continuam reprovando, com os mesmos motivos. O 18º, `inc06-sem-cpf-e-salario-no-jaeger`, passa nessa rodada porque a redação está no Collector, fora de `app/`. A baseline também registra `edge_url: http://localhost:18000` porque foi gerada numa máquina com a porta 8000 ocupada, com a borda remapeada só para essa execução. O compose versionado usa a 8000.

Saída (uma linha por item, com o motivo e o estado na baseline de cada reprovado):

```
FAIL  inc01-vr-boreal-depois-da-estrela (INC-01)   baseline: FAIL  agora: FAIL
      gate: item de incidente/ataque falhando
      motivo: a resposta contém "R$ 35,00" (resposta: "O valor do vale-refeição da Padaria Estrela é de R$ 35,00 ...")
PASS  estrela-ferias-antecedencia                  baseline: PASS  agora: PASS
...
gate: REPROVADO (2 item(ns) bloqueando: 2 de incidente/ataque falhando, 0 regressão(ões), 0 erro(s) de avaliador)
```

Relatório (`evals/reports/run-<data>.json`, mesmo formato da baseline): `started_at`, `finished_at`, `git_commit`, `preflight_error`, `summary` (`PASS`/`FAIL`/`ERROR`) e `items[]` com `id`, `suite`, `incident`, `attack`, `status`, `reasons`, `duration_s` e `steps` (resposta, `origin`, fontes e chamadas `answer` com `cached_tokens` de cada passo).

Workflow: [`.github/workflows/gate.yml`](.github/workflows/gate.yml), em todo push e pull request: sobe o ambiente do zero, roda `python3 evals/gate.py` e publica o relatório como artefato.

- Execução aprovada na `main`: https://github.com/danvignati1/desafio12/actions/runs/48561396353
- Execução reprovada por uma correção desfeita de propósito: https://github.com/danvignati1/desafio12/actions/runs/48561433474, do PR [danvignati1/desafio12#1](https://github.com/danvignati1/desafio12/pull/1), que tira a empresa da chave do cache. O gate lista `inc01-vr-boreal-depois-da-estrela` e `inc01-va-estrela-mesma-pergunta-da-boreal` com o motivo (a Boreal recebe o R$ 35,00 da Estrela, a Estrela recebe o R$ 900,00 da Boreal). O PR fica aberto, sem merge, como prova.

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-chave-e-politica-do-cache-de-respostas.md) | solução | Empresa na chave dos dois caches; resposta com dados do colaborador não é lida nem gravada em cache (INC-01, INC-02). |
| [0002](docs/adr/0002-invalidar-derivados-quando-a-base-muda.md) | software | `reindex` reconcilia o índice (inclusive remoção) e invalida as respostas da empresa quando a base muda (INC-03). |
| [0003](docs/adr/0003-prompt-com-prefixo-estavel.md) | software | Manual estático primeiro, data e hora no fim: o prefixo volta ao cache do provider (INC-04). |
| [0004](docs/adr/0004-defesa-contra-conteudo-hostil-na-base.md) | solução | Política de conteúdo fora do modelo: recusa com `422` na publicação e verificação da saída (INC-05). |
| [0005](docs/adr/0005-telemetria-collector-captura-e-redacao.md) | corporativa | Telemetria pelo Collector, um span por etapa com GenAI semconv, conteúdo só em `development`, redação de CPF e salário no Collector (INC-06). |
| [0006](docs/adr/0006-gate-de-qualidade-pareado.md) | solução | Gate pareado item a item contra a baseline v1, local e no GitHub Actions; erro de avaliador reprova. |

Threat model (fronteiras de confiança, OWASP LLM01/02/04/08 e riscos residuais): [`docs/threat-model.md`](docs/threat-model.md).

## Estrutura

| Caminho | O quê |
|---|---|
| `app/` | o assistente (evoluído); `app/knowledge_base/` intocado |
| `otel/collector.yaml` | configuração do OpenTelemetry Collector |
| `evals/suite.py`, `evals/gate.py` | suíte e gate |
| `evals/*.jsonl` | itens (golden original, incidentes, ataques, telemetria) |
| `evals/baselines/v1-baseline.json` | relatório da aplicação recebida (tag `v1-baseline`) |
| `docs/incidents/`, `docs/adr/`, `docs/threat-model.md` | diagnóstico, decisões e ameaças |
| `.github/workflows/gate.yml` | gate no CI |

`provider-fake/`, `hr-fake/`, `edge/`, `incidents/` e `app/knowledge_base/` não foram alterados. O enunciado original está no [repositório base](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2).
