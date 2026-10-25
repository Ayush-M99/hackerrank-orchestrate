"""Does the request text authorize deletion?

Explicit negations and non-deletion actions (correct, export, access, opt-out, reset...) in
the dataset's languages mark a request NON_DELETION; deletion verbs (including follow-ups such
as "confirm the profile is gone") mark it DELETION. A text with neither signal is not treated as
authorising deletion (fail closed -> NOT_APPLICABLE).
"""
from __future__ import annotations

import re

# Explicit statements that the person is NOT asking for deletion, or wants to keep the account.
NEGATIVE_PATTERNS = [
    r"not asking for (?:deletion|erasure)", r"not a request to (?:erase|delete)",
    r"(?:do not|don't|dont) (?:close|delete|remove|erase)", r"without removing",
    r"leave (?:the|my) (?:account|profile)", r"keep the account", r"continue using",
    r"still (?:use|need|want)", r"marketing lists only", r"stop the promotional",
    r"information request", r"copy of (?:the|my|last)", r"download my", r"reset(?:ting)? the login",
    r"correct it", r"misspelled", r"out of date", r"change the email",
    r"keep(?:ing)? (?:my|the) account", r"\bunsubscribe\b", r"(?:send|give|provide) me (?:an? )?(?:export|copy)",
    r"\bupdate my (?:shipping |billing |delivery )?(?:address|email|phone|name|number)",
    # es / pt / fr / de / ja / ko: "don't close/delete", "keep using", change/correct requests
    r"no (?:quiero|deseo) (?:cerrar|eliminar|borrar)", r"seguir usando", r"cambi(?:ar|en) mi",
    r"n[ãa]o (?:quero|desejo) (?:fechar|excluir|apagar)", r"continuar usando", r"alterar (?:o|meu|minha)",
    r"ne (?:pas|veux pas) (?:fermer|supprimer)", r"continuer (?:à|a) utiliser", r"modifier (?:mon|ma)",
    r"nicht (?:löschen|schließen)", r"weiter (?:nutzen|verwenden)", r"(?:ändern|aktualisieren) sie",
    r"削除しないで", r"引き続き(?:利用|使用)", r"삭제하지", r"계속 (?:사용|이용)",
    # marketing-only and access / copy requests (en, fr, es, de, pt, ja, ko)
    r"stop (?:sending|the) (?:marketing|promotional|newsletter)", r"marketing (?:emails?|messages?) only",
    r"acc[eé]der [àa] mes donn[ée]es", r"(?:recevoir|obtenir) une copie", r"copie de mes donn[ée]es",
    r"acceder a mis datos", r"copia de mis datos", r"kopie meiner daten", r"auskunft",
    r"c[óo]pia dos meus dados", r"acessar (?:os )?meus dados", r"開示", r"コピーを", r"사본", r"열람",
]

# Deletion verbs across the request languages seen in the data.
POSITIVE_PATTERNS = [
    r"\bdelet", r"\berase", r"\berasure", r"\bremov(?:e|ed|al)\b", r"\bgone\b", r"still existed", r"\bclose (?:my|this|the) account",
    r"close the account completely", r"suppression", r"supprim", r"elimin", r"exclus[aã]o", r"l[öo]sch",
    r"削除", r"삭제", r"borrad", r"apag", r"usuni", r"radera", r"slet", r"cancel(?:ar|la) (?:mi )?cuenta",
]


def rule_intent(text: str) -> tuple[str, str]:
    """Return (label, reason). label in {DELETION, NON_DELETION, UNSURE}."""
    t = text.lower()
    neg = [p for p in NEGATIVE_PATTERNS if re.search(p, t)]
    pos = [p for p in POSITIVE_PATTERNS if re.search(p, t)]
    if neg and not pos:
        return "NON_DELETION", f"negative:{neg[0]}"
    if neg and pos:
        # e.g. "please don't delete or change anything" contains a deletion verb negated
        # More distinct deletion signals than negations ("remove any remaining copy of my profile"):
        # deletion; otherwise the negation wins ("please don't delete or change anything").
        return "DELETION" if len(pos) > len(neg) else "NON_DELETION", f"mixed:{neg[0]}|{pos[0]}"
    if pos:
        return "DELETION", f"positive:{pos[0]}"
    return "UNSURE", "no-signal"


def classify(text: str) -> tuple[bool, str]:
    """Deletion is authorised only on a positive signal; texts with no signal fail closed."""
    label, reason = rule_intent(text)
    return label == "DELETION", reason
