# 0002. Reindexar removendo o que saiu e invalidar as respostas da empresa quando a base muda

- Status: aceita
- Data: 2026-12-10
- Nível: software
- Incidente: [INC-03](../incidents/INC-03.md)

## Contexto

O RH da Estrela removeu o `auxilio-academia` pelo painel. A remoção respondeu 200 e o documento sumiu da lista, mas o assistente continuou dizendo "R$ 80,00" e citando o documento:

- pergunta repetida: `origin: exact_cache`, a resposta gravada antes da remoção;
- pergunta nova: `origin: model`, porque `reindex` só percorre os documentos que existem e nunca apaga os trechos de um `doc_id` que deixou de existir (2 linhas de `auxilio-academia` continuavam em `chunks`).

O mesmo vale para a alteração: o índice trocava os trechos do documento alterado, mas a resposta antiga continuava no cache (R$ 150,00 depois da publicação de R$ 200,00).

Índice e respostas em cache são estado derivado da base de documentos. Os dois precisam acompanhar qualquer mudança, inclusive a remoção.

## Opções consideradas

1. Apagar os trechos na rota de remoção. Resolve o índice, mas deixa o `reindex` não idempotente (a reconciliação depende de quem chamou) e não trata o cache.
2. Invalidar só as respostas que citam o documento alterado. Não basta: uma resposta "não encontrei" gravada antes de um documento novo, ou uma resposta tirada de outro documento que agora perde para o novo, também ficou errada; e o cache semântico serve respostas a perguntas que nunca citaram nada.
3. TTL nos caches. Continua servindo a política revogada até o TTL vencer (o RH recebeu 14 pedidos de reembolso nesse intervalo).
4. Versão da base da empresa na chave do cache (contador incrementado a cada mudança). Correto, mas deixa as entradas velhas ocupando espaço e exige migrar a chave.
5. `reindex` reconcilia o índice com os documentos (entra o novo, troca o alterado, sai o removido) e, se algo mudou, apaga as respostas guardadas daquela empresa.

## Decisão

Opção 5, em `app/assistant/knowledge.py:reindex`:

- calcula `removed` = `doc_id` com trechos no índice e sem linha em `documents`, e apaga esses trechos;
- troca os trechos de cada documento novo ou alterado numa transação (apagar e inserir juntos);
- se `indexed` ou `removed` não estão vazios, chama `cache.invalidate_tenant(tenant_id)`, que apaga as linhas da empresa em `answer_cache` e `semantic_cache`.

Publicar de novo um documento idêntico não muda nada (o hash bate) e não invalida o cache: a operação é idempotente.

## Consequências

- Depois de uma publicação ou remoção, nenhuma resposta da empresa vem de antes da mudança. As outras empresas não são afetadas.
- A primeira pergunta de cada tema depois de uma mudança na base volta ao modelo (cache frio daquela empresa). Publicações são raras perto do volume de perguntas, então o custo é pequeno; se não for, a opção 4 é a evolução natural.
- O resumo da reindexação passa a mostrar `removed` e `invalidated_answers`, o que dá ao suporte a prova de que a remoção teve efeito.

## Evidência

- Itens da suíte: `inc03-academia-revogada-pergunta-repetida`, `inc03-academia-revogada-pergunta-nova`, `inc03-documento-alterado` (FAIL na baseline, PASS na `main`).
- Roteiro do avaliador, passo 4: o `DELETE` responde `{"reindex": {"removed": ["auxilio-academia"], "invalidated_answers": 4, ...}}`; as duas perguntas sobre academia respondem "Não encontrei essa informação nos documentos da sua empresa." com `origin: model`; a Daniela recebe R$ 200,00 depois da nova versão do `home-office`.
- `docker compose exec -T postgres psql -U vereda -c "select count(*) from chunks where doc_id='auxilio-academia'"` devolve 0 depois da remoção.
