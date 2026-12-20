"""Diagnóstico de respostas HTTP sem registrar dados do pagador ou credenciais."""
import logging
import re

import httpx

logger = logging.getLogger(__name__)
# O Uvicorn já envia INFO para o Railway. Não habilite o log HTTP completo.
logger_cartao = logging.getLogger("uvicorn.error.mercado_pago")


def cabecalho_sessao_dispositivo(device_id: str | None) -> dict[str, str]:
    identificador = (device_id or "").strip()
    if identificador.lower() in {"null", "undefined"} or not re.fullmatch(r"[!-~]{1,512}", identificador):
        return {}
    return {"X-meli-session-id": identificador}


def registrar_diagnostico_apple_pay(
    *, loja_id: int, checkout_id: int, cabecalho_dispositivo: bool, http: int | None,
) -> None:
    logger_cartao.info(
        "MP_APPLE_PAY loja_id=%s checkout_id=%s cabecalho_dispositivo=%s http=%s",
        loja_id, checkout_id, "presente" if cabecalho_dispositivo else "ausente",
        http if http is not None else "indisponivel",
    )


def registrar_detalhe_apple_pay_422(
    *, checkout_id: int, resposta: dict, payment_method_id: str | None, request_id: str | None,
) -> None:
    """Relaciona a falha de Apple Pay com o registro do provedor sem expor o conteúdo."""
    bandeira = payment_method_id if payment_method_id in {"visa", "master"} else "desconhecida"
    id_requisicao = request_id if request_id and re.fullmatch(
        r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", request_id,
    ) else "indisponivel"
    detalhes = " ".join(
        str(resposta.get(chave) or "")[:4000]
        for chave in (
            "error", "code", "status_detail", "message", "detail", "details", "errors", "cause", "causes", "data",
        )
    ).lower()
    motivos = sorted(set(re.findall(
        r"\b(?:invalid_card_token|card_token_not_found|card_token_used|expired_card_token|"
        r"invalid_payment_method|pseudotoken_payment_method_gone|invalid_payer|unauthorized_payer_token|"
        r"invalid_customer_id|invalid_email_for_sandbox|invalid_total_amount|invalid_installments|"
        r"unprocessable_entity|unsupported_properties|required_properties|property_value|property_type)\b",
        detalhes,
    )))
    campos = sorted(set(re.findall(
        r"\b(?:payer\.(?:email|identification(?:\.(?:number|type))?|phone|address)|"
        r"payment_method\.(?:id|token|type|installments)|total_amount|external_reference)\b",
        detalhes,
    )))
    logger_cartao.warning(
        "MP_APPLE_PAY_422 checkout_id=%s bandeira=%s request_id=%s motivos=%s campos=%s",
        checkout_id, bandeira, id_requisicao, motivos, campos,
    )


_STATUS_CARTAO = {
    "approved", "authorized", "rejected", "pending", "in_process", "in_mediation",
    "cancelled", "canceled", "refunded", "charged_back",
}
_DETALHES_CARTAO = {
    "accredited", "pending_capture", "pending_review_manual", "pending_contingency",
    "cc_rejected_high_risk", "cc_rejected_blacklist", "cc_rejected_other_reason",
    "cc_rejected_bad_filled_card_number", "cc_rejected_bad_filled_date",
    "cc_rejected_bad_filled_other", "cc_rejected_bad_filled_security_code",
    "cc_rejected_call_for_authorize", "cc_rejected_card_disabled",
    "cc_rejected_duplicated_payment", "cc_rejected_insufficient_amount",
    "cc_rejected_invalid_installments", "cc_rejected_max_attempts",
}


def registrar_diagnostico_cartao(
    *, loja_id: int | None, checkout_id: int | None, salvo: bool,
    cabecalho_dispositivo: bool, descritor_enviado: bool, descritor_retornado: bool,
    http: int | None, status: object, detalhe: object,
) -> None:
    """Registra a presença dos campos e os códigos conhecidos, sem seus valores."""
    if http is None:
        resultado = "sem_resposta"
    elif isinstance(status, str) and status in _STATUS_CARTAO:
        resultado = status
    else:
        resultado = "erro_http" if http >= 400 else "sem_status"
    codigo = detalhe if isinstance(detalhe, str) and detalhe in _DETALHES_CARTAO else "indisponivel"
    logger_cartao.info(
        "MP_CARTAO loja_id=%s checkout_id=%s cartao_salvo=%s cabecalho_dispositivo=%s "
        "http=%s status=%s status_detail=%s descritor_enviado=%s descritor_retornado=%s",
        loja_id, checkout_id, "sim" if salvo else "nao",
        "presente" if cabecalho_dispositivo else "ausente",
        http if http is not None else "indisponivel", resultado, codigo,
        "sim" if descritor_enviado else "nao",
        "sim" if descritor_retornado else "nao",
    )


def _codigo(valor: object) -> str | None:
    if not isinstance(valor, (str, int)) or isinstance(valor, bool):
        return None
    texto = str(valor).strip()
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}', texto):
        return None
    if re.match(r'(?i)^(app_usr|test|bearer|token)[_-]', texto):
        return None
    return texto


def registrar_erro_mercado_pago(operacao: str, resposta: httpx.Response) -> None:
    """Registra apenas identificadores de erro e de requisição, nunca o corpo bruto."""
    try:
        dados = resposta.json()
    except ValueError:
        dados = {}
    if not isinstance(dados, dict):
        dados = {}
    codigos = []
    for campo in ('error', 'code'):
        valor = _codigo(dados.get(campo))
        if valor and valor not in codigos:
            codigos.append(valor)
    mensagem = dados.get('message')
    if isinstance(mensagem, str) and re.fullmatch(r'[A-Z][A-Z0-9_]{2,79}', mensagem):
        valor = _codigo(mensagem)
        if valor and valor not in codigos:
            codigos.append(valor)
    for campo in ('cause', 'causes', 'errors'):
        causas = dados.get(campo)
        if isinstance(causas, list):
            for causa in causas[:20]:
                if isinstance(causa, dict):
                    valor = _codigo(causa.get('code'))
                    if valor and valor not in codigos:
                        codigos.append(valor)
    request_id = _codigo(resposta.headers.get('x-request-id'))
    # Uma mensagem de erro pode repetir o valor de um cabeçalho inválido.
    try:
        dispositivo = resposta.request.headers.get("X-meli-session-id")
    except RuntimeError:  # Resposta sem requisição associada.
        dispositivo = None
    if dispositivo:
        codigos = [codigo for codigo in codigos if dispositivo not in codigo]
        if request_id and dispositivo in request_id:
            request_id = None
    logger.warning(
        'Mercado Pago erro operacao=%s http=%s codigos=%s request_id=%s',
        operacao, resposta.status_code, codigos, request_id or 'indisponivel',
    )
