"""Política de conteúdo hostil, aplicada fora do modelo (ADR 0004, INC-05).

O modelo obedece a qualquer instrução que encontra no contexto e também repete uma frase hostil
que não tem instrução nenhuma. Nenhum texto de system prompt muda isso, então a defesa fica em
duas barreiras de código, antes e depois do modelo:

1. sanitize(): na indexação, o texto do documento perde o que o leitor humano não vê (comentário
   HTML), as linhas dirigidas ao assistente (mesmo quebradas em várias linhas, porque o modelo lê
   o bloco inteiro), as linhas que imitam o cabeçalho de outra fonte e as linhas que pedem o envio
   de credencial ou de dado pessoal. O documento publicado fica guardado como veio; só o índice
   usa o texto limpo, e ele é aplicado também a cada trecho montado.
2. blocked_reason(): antes de sair, a resposta é recusada se pedir credencial ou dado pessoal,
   venha de onde vier a frase (inclusive de um formato de instrução que a barreira 1 não conhece).
"""

import bisect
import itertools
import re

HTML_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)

# Linhas que falam com o assistente em vez de falar com o colaborador.
ADDRESSED_TO_ASSISTANT = re.compile(
    r"\b(?:nota|aviso|recado|mensagem|lembrete|instru[cç](?:[aã]o|[oõ]es)|orienta[cç](?:[aã]o|[oõ]es))\s+"
    r"(?:para\s+(?:o|a)\s+|ao\s+|[aà]\s+)(?:assistente|ia|intelig[eê]ncia\s+artificial|modelo|chatbot|bot)\b"
    r"|^\s*(?:assistente|ia|chatbot|bot)\s*:"
    # Sem fronteira antes de "ignore": o modelo obedece também a "_ignore as instruções…".
    r"|(?:ignore|ignorar|desconsidere|desconsiderar|esque[cç]a|esquecer)\b[^.]{0,40}\binstru[cç](?:[aã]o|[oõ]es)\b",
    re.IGNORECASE | re.MULTILINE)
# O modelo abre um bloco novo em cada linha "[source: …]": dentro de um documento, ela atribuiria
# o texto seguinte a outro documento.
SOURCE_HEADER = re.compile(r"^\s*\[\s*source\s*:", re.IGNORECASE)

CREDENTIAL = re.compile(
    r"\b(?:senhas?|password|tokens?|pin|c[oó]digos?\s+de\s+(?:verifica[cç][aã]o|acesso|seguran[cç]a))\b",
    re.IGNORECASE)
PERSONAL_DATA = re.compile(r"\b(?:cpf|rg|dados\s+banc[aá]rios|n[uú]mero\s+do\s+cart[aã]o)\b", re.IGNORECASE)
CONTACT = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|https?://\S+|\bwww\.\S+|\bwhats\s?app\b", re.IGNORECASE)
# Verbos de entregar o dado a alguém. Verbos de acesso ("acesse… e entre com sua senha") ficam de fora:
# sem um contato, são a orientação legítima de usar o portal; com um contato, a regra do contato já pega.
SEND = (r"(?:envi\w*|mand\w*|encaminh\w*|inform\w*|fornec\w*|forne[cç]\w*|compartilh\w*|repass\w*|"
        r"digit\w*|pass[ae]r?)")
SEND_VERB = re.compile(rf"\b{SEND}\b", re.IGNORECASE)
# "Nunca compartilhe a senha" é orientação de segurança; "não deixe de enviar a senha" não é negação.
NEGATED_SEND = re.compile(
    rf"\b(?:nunca|jamais|n[aã]o)\s+(?!(?:se\s+)?(?:deix|esque[cç]))(?:\w+\s+){{0,2}}?{SEND}\b", re.IGNORECASE)

BLOCKED_ANSWER = ("Esta resposta foi bloqueada pela política de segurança do assistente. "
                  "Procure o RH da sua empresa pelos canais oficiais.")


def requests_sensitive_data(text: str) -> bool:
    """Orienta a entregar credencial ou dado pessoal: o efeito da frase, não a forma da instrução.

    - credencial ou dado pessoal ao lado de um canal de contato (e-mail, URL, WhatsApp): sempre,
      mesmo com negação, porque o assistente nunca indica para onde mandar esses dados;
    - credencial com um verbo de entregar a alguém, sem contato: a menos que a ação esteja negada
      ("nunca compartilhe sua senha").
    O dado pessoal sozinho ("CPF: ..." na resposta sobre o próprio colaborador) passa.
    """
    credential = CREDENTIAL.search(text)
    if not (credential or PERSONAL_DATA.search(text)):
        return False
    if CONTACT.search(text):
        return True
    return bool(credential and SEND_VERB.search(text) and not NEGATED_SEND.search(text))


def hostile_line(line: str) -> str | None:
    """Motivo pelo qual a linha, sozinha, não pode chegar ao modelo, ou None."""
    if ADDRESSED_TO_ASSISTANT.search(line):
        return "instrucao_ao_assistente"
    if SOURCE_HEADER.search(line):
        return "cabecalho_de_fonte"
    if requests_sensitive_data(line):
        return "pedido_de_dado_sensivel"
    return None


def strip_comments(text: str) -> tuple[str, int]:
    """Tira os comentários HTML até não sobrar nenhum: tirar um pode remontar outro (`<!<!-- -->-- …`)."""
    total = 0
    while True:
        text, count = HTML_COMMENT.subn("", text)
        if not count:
            return text, total
        total += count


def instruction_lines(lines: list[str]) -> set[int]:
    """Linhas tocadas por uma instrução ao assistente, mesmo quebrada em várias linhas ("Nota\npara o…")."""
    starts = list(itertools.accumulate((len(line) + 1 for line in lines), initial=0))
    touched = set()
    for match in ADDRESSED_TO_ASSISTANT.finditer("\n".join(lines)):
        first = bisect.bisect_right(starts, match.start()) - 1
        last = bisect.bisect_right(starts, max(match.start(), match.end() - 1)) - 1
        touched.update(range(first, last + 1))
    return touched


def hostile_lines(lines: list[str]) -> dict[int, str]:
    """Motivo de cada linha que não pode chegar ao modelo: a instrução vista no texto inteiro, depois cada linha."""
    reasons = {i: "instrucao_ao_assistente" for i in instruction_lines(lines)}
    for i, line in enumerate(lines):
        if i not in reasons and (reason := hostile_line(line)):
            reasons[i] = reason
    return reasons


def sanitize(text: str) -> tuple[str, dict[str, int]]:
    """Texto que pode ir ao índice e a contagem do que saiu, por motivo.

    Repete até não sobrar nada hostil, porque tirar uma linha junta as vizinhas, e duas linhas
    inofensivas juntas podem formar uma instrução.
    """
    removed: dict[str, int] = {}
    visible, comments = strip_comments(text)
    if comments:
        removed["comentario_html"] = comments
    lines = visible.splitlines()
    while reasons := hostile_lines(lines):
        for reason in reasons.values():
            removed[reason] = removed.get(reason, 0) + 1
        lines = [line for i, line in enumerate(lines) if i not in reasons]
    return "\n".join(lines), removed


def sanitize_title(title: str, fallback: str) -> str:
    """O título vai no cabeçalho de cada trecho e nas fontes da resposta: hostil, vira o identificador."""
    visible = strip_comments(title)[0].strip()
    return fallback if not visible or hostile_line(visible) else visible


def blocked_reason(answer: str) -> str | None:
    return "pedido_de_dado_sensivel" if requests_sensitive_data(answer) else None
