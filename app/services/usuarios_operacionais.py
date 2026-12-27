import re
import unicodedata


CARGOS_COM_IDENTIFICACAO = frozenset({"BARMAN", "WAITER", "CASHIER", "TICKETMAN", "MOTOBOY"})


def iniciais_loja(nome: str) -> str:
    texto = unicodedata.normalize("NFKD", nome or "")
    texto = "".join(c for c in texto if not unicodedata.combining(c)).lower()
    palavras = re.findall(r"[a-z0-9]+", texto)
    principais = [p for p in palavras if p not in {"de", "da", "do", "das", "dos", "e"}]
    return "".join(p[0] for p in principais or palavras)[:24] or "loja"


def gerar_identificacao_operacional(cargo: str, nome_loja: str, usuario_id: int) -> str:
    return f"{cargo.lower()}-{iniciais_loja(nome_loja)}-{usuario_id}"


PERFIS_CONVERSAO = (
    ("BARMAN", "Bartender 1"),
    ("WAITER", "Server 1"),
    ("TICKETMAN", "Ticket Checker 1"),
    ("MOTOBOY", "Courier 1"),
    ("CASHIER", "Cashier"),
)

# Referência mantida para a manutenção manual dos logins legados.
PERFIS_PADRAO = (
    ("b1", "BARMAN", "Barman 1"),
    ("b2", "BARMAN", "Barman 2"),
    ("tk1", "TICKETMAN", "Ticketman 1"),
    ("m1", "MOTOBOY", "Motoboy 1"),
    ("caixa1", "CASHIER", "Cashier"),
)


def eh_login_operacional_do_caixa(email: str) -> bool:
    """Identifica o login sintético do caixa, que não é uma caixa postal."""
    return re.fullmatch(r"caixa1@[a-z0-9]+\.com", email) is not None
