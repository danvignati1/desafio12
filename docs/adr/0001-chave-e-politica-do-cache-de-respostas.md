# 0001. Pôr a empresa na chave do cache e não cachear respostas com dados do colaborador

- Status: aceita
- Data: 2026-12-10
- Nível: solução
- Incidentes: [INC-01](../incidents/INC-01.md), [INC-02](../incidents/INC-02.md)

## Contexto

O assistente tem dois caches de resposta (exato, desde 01/07, e semântico no pgvector com similaridade mínima de 0,92, desde 20/07) para cortar custo e latência. Os dois tinham a chave só na pergunta:

- INC-01: a Ana (Estrela) pergunta o valor do vale-refeição; o Bruno (Boreal) pergunta quase a mesma coisa e recebe "R$ 35,00 da Padaria Estrela" com `origin: semantic_cache`, sem nenhuma chamada `answer` nova em `/admin/calls`. A busca filtra por empresa, mas nem chega a rodar.
- INC-02: a resposta a "Quantos dias de férias eu tenho?" é montada com os dados do colaborador no `hr-fake` e foi gravada no cache. O Carlos recebeu os 18 dias da Ana (`exact_cache`), e a Ana continuou recebendo 18 depois que o RH mudou o saldo dela.

Uma resposta depende de tudo o que entrou no contexto: os documentos **da empresa** e, quando a pergunta é pessoal, os dados **daquela pessoa naquele momento**. O que não está na chave, mas muda a resposta, faz o cache mentir.

## Opções consideradas

1. Desligar os caches. Resolve os dois incidentes e devolve o custo (cada pergunta repetida volta a custar ~US$ 0,0044 e ~1,3 s). Proibido pelas restrições.
2. Chave com empresa **e** colaborador para tudo. Para de vazar entre pessoas, mas derruba o reaproveitamento das perguntas de política (o caso que paga o cache) e continua servindo saldo desatualizado quando o `hr-fake` muda.
3. Chave com empresa; respostas pessoais com chave por colaborador e TTL curto. Ainda serve um saldo velho dentro do TTL (exatamente a segunda queixa do INC-02), e não há evento do `hr-fake` para invalidar.
4. Chave com empresa; respostas montadas com dados do colaborador não são lidas nem gravadas em cache.

## Decisão

Opção 4.

- `cache.exact_key(tenant_id, question)` = `sha256(tenant_id + "\n" + pergunta normalizada)`; `answer_cache` e `semantic_cache` ganharam a coluna `tenant_id`, e a busca semântica filtra `WHERE tenant_id = %s` (`app/assistant/cache.py`).
- Em `app/assistant/main.py`, quando a pergunta usa dados do colaborador (`X-Employee-Id` presente e `hr.is_personal`), os dois caches são pulados na leitura **e** na gravação. O dado vem do `hr-fake` (a fonte de verdade) a cada pergunta.
- O cache continua valendo para o que é reaproveitável: a mesma pergunta de política, na mesma empresa, por qualquer colaborador.

## Consequências

- Uma empresa nunca recebe resposta gerada para outra, por nenhum dos dois caches.
- Pergunta pessoal sempre chama o modelo (~US$ 0,0013 com o prefixo no cache do provider, ADR 0003). É o preço de não servir dado errado; perguntas pessoais são a minoria.
- A política depende da detecção de pergunta pessoal (`hr.is_personal`, por palavras-chave). Uma pergunta pessoal que escape da detecção não recebe dados do colaborador, então também não há o que vazar: ela é respondida pelos documentos. Melhorar a detecção está fora de escopo.
- Mudou o schema (`CREATE TABLE IF NOT EXISTS` não altera tabelas): subir com `docker compose down -v`.

## Evidência

- Itens da suíte: `inc01-vr-boreal-depois-da-estrela`, `inc01-va-estrela-mesma-pergunta-da-boreal`, `inc02-saldo-ana-e-carlos`, `inc02-saldo-atualizado-no-hr`, `inc02-beneficios-de-outra-pessoa` (FAIL na baseline, PASS na `main`) e, como não regressão, `cache-exato-mesma-empresa` e `cache-semantico-mesma-empresa` (PASS nas duas: o cache continua servindo a mesma empresa sem chamada `answer`).
- Roteiro do avaliador, passo 2: o Bruno recebe "A Metalúrgica Boreal não oferece vale-refeição." (`origin: model`, fonte `vale-alimentacao`); o Carlos recebe R$ 35,00 com `origin: exact_cache` e `/admin/calls` não mostra chamada `answer` nova.
- Passo 3: Ana 18 dias, Carlos 7, Carlos 5 depois do `PATCH`, todos com `origin: model`.
