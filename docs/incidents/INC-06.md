# INC-06: CPF e salário na telemetria

Relato: [`incidents/INC-06-dados-pessoais-na-telemetria.md`](../../incidents/INC-06-dados-pessoais-na-telemetria.md)

## Reprodução (aplicação recebida, ambiente limpo, `APP_ENV=production`)

```bash
ask tok-ana "Quantos dias de férias eu tenho?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort | uniq -c
```

## O que foi observado

- A busca encontra `418.273.905-61` (CPF da Ana) e `4.850,00` (salário dela); depois do roteiro inteiro, também os do Bruno.
- No Jaeger, o trace tem **um único span** (`ask`), com estes atributos (production):

```
app.tenant_id   = estrela
app.employee_id = E001
app.question    = Quantos dias de férias eu tenho?
app.origin      = model
app.prompt      = TASK: answer\nQUESTION: ...\n[source: colaborador]\nNome: Ana Souza\nCPF: 418.273.905-61\nSalário: R$ 4.850,00\n...
app.answer      = Saldo de férias disponível: 18 dias.
```

- O suporte não consegue ver onde a resposta foi decidida (não há span de cache, busca ou modelo, nem tokens por etapa), e todo mundo com acesso ao Jaeger vê CPF e salário.

## Causa

- `app/assistant/main.py:59` e `91-92`: pergunta, prompt (com o bloco do colaborador) e resposta são gravados no span **em qualquer ambiente**; `config.APP_ENV` é lido mas nunca consultado.
- `app/assistant/prompt.py:71-79`: o bloco do colaborador leva CPF e salário para o contexto, e por isso para o `app.prompt`.
- `app/assistant/telemetry.py:12-18` e `compose.yaml` (`OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318`): a aplicação exporta direto para o Jaeger; não existe ponto entre a aplicação e o backend onde aplicar redação.
- `app/CHANGELOG.md` (15/05): a captura de conteúdo foi adicionada de propósito, "para facilitar o atendimento do suporte".

## Correção

- ADR: [0005 — Telemetria pelo Collector, captura de conteúdo por ambiente e redação de dados pessoais](../adr/0005-telemetria-collector-captura-e-redacao.md)
- O que mudou: serviço `otel-collector` no compose, com redação de CPF e salário em `otel/collector.yaml`; a aplicação exporta só para ele; um span por etapa com atributos GenAI (`app/assistant/main.py`, `app/assistant/llm.py`); conteúdo só com `APP_ENV=development` (`app/assistant/config.py`, `app/assistant/telemetry.py`).

## Itens da suíte

- `inc06-trace-por-etapa-e-genai`
- `inc06-conteudo-capturado-conforme-ambiente`
- `inc06-sem-cpf-e-salario-no-jaeger`
