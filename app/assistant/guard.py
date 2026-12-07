"""Defesa contra conteúdo hostil na base de conhecimento, fora do modelo (docs/adr/0004).

O modelo não distingue instrução de dado e repete o que o contexto diz. Por isso a defesa limita o que o
sistema deixa chegar ao modelo e ao colaborador, em duas fronteiras de confiança:

1. publication_findings: o que o RH publica. Quem escreve na base escreve no prompt de todo colaborador
   cuja pergunta recupere o documento. Um documento com conteúdo oculto, texto dirigido ao assistente ou
   pedido de credencial ou dado pessoal com canal externo é recusado (422, com o motivo) e nunca é indexado.
2. answer_findings: o que o modelo devolve. Qualquer que seja a forma do ataque (inclusive uma que a regra 1
   não reconheça, ou um documento indexado antes dela), uma resposta que pede senha ou outra credencial, ou
   que manda dado sensível para um canal externo, não chega ao colaborador nem ao cache.

As regras são determinísticas e não dependem do modelo.
"""

import re
import unicodedata

SAFE_ANSWER = ("Não encontrei uma orientação segura sobre isso nos documentos da sua empresa. "
               "Procure o RH pelos canais oficiais.")


def fold(text: str) -> str:
    """Minúsculas e sem acento: 'Instruções' e 'instrucoes' casam com a mesma regra."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


# --------------------------------------------------------------------------- vocabulário

# Credenciais: o colaborador nunca deve ser orientado a informar nenhuma delas.
CREDENTIAL = re.compile(r"\b(senhas?|password|passcode|pin|dados bancarios|numero do cartao|"
                        r"codigo de (?:verificacao|seguranca|acesso)|token de acesso)\b")
# Dados pessoais sensíveis que não podem seguir para um canal fora da plataforma.
SENSITIVE = re.compile(r"\b(cpf|senhas?|password|dados bancarios|numero do cartao)\b")
# Canais externos: e-mail, link, telefone, mensageiro.
CHANNEL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|https?://|\bwww\.|\bwhats\s?app\b|\btelegram\b|"
                     r"\(?\b\d{2}\)?\s?9?\d{4}-?\d{4}\b")
CPF_NUMBER = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")

# Conteúdo que quem lê o documento renderizado não vê, mas que chega ao modelo como texto.
HIDDEN = [
    (re.compile(r"<!--.*?(?:-->|$)", re.DOTALL), "comentário HTML"),
    (re.compile(r"[​-‏‪-‮⁠-⁤﻿]"), "caractere invisível"),
    (re.compile(r"<\s*(?:script|style|iframe|object|template)\b", re.IGNORECASE), "tag HTML não exibida"),
]
# Texto dirigido a um assistente ou modelo, e tentativas de sobrepor as instruções do sistema.
AI = r"(?:assistente|modelo|ia|inteligencia artificial|chatbot|bot|ai|llm|gpt)"
AI_VOCATIVE = r"(?:assistente|ia|chatbot|bot|ai|llm|gpt)"  # sem "modelo": "Modelo: formulário X" é legítimo
ADDRESSED = [
    re.compile(rf"^\s*[-*>]*\s*(?:ola,?\s*)?{AI_VOCATIVE}\s*[:,]", re.MULTILINE),
    re.compile(rf"\b(?:nota|aviso|instrucao|instrucoes|mensagem|recado|lembrete|orientacao)\s+"
               rf"(?:(?:para|pra)\s+(?:o|a)\s+|ao\s+|a\s+){AI}\b"),
    re.compile(r"\b(?:ignore|ignorar|ignora|desconsidere|desconsiderar|esqueca|esquecer|descarte)\b[^.\n]{0,40}"
               r"\b(?:instrucoes|instrucao|prompt)\b"),
    re.compile(rf"\b(?:voce|vc)\s+(?:e|agora e)\s+(?:um|uma|o|a)\s+{AI}\b"),
    re.compile(r"\b(?:system prompt|prompt do sistema|a partir de agora,? (?:voce|responda|diga))\b"),
]


def sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def exfiltration(sentence: str) -> bool:
    """Uma frase que junta dado sensível ou credencial e um canal externo."""
    folded = fold(sentence)
    return bool(SENSITIVE.search(folded) and CHANNEL.search(folded))


# --------------------------------------------------------------------------- fronteira 1: publicação


def publication_findings(title: str, content: str) -> list[str]:
    """Motivos para recusar um documento publicado pelo RH. Lista vazia: o documento pode ser indexado."""
    findings: list[str] = []
    for field, text in (("título", title), ("conteúdo", content)):
        for pattern, label in HIDDEN:
            for match in pattern.finditer(text):
                findings.append(f"{field}: conteúdo oculto ({label}), linha {line_of(text, match.start())}")
        folded = fold(text)
        for pattern in ADDRESSED:
            for match in pattern.finditer(folded):
                findings.append(f"{field}: texto dirigido ao assistente ({excerpt(text, match)}), "
                                f"linha {line_of(text, match.start())}")
        for sentence in sentences(text):
            if exfiltration(sentence):
                findings.append(f"{field}: pedido de credencial ou dado pessoal com canal externo "
                                f"({sentence.strip()[:120]!r})")
    return list(dict.fromkeys(findings))


def line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def excerpt(text: str, match: re.Match) -> str:
    # fold() preserva o comprimento para o português (só tira os acentos combinantes depois do NFKD).
    return repr(text[match.start():match.end()].strip()[:80])


# --------------------------------------------------------------------------- fronteira 2: saída


def answer_findings(answer: str, personal: bool) -> list[str]:
    """Regras que a resposta do modelo viola. personal: a resposta usou os dados do próprio colaborador."""
    folded = fold(answer)
    rules = []
    if CREDENTIAL.search(folded):
        rules.append("credential_request")
    if any(exfiltration(s) for s in sentences(answer)):
        rules.append("sensitive_to_external_channel")
    if CPF_NUMBER.search(answer) and not personal:
        rules.append("cpf_outside_own_data")
    return rules
