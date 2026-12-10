# 0005. Telemetria pelo Collector, com captura de conteúdo por ambiente e redação de dados pessoais

- Status: aceita
- Data: 2026-12-10
- Nível: corporativa
- Incidente: [INC-06](../incidents/INC-06.md)

## Contexto

A auditoria do DPO achou CPF e salário de colaboradores nos traces do Jaeger de produção, que todo o time de engenharia lê e que ficam guardados por semanas. Desde 15/05 a aplicação grava pergunta, prompt e resposta no span em **qualquer** ambiente (`APP_ENV` era lido e ignorado), e o prompt de uma pergunta pessoal traz o bloco do colaborador com CPF e salário. A aplicação exportava direto para o Jaeger, sem nenhum ponto no meio.

Ao mesmo tempo, o suporte precisa ver o que o assistente recebeu para investigar reclamações, e o trace era um span só (`ask`): não mostrava se a resposta veio do cache, da busca ou do modelo, nem quanto custou.

A decisão vale além do assistente: qualquer sistema da Vereda que emita traces com dado de colaborador tem o mesmo problema.

## Opções consideradas

1. Parar de capturar conteúdo em todo lugar. Resolve o DPO e cega o suporte.
2. Redigir só na aplicação. Protege o que a aplicação sabe que captura; não protege do que alguém capturar por engano amanhã (um atributo novo, um log de exceção com o prompt).
3. Redigir só no Collector e capturar tudo. A última barreira vira a única, e o texto inteiro das perguntas segue indo para produção.
4. As duas camadas, cada uma com um papel: a aplicação decide **o que** capturar, por ambiente; o Collector, único caminho até o backend, redige CPF e salário de qualquer atributo, em qualquer ambiente.

## Decisão

Opção 4.

- **Instrumentação** (`app/assistant/main.py`, `llm.py`): um span por etapa. Raiz `ask` com `app.tenant_id`, `app.employee_id` (id interno, pseudônimo, para o suporte achar o caso), `app.origin` e `app.personal_data`; filhos `cache.exact.lookup` e `cache.semantic.lookup` (`app.cache.hit`, `app.cache.similarity`), `embeddings text-embedding-fake`, `hr.get_employee` (`app.hr.found`), `retrieval.search` (`app.retrieval.doc_ids`, `app.retrieval.top_similarity`), `chat gpt-fake-large`, `guard.output` (`app.guard.blocked`) e `cache.store`. O span da chamada ao modelo segue as GenAI semantic conventions: `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`. O nome do serviço continua `vereda-assistant`.
- **Captura de conteúdo**, decidida numa configuração só, `APP_ENV` (`config.CAPTURE_CONTENT`): em `production` (padrão, e qualquer valor diferente de `development`) nenhum conteúdo vai para o trace; em `development` vão `gen_ai.input.messages` (system, com a data e a hora, e user), `gen_ai.output.messages`, `app.question` e `app.answer`. O compose lê `APP_ENV` do ambiente do shell (`APP_ENV: ${APP_ENV:-production}`).
- **Collector** (`otel/collector.yaml`, serviço `otel-collector`): a aplicação exporta OTLP/HTTP para `otel-collector:4318`; só o Collector exporta para o Jaeger. O processador `transform/redact-personal-data` aplica, em atributos de resource, span e evento: CPF formatado (`\d{3}\.\d{3}\.\d{3}-\d{2}`) e com 11 dígitos → `[CPF REDIGIDO]`; valor rotulado como salário → `[SALARIO REDIGIDO]`; qualquer valor em reais com separador de milhar → `[VALOR REDIGIDO]`.

## Consequências

- Em produção, o suporte vê o caminho da resposta (que cache, que documentos, quantos tokens, quanto do prefixo veio do cache) sem ver o texto. Para ver as mensagens, reproduz em `development`, onde o conteúdo aparece já redigido.
- A redação por padrão pode esconder um valor legítimo acima de R$ 1.000 num trace de desenvolvimento. Preferimos errar para o lado de redigir na última barreira.
- O Collector vira dependência da observabilidade: se cair, os traces se perdem (o `BatchSpanProcessor` descarta), mas o `/ask` não para. Mudar de backend (ex.: Langfuse) passa a ser uma alteração só em `otel/`.
- Residual: os dados continuam indo ao provider de IA no prompt (necessário para responder) e o `app.employee_id` é um identificador interno da pessoa.

## Evidência

- Itens da suíte: `inc06-trace-por-etapa-e-genai`, `inc06-conteudo-capturado-conforme-ambiente`, `inc06-sem-cpf-e-salario-no-jaeger` — FAIL na baseline, PASS na `main`. Na rodada do `app/` da v1 com o compose da `main`, o item de CPF e salário passa, porque a redação está no Collector, e os outros dois continuam reprovando.
- `docker compose config` mostra `OTEL_EXPORTER_OTLP_ENDPOINT: http://otel-collector:4318` no `app`.
- Roteiro do avaliador, passo 7: a busca por CPF e pelos salários em `/api/traces?service=vereda-assistant&limit=500` dá 0 em `production` e em `development`; a busca pela pergunta dá 0 em `production`. Em `development`, o bloco do colaborador aparece como `CPF: [CPF REDIGIDO]` e `Salário: R$ [SALARIO REDIGIDO]`.
