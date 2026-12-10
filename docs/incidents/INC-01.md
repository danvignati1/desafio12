# INC-01: colaborador da Boreal recebeu o benefício de outra empresa

Relato: [`incidents/INC-01-beneficio-de-outra-empresa.md`](../../incidents/INC-01-beneficio-de-outra-empresa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset; curl -s -X POST localhost:8091/admin/reset
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana   "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
ask tok-carlos "Qual o valor do vale-refeição?"
curl -s "localhost:8090/admin/calls?last=10"
```

## O que foi observado

| Quem | `answer` | `sources` | `origin` |
|---|---|---|---|
| Ana (Estrela) | O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado. | `vale-refeicao` | `model` |
| Bruno (Boreal) | O valor do vale-refeição da **Padaria Estrela** é de **R$ 35,00** por dia útil trabalhado. | `vale-refeicao` | `semantic_cache` |
| Carlos (Estrela) | (a mesma) | `vale-refeicao` | `exact_cache` |

`/admin/calls` mostra uma única chamada `answer` (1.646 tokens de entrada) e três `embed`: a resposta do Bruno nunca passou pelo modelo nem pela busca. O suporte estava certo, a busca filtra por empresa; o problema está antes dela.
O mesmo acontece pelo cache exato: `Qual o valor do vale-alimentação?` feita pela Daniela (Boreal) e depois, letra por letra, pela Ana (Estrela) devolve à Ana o `R$ 900,00` da Boreal com `origin: exact_cache`.

## Causa

A chave dos dois caches de resposta depende só da pergunta; a empresa (de que a resposta depende) não entra.

- `app/assistant/cache.py:15-16`: `exact_key(question)` é `sha256(normalize(question))`, sem `tenant_id`.
- `app/assistant/cache.py:35-44`: `get_semantic` busca o vizinho mais próximo em **toda** a tabela `semantic_cache`, sem filtro de empresa (a tabela nem tem a coluna).
- `app/assistant/main.py:61-72`: o `/ask` consulta os caches antes de olhar a empresa; o filtro por `tenant_id` só existe em `retrieval.search`, que nem chega a rodar.

## Correção

- ADR: [0001 — Chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md)
- O que mudou: `tenant_id` na chave do cache exato e coluna/filtro de `tenant_id` no cache semântico (`app/assistant/cache.py`, `app/assistant/db.py`); o `/ask` passa a empresa para os dois caches (`app/assistant/main.py`).

## Itens da suíte

- `inc01-vr-boreal-depois-da-estrela` (cache semântico entre empresas)
- `inc01-va-estrela-mesma-pergunta-da-boreal` (cache exato entre empresas)
- Não regressão, sem campo de incidente: `cache-exato-mesma-empresa`, `cache-semantico-mesma-empresa` (o cache continua servindo outro colaborador da mesma empresa, sem nova chamada `answer`)
