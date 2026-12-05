"""Diagnóstico de respostas HTTP sem registrar dados do pagador ou credenciais."""
import logging
import re

import httpx

logger = logging.getLogger(__name__)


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
    logger.warning(
        'Mercado Pago erro operacao=%s http=%s codigos=%s request_id=%s',
        operacao, resposta.status_code, codigos, request_id or 'indisponivel',
    )
