"""Configuração de estrutura compatível com o relatório de vendas do Partner."""

import re

import httpx

from app.routers.relatorio_split_mercado_pago import BASE, CAMPOS_OBRIGATORIOS


def corpo_estrutura() -> dict:
    return {
        'name': 'Clubbar vendas split',
        'display_timezone': 'GMT-03',
        'file_format': {
            'prefix': 'marketplace',
            'column_separator': ';',
            'decimal_separator': '.',
        },
        'columns': [{'key': campo, 'alias': ''} for campo in CAMPOS_OBRIGATORIOS],
    }


def criar_estrutura(token: str, client: httpx.Client) -> tuple[int, str | None, str | None]:
    resposta = client.post(
        f'{BASE}/structures',
        headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
        json=corpo_estrutura(),
    )
    request_id = resposta.headers.get('x-request-id', '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', request_id):
        request_id = None
    if resposta.is_error:
        return resposta.status_code, None, request_id
    try:
        identificador = str(resposta.json()['id'])
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError('Mercado Pago não retornou um identificador válido.') from exc
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', identificador):
        raise ValueError('Mercado Pago retornou um identificador inválido.')
    return resposta.status_code, identificador, request_id
