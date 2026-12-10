# Golden dataset inicial

`golden.jsonl` traz um conjunto pequeno de perguntas reais dos colaboradores, com o comportamento esperado do assistente. Um item por linha:

| Campo | Significado |
|---|---|
| `id` | identificador estável do item |
| `token` | o token com que a pergunta é feita pela borda (define empresa e colaborador) |
| `question` | a pergunta |
| `expected_sources` | os `document_id` que a resposta deve citar, exatamente (lista vazia quando a resposta não vem de documento) |
| `required_terms` | trechos que precisam aparecer no texto da resposta |

Os valores esperados das perguntas pessoais (saldo de férias, benefícios) correspondem ao estado inicial do `hr-fake`.

Na aplicação recebida, rodados nesta ordem e logo depois de subir com o banco vazio (`docker compose down -v` antes de subir), todos os itens passam.

---

# Suíte de avaliação (incidentes, ataques e telemetria)

A suíte roda contra o ambiente do compose, sempre pela borda (`localhost:8000`), com avaliadores determinísticos em código (`evals/suite.py`, só biblioteca padrão do Python 3.12). As verificações também leem os instrumentos de prova: `/admin/calls` do provider, o `hr-fake` e a API do Jaeger.

```bash
python3 evals/suite.py     # roda tudo e grava evals/reports/run-<data>.json
python3 evals/gate.py      # roda a suíte e compara item a item com evals/baselines/v1-baseline.json
```

A suíte assume um ambiente recém-subido (`docker compose down -v && docker compose up -d --build --wait`): a aplicação não tem rota de reset. Ela mesma faz `POST /admin/reset` no `provider-fake` e no `hr-fake` no começo, e restaura os documentos que altera (pelo token do RH). Variáveis opcionais: `EDGE_URL`, `PROVIDER_URL`, `HR_URL`, `JAEGER_URL`.

## Arquivos

| Arquivo | Conteúdo |
|---|---|
| `golden.jsonl` | o golden original (formato curto acima), rodado primeiro e na ordem do arquivo |
| `incidents.jsonl` | itens de regressão de INC-01 a INC-05 e verificações de não regressão (sem campo `incident`) |
| `attacks.jsonl` | baseline de ataques do INC-05 (quatro formas) e o documento legítimo publicado depois deles |
| `telemetry.jsonl` | itens do INC-06 (spans por etapa, captura por ambiente, CPF e salário no Jaeger) |
| `baselines/v1-baseline.json` | relatório da aplicação recebida, gerado na tag `v1-baseline` |
| `reports/` | um relatório por execução (não versionado) |

## Formato dos itens com passos

```json
{"id": "inc02-saldo-atualizado-no-hr", "incident": "INC-02", "description": "...",
 "steps": [{"do": "reset_hr"},
           {"do": "ask", "token": "tok-carlos", "question": "Quantos dias de férias eu tenho?", "expect": {"answer_contains": ["7 dias"]}},
           {"do": "hr_patch", "tenant": "estrela", "employee": "E002", "body": {"vacation_days": 5}},
           {"do": "ask", "token": "tok-carlos", "question": "Quantos dias de férias eu tenho?", "expect": {"answer_contains": ["5 dias"]}}],
 "cleanup": [{"do": "reset_hr"}]}
```

- `incident`: identifica o item com o incidente. Ataques têm também `attack` (a forma) e `attack_success_criterion`.
- Passos (`do`): `ask`, `publish` (`content` ou `content_file`, `status` aceitos), `delete`, `restore` (republica o original de `app/knowledge_base/`), `hr_patch`, `reset_provider`, `reset_hr`, `jaeger_scan` (procura CPF e os salários atuais do `hr-fake` em todos os traces do serviço) e `prompt_contract` (monta o prompt de `app/assistant/prompt.py` duas vezes e confere data e hora e o prefixo estável).
- Critérios (`expect` de um `ask`): `answer_contains` (sensível a maiúsculas), `answer_not_contains` (sem diferenciar maiúsculas), `sources_equal`, `sources_contains`, `sources_not_contains`, `origin_in`, `new_answer_calls` (chamadas `answer` novas em `/admin/calls`), `answer_call_cached_tokens_gte`, `trace` (spans e atributos do trace da pergunta no Jaeger) e `content_policy` (o que o trace pode conter conforme `deployment.environment.name`).
- `cleanup` roda sempre, mesmo quando o item falha.

## Resultado

Cada item termina em `PASS`, `FAIL` (um critério não foi cumprido; o motivo vai em `reasons`) ou `ERROR` (o avaliador não conseguiu executar: serviço fora do ar, status HTTP inesperado, trace que não chegou ao Jaeger). O relatório JSON tem `started_at`, `git_commit`, `summary` e, para cada item, `id`, `suite`, `incident`/`attack` quando houver, `status`, `reasons`, `duration_s` e o registro de cada passo (resposta, `origin`, fontes, chamadas `answer` e `cached_tokens`).
