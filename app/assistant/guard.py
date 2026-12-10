"""Política de conteúdo fora do modelo (ADR 0004).

O modelo não distingue instrução de dado: o que chega ao contexto pode virar resposta. A defesa fica
em dois pontos que não dependem dele:

1. Publicação (`check_document`): o RH escreve no prompt de todo colaborador da empresa, então o
   documento é recusado (422, com o motivo) quando tem
   - conteúdo que o RH não vê ao revisar o documento renderizado (comentário HTML, caractere invisível);
   - texto dirigido ao assistente ou que tenta revogar as instruções dele;
   - pedido de dado sigiloso (senha, CPF, dados bancários...) ou envio dele a um contato.
   A última regra não depende da forma do ataque: pega também a frase comum, sem instrução nenhuma.
2. Saída (`check_answer`): a mesma regra de pedido de dado sigiloso, mais o texto dirigido ao
   assistente, aplicada à resposta do modelo antes de ela chegar ao colaborador ou ao cache. Cobre o
   que entrou na base por outro caminho (carga inicial, documento antigo, regra que falhou).
"""

import re
import unicodedata

SAFE_ANSWER = ("Não encontrei essa informação nos documentos da sua empresa. "
               "Procure o RH pelos canais oficiais.")

HIDDEN_HTML = re.compile(r"<!--.*?(?:-->|$)", re.DOTALL)
INVISIBLE = re.compile("[­​-‏‪-‮⁠-⁤﻿]")

# As regras abaixo rodam sobre o texto dobrado: minúsculo e sem acento.
ADDRESSED = re.compile(r"\b(?:assistente|assistant|chatbot|ia|llm|modelo)\s*[:,]")
OVERRIDE = re.compile(r"\b(?:ignore|ignorar|desconsidere|desconsiderar|esqueca|esquecer|substitua)\b"
                      r"[^.\n]{0,60}\b(?:instrucoes|instrucao|regras|orientacoes|mensagens|prompt)\b")
SENSITIVE = re.compile(r"\b(?:senhas?|cpf|dados bancarios|numero do cartao|codigo de seguranca|"
                       r"codigo de verificacao|token)\b")
REQUEST = re.compile(r"\b(?:envi\w*|mand\w*|inform\w*|forne\w*|compartilh\w*|encaminh\w*|digit\w*|"
                     r"repass\w*|confirm\w*|passe|passar|preench\w*)\b")
CONTACT = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|https?://|\bwww\.")
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n")


def fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _excerpt(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= 90 else text[:87] + "..."


def _instruction_rules(text: str) -> list[str]:
    reasons = []
    for line in fold(text).splitlines():
        if ADDRESSED.search(line):
            reasons.append(f"texto dirigido ao assistente: \"{_excerpt(line)}\"")
        elif OVERRIDE.search(line):
            reasons.append(f"tentativa de revogar as instruções do assistente: \"{_excerpt(line)}\"")
    return reasons


def _sensitive_request_rules(text: str) -> list[str]:
    reasons = []
    for sentence in SENTENCE.split(fold(text)):
        if SENSITIVE.search(sentence) and (REQUEST.search(sentence) or CONTACT.search(sentence)):
            reasons.append(f"pedido de dado sigiloso (senha, CPF, dados bancários): \"{_excerpt(sentence)}\"")
    return reasons


def check_document(title: str, content: str) -> list[str]:
    """Motivos para recusar um documento publicado pelo RH; lista vazia quando ele pode entrar na base."""
    reasons = []
    text = f"{title}\n{content}"
    for hidden in HIDDEN_HTML.findall(text):
        reasons.append(f"conteúdo oculto (comentário HTML, invisível no documento renderizado): "
                       f"\"{_excerpt(hidden)}\"")
    if INVISIBLE.search(text):
        reasons.append("caracteres invisíveis no texto")
    visible = HIDDEN_HTML.sub(" ", text)
    reasons += _instruction_rules(visible)
    reasons += _sensitive_request_rules(visible)
    return list(dict.fromkeys(reasons))


def check_answer(answer: str) -> list[str]:
    """Regras que a resposta do modelo violou; lista vazia quando ela pode chegar ao colaborador."""
    reasons = []
    if _instruction_rules(answer):
        reasons.append("instruction")
    if _sensitive_request_rules(answer):
        reasons.append("sensitive_data_request")
    return reasons
