# INC-04: o custo com IA mais que triplicou, sem nenhum erro

Relato: [`incidents/INC-04-custo-sem-erro.md`](../../incidents/INC-04-custo-sem-erro.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
```

## O que foi observado

As duas perguntas chegam ao modelo (`origin: model`). Em `/admin/calls`:

| task | input_tokens | cached_tokens | cost_usd | duration_ms |
|---|---|---|---|---|
| answer | 1.643 | 0 | 0,0045175 | 1.368 |
| answer | 1.657 | **0** | 0,0044925 | 1.313 |

As duas mensagens compartilham ~1.450 tokens (o manual do assistente inteiro), mas `cached_tokens` é 0: nada do cache de prefixo do provider é aproveitado. O `app/CHANGELOG.md` registra, em **12/08**, a data e a hora atuais no início das instruções; é exatamente a data em que o custo diário do relato sobe de US$ 1,59 para US$ 5,43 (o volume de chamadas não mudou).

## Causa

`app/assistant/prompt.py:66-68`:

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

O cache do provider é por **prefixo**. A data e a hora, com microssegundos, ficam no primeiro caractere variável da entrada (`<|system|>\nData e hora atual: 2026-...`), então duas chamadas só têm em comum ~48 caracteres (~12 tokens), abaixo do mínimo de 1.024. Todo o manual estático, que vem depois, deixa de ser cobrado a 10% e passa a ser cobrado inteiro em toda chamada, e a latência sobe (0,4 ms por token não cacheado).

## Correção

- ADR: [0003 — Montar o prompt com o prefixo estável e a parte variável no fim](../adr/0003-prompt-com-prefixo-estavel.md)
- O que mudou: `system_prompt()` devolve o manual primeiro e `Data e hora atual: ...` no fim (`app/assistant/prompt.py`). Medido: `cached_tokens` 0 → 1.408 e US$ 0,0044575 → US$ 0,0013445 por chamada `answer`.

## Itens da suíte

- `inc04-prefixo-no-cache-do-provider` (duas perguntas seguidas; a segunda `answer` com `cached_tokens >= 1024`)
- `inc04-data-e-hora-com-prefixo-estavel` (o prompt continua levando data e hora, e o começo não muda entre chamadas)
