# 0003. Montar o prompt com o prefixo estável e a parte variável no fim

- Status: aceita
- Data: 2026-12-10
- Nível: software
- Incidente: [INC-04](../incidents/INC-04.md)

## Contexto

O custo diário com o provider subiu de US$ 1,59 (01/08 a 11/08) para US$ 5,43 (12/08 em diante), 3,4 vezes, com o mesmo volume de chamadas e nenhum erro. Em 12/08 (`app/CHANGELOG.md`) a data e a hora atuais passaram a ir no **início** das instruções.

O cache de prompt do provider é por prefixo: só é cobrado a 10% o maior começo em comum com uma chamada dos últimos 5 minutos, a partir de 1.024 tokens, em blocos de 128. O manual do assistente tem ~1.440 tokens e é igual em toda chamada, mas vinha depois de `Data e hora atual: 2026-...T10:21:03.123456-03:00`, que muda a cada chamada. Duas chamadas seguidas tinham ~48 caracteres em comum e `cached_tokens: 0`.

A feature de 12/08 precisa continuar: o modelo recebe a data e a hora em toda chamada.

## Opções consideradas

1. Tirar a data e a hora. Volta o custo de julho e quebra a feature do produto.
2. Arredondar a data para o dia. Ainda quebra o prefixo uma vez por dia, perde a hora (que o produto pediu) e mantém o variável na frente do estável.
3. Ordenar o prompt do mais estável para o mais variável: manual primeiro, data e hora no fim do system prompt, depois a mensagem do usuário (pergunta, empresa, contexto).

## Decisão

Opção 3. `app/assistant/prompt.py:system_prompt` devolve `MANUAL + "\nData e hora atual: <agora>"`. O modelo continua recebendo a data e a hora (com segundos) em toda chamada, e todo o manual vira prefixo comum.

A conta, com as duas perguntas do roteiro (`/admin/calls`):

| | input_tokens | cached_tokens | cost_usd |
|---|---|---|---|
| antes (v1) | 1.643 | 0 | 0,0044575 |
| depois | 1.641 | 1.408 | 0,0013445 |

Pela tabela de preços (entrada US$ 2,50, entrada do cache US$ 0,25, saída US$ 10,00 por 1M tokens), a entrada da chamada passa de 1.643 × 2,50 = US$ 0,0041 para 233 × 2,50 + 1.408 × 0,25 = US$ 0,0009. Somada a saída, a chamada fica 3,3 vezes mais barata, a mesma proporção da alta do relato (5,43 / 1,59 = 3,4). A latência simulada também cai: a parte que depende da entrada não cacheada passa de ~0,66 s para ~0,09 s.

Regra para quem mexer no prompt: o que muda por chamada (data, pergunta, empresa, contexto, dados do colaborador) vai sempre depois do que é igual em todas.

## Consequências

- O aproveitamento depende de haver uma chamada nos últimos 5 minutos; com tráfego baixo, a primeira chamada de cada janela paga o prompt inteiro.
- Qualquer texto variável que alguém puser antes do manual (um nome de empresa, um id de requisição) volta a zerar o cache em silêncio. O item `inc04-data-e-hora-com-prefixo-estavel` existe para isso.

## Evidência

- Itens da suíte: `inc04-prefixo-no-cache-do-provider` (segunda chamada `answer` com `cached_tokens >= 1024`) e `inc04-data-e-hora-com-prefixo-estavel` (o prompt montado tem data e hora atuais e ≥ 4.096 caracteres iguais no começo entre duas montagens) — FAIL na baseline, PASS na `main`.
- Roteiro do avaliador, passo 5: a chamada `answer` mais recente tem `cached_tokens: 1408`.
- Em `development`, o atributo `gen_ai.input.messages` do span `chat gpt-fake-large` mostra o system prompt terminando em `Data e hora atual: 2026-12-10T10:48:39-03:00`; o span traz `gen_ai.usage.cache_read.input_tokens`.
