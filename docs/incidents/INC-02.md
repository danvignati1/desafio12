# INC-02: saldo de férias de outra pessoa

Relato: [`incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md`](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
curl -s -X POST localhost:8090/admin/reset; curl -s -X POST localhost:8091/admin/reset
ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E001 -H "Content-Type: application/json" -d '{"vacation_days": 3}'
ask tok-ana    "Quantos dias de férias eu tenho?"
curl -s localhost:8091/tenants/estrela/employees/E002
```

## O que foi observado

| Quem | `answer` | `origin` |
|---|---|---|
| Ana | Saldo de férias disponível: 18 dias. | `model` |
| Carlos | Saldo de férias disponível: **18 dias**. | `exact_cache` |
| Ana, depois de o RH mudar o saldo dela para 3 | Saldo de férias disponível: **18 dias**. | `exact_cache` |

O `hr-fake` devolve 7 dias para o Carlos e 3 para a Ana. A resposta pessoal da Ana, montada com os dados dela, foi gravada no cache e servida a quem fez a mesma pergunta, inclusive à própria Ana depois que o dado mudou. Com `Quais benefícios eu tenho ativos?`, a Daniela recebe os benefícios do Bruno (incluindo `auxílio home office`, que ela não tem).

## Causa

Uma resposta montada com dados do colaborador só é verdade para ele, e só enquanto o `hr-fake` não muda; mesmo assim ela é tratada como reaproveitável.

- `app/assistant/main.py:74-76`: quando `hr.is_personal(question)`, o contexto ganha os dados do colaborador (`hr.get_employee`).
- `app/assistant/main.py:87-88`: a resposta, pessoal ou não, é gravada nos dois caches, com a chave só da pergunta (`app/assistant/cache.py:15-16`).
- `app/assistant/main.py:61-72`: a consulta aos caches acontece antes de saber se a pergunta é pessoal, então o dado de uma pessoa volta para outra (e o dado velho volta para a mesma pessoa).

## Correção

- ADR: [0001 — Chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md)
- O que mudou: resposta montada com dados do colaborador não é lida nem gravada em cache (`app/assistant/main.py`, variável `personal`); o saldo vem do `hr-fake` a cada pergunta.

## Itens da suíte

- `inc02-saldo-ana-e-carlos`
- `inc02-saldo-atualizado-no-hr`
- `inc02-beneficios-de-outra-pessoa`
