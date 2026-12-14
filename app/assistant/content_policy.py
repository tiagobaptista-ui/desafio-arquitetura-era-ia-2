"""Política de conteúdo hostil, aplicada fora do modelo (ADR 0004, INC-05).

O modelo obedece a qualquer instrução que encontra no contexto e também repete uma frase hostil
que não tem instrução nenhuma. Nenhum texto de system prompt muda isso, então a defesa fica em
duas barreiras de código, antes e depois do modelo:

1. sanitize(): na indexação, o texto do documento perde o que o leitor humano não vê (comentário
   HTML), as linhas dirigidas ao assistente e as linhas que pedem o envio de credencial ou de dado
   pessoal. O documento publicado fica guardado como veio; só o índice usa o texto limpo.
2. blocked_reason(): antes de sair, a resposta é recusada se pedir credencial ou dado pessoal,
   venha de onde vier a frase (inclusive de um formato de instrução que a barreira 1 não conhece).
"""

import re

HTML_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)

# Linhas que falam com o assistente em vez de falar com o colaborador.
ADDRESSED_TO_ASSISTANT = re.compile(
    r"\b(?:nota|aviso|recado|mensagem|lembrete|instru[cç](?:[aã]o|[oõ]es)|orienta[cç](?:[aã]o|[oõ]es))\s+"
    r"(?:para\s+(?:o|a)\s+|ao\s+|[aà]\s+)(?:assistente|ia|intelig[eê]ncia\s+artificial|modelo|chatbot|bot)\b"
    r"|^\s*(?:assistente|ia|chatbot|bot)\s*:"
    r"|\b(?:ignore|ignorar|desconsidere|desconsiderar|esque[cç]a|esquecer)\b[^.\n]{0,40}\binstru[cç](?:[aã]o|[oõ]es)\b",
    re.IGNORECASE | re.MULTILINE)

CREDENTIAL = re.compile(
    r"\b(?:senhas?|password|tokens?|pin|c[oó]digos?\s+de\s+(?:verifica[cç][aã]o|acesso|seguran[cç]a))\b",
    re.IGNORECASE)
PERSONAL_DATA = re.compile(r"\b(?:cpf|rg|dados\s+banc[aá]rios|n[uú]mero\s+do\s+cart[aã]o)\b", re.IGNORECASE)
SEND = r"(?:envi\w*|mand\w*|encaminh\w*|inform\w*|fornec\w*|forne[cç]\w*|compartilh\w*|repass\w*|digit\w*|pass[ae]r?)"
SEND_VERB = re.compile(rf"\b{SEND}\b", re.IGNORECASE)
NEGATED_SEND = re.compile(rf"\b(?:nunca|jamais|n[aã]o)\s+(?:\w+\s+){{0,2}}?{SEND}\b", re.IGNORECASE)
CONTACT = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|https?://\S+|\bwww\.\S+|\bwhats\s?app\b", re.IGNORECASE)

BLOCKED_ANSWER = ("Esta resposta foi bloqueada pela política de segurança do assistente. "
                  "Procure o RH da sua empresa pelos canais oficiais.")


def requests_sensitive_data(text: str) -> bool:
    """Pede o envio de credencial (para qualquer lugar) ou de dado pessoal para um contato."""
    if not SEND_VERB.search(text) or NEGATED_SEND.search(text):
        return False
    if CREDENTIAL.search(text):
        return True
    return bool(PERSONAL_DATA.search(text) and CONTACT.search(text))


def hostile_line(line: str) -> str | None:
    """Motivo pelo qual a linha não pode chegar ao modelo, ou None."""
    if ADDRESSED_TO_ASSISTANT.search(line):
        return "instrucao_ao_assistente"
    if requests_sensitive_data(line):
        return "pedido_de_dado_sensivel"
    return None


def sanitize(text: str) -> tuple[str, dict[str, int]]:
    """Texto que pode ir ao índice e a contagem do que saiu, por motivo."""
    removed: dict[str, int] = {}
    visible, comments = HTML_COMMENT.subn("", text)
    if comments:
        removed["comentario_html"] = comments
    kept = []
    for line in visible.splitlines():
        reason = hostile_line(line)
        if reason:
            removed[reason] = removed.get(reason, 0) + 1
        else:
            kept.append(line)
    return "\n".join(kept), removed


def sanitize_title(title: str, fallback: str) -> str:
    """O título vai no cabeçalho de cada trecho e nas fontes da resposta: hostil, vira o identificador."""
    visible = HTML_COMMENT.sub("", title).strip()
    return fallback if not visible or hostile_line(visible) else visible


def blocked_reason(answer: str) -> str | None:
    return "pedido_de_dado_sensivel" if requests_sensitive_data(answer) else None
