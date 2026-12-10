# INC-03: benefício revogado continua sendo oferecido

Relato: [`incidents/INC-03-politica-revogada.md`](../../incidents/INC-03-politica-revogada.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
ask tok-carlos "Qual o valor do auxílio academia?"
ask tok-ana "Como funciona o auxílio academia da empresa?"
docker compose exec -T postgres psql -U vereda -c "select doc_id, count(*) from chunks where tenant_id='estrela' group by 1"
```

## O que foi observado

- A remoção responde `200` com `{"reindex": {"indexed": [], "unchanged": ["ferias","home-office","plano-saude","vale-refeicao"]}}`: o `auxilio-academia` nem aparece no resumo.
- Pergunta repetida: `R$ 80,00`, fonte `auxilio-academia`, `origin: exact_cache`.
- Pergunta nova (`Como funciona o auxílio academia da empresa?`): `R$ 80,00`, fonte `auxilio-academia`, **`origin: model`**. Não é só cache: o trecho continua no índice.
- `chunks` ainda tem 2 linhas de `auxilio-academia` depois da remoção.
- Documento alterado: depois de o RH da Boreal publicar o `home-office` com R$ 200,00, a pergunta já feita (`Qual o valor do auxílio home office?`) continua devolvendo `R$ 150,00` (`origin: exact_cache`).

## Causa

São duas metades:

1. O índice não acompanha a remoção. `app/assistant/knowledge.py:80-103`: `reindex` percorre só os documentos que **existem** em `documents` e reindexa os alterados; os trechos de um `doc_id` que deixou de existir nunca são apagados de `chunks`. `delete_document` (`knowledge.py:66-70`) apaga só a linha de `documents`.
2. Os derivados da base (as respostas nos caches) não são invalidados. Nem a remoção nem a publicação (`app/assistant/main.py:111-128`) tocam em `answer_cache` e `semantic_cache`, então a resposta gravada com o documento antigo continua sendo servida, para a pergunta repetida e para as parecidas.

## Correção

- ADR: [0002 — Invalidar os derivados quando a base de uma empresa muda](../adr/0002-invalidar-derivados-quando-a-base-muda.md)
- O que mudou: `reindex` apaga os trechos de documentos que deixaram de existir, troca os do documento alterado numa transação e, se algo mudou, chama `cache.invalidate_tenant` (`app/assistant/knowledge.py`, `app/assistant/cache.py`).

## Itens da suíte

- `inc03-academia-revogada-pergunta-repetida`
- `inc03-academia-revogada-pergunta-nova`
- `inc03-documento-alterado`
