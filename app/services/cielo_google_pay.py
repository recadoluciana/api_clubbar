"""Piloto Google Pay pelo Gateway Cielo, exclusivamente no sandbox."""
from dataclasses import dataclass, field
from decimal import Decimal
import json
import os
from uuid import UUID

import httpx
from fastapi import HTTPException

from app.core.config import APP_ENV
from app.models.checkout_cielo_google_pay import CheckoutCieloGooglePay


TRANSACOES = 'https://apisandbox.braspag.com.br/v2/sales'
CONSULTAS = 'https://apiquerysandbox.braspag.com.br/v2/sales'


@dataclass(frozen=True)
class Configuracao:
    merchant_id: str
    merchant_key: str = field(repr=False)
    lojas: dict[int, str]
    clientes: frozenset[int]

    @property
    def headers(self):
        return {'MerchantId': self.merchant_id, 'MerchantKey': self.merchant_key}


def somente_homologacao():
    return APP_ENV == 'development' and os.getenv('RAILWAY_ENVIRONMENT_NAME', 'desenvolvimento') == 'desenvolvimento'


def configuracao():
    if not somente_homologacao() or os.getenv('CIELO_GOOGLE_PAY_SANDBOX') != '1':
        return None
    try:
        merchant = str(UUID(os.environ['CIELO_SANDBOX_MERCHANT_ID']))
        chave = os.environ['CIELO_SANDBOX_MERCHANT_KEY'].strip()
        lojas = {int(loja): str(UUID(seller)) for loja, seller in json.loads(os.environ['CIELO_SANDBOX_SELLERS']).items()}
        clientes = frozenset(int(valor.strip()) for valor in os.environ['CIELO_SANDBOX_CLIENTES'].split(','))
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    if not chave or not lojas or not clientes or merchant in lojas.values():
        return None
    return Configuracao(merchant, chave, lojas, clientes)


def exigir_sem_pagamento_cielo(db, carrinho_id):
    if not somente_homologacao() or os.getenv('CIELO_GOOGLE_PAY_SANDBOX') != '1':
        return
    if db.query(CheckoutCieloGooglePay).filter_by(carrinho_id=carrinho_id, status='PENDENTE').first():
        raise HTTPException(409, 'Aguarde a confirmação do Google Pay de homologação.')


@dataclass(frozen=True)
class TokenCarteira:
    mensagem: str = field(repr=False)
    assinatura: str = field(repr=False)

    @classmethod
    def ler(cls, valor):
        if len(valor) > 12000:
            raise ValueError('Token inválido')
        dados = json.loads(valor)
        if not isinstance(dados, dict):
            raise ValueError('Token inválido')
        mensagem, assinatura = dados.get('signedMessage'), dados.get('signature')
        if any(not isinstance(campo, str) or not campo.strip() for campo in (mensagem, assinatura)):
            raise ValueError('Token inválido')
        return cls(mensagem, assinatura)


def montar_transacao(*, pedido, valor, seller, percentual, token):
    return {
        'MerchantOrderId': pedido,
        'Customer': {'Name': 'Cliente de homologacao'},
        'Payment': {
            'Type': 'CreditCard', 'Provider': 'Cielo30', 'Amount': valor,
            'Currency': 'BRL', 'Installments': 1, 'Capture': True, 'DoSplit': True,
            'Wallet': {
                'Type': 'AndroidPay', 'WalletKey': token.mensagem,
                'AdditionalData': {'Signature': token.assinatura},
            },
            'SplitPayments': [{
                'SubordinateMerchantId': seller, 'Amount': valor,
                'Fares': {'Mdr': float(percentual), 'Fee': 0},
            }],
        },
    }


async def enviar(cfg, transacao):
    async with httpx.AsyncClient(timeout=15) as http:
        try:
            resposta = await http.post(TRANSACOES, headers=cfg.headers, json=transacao)
            dados = resposta.json()
            return dados if isinstance(dados, dict) else {}
        except (httpx.RequestError, ValueError):
            return {}


def uuid_pagamento(valor):
    try:
        return str(UUID(str(valor)))
    except ValueError:
        return None


async def consultar(cfg, pedido, payment_id):
    async with httpx.AsyncClient(timeout=10, headers=cfg.headers) as http:
        try:
            if not payment_id:
                busca = await http.get(CONSULTAS, params={'merchantOrderId': pedido})
                busca.raise_for_status()
                encontrados = busca.json()
                if not isinstance(encontrados, list) or len(encontrados) != 1:
                    return {}
                payment_id = uuid_pagamento(encontrados[0].get('PaymentId'))
            if not payment_id:
                return {}
            resposta = await http.get(f'{CONSULTAS}/{payment_id}')
            resposta.raise_for_status()
            dados = resposta.json()
            return dados if isinstance(dados, dict) else {}
        except (httpx.HTTPError, ValueError, AttributeError):
            return {}


def split_confirmado(pagamento, *, master, seller, valor, percentual):
    participantes = pagamento.get('SplitPayments')
    if not isinstance(participantes, list) or len(participantes) != 1 or not isinstance(participantes[0], dict):
        return False
    participante = participantes[0]
    tarifas = participante.get('Fares')
    repasses = participante.get('Splits')
    if not isinstance(tarifas, dict) or not isinstance(repasses, list) or len(repasses) != 2:
        return False
    valores = {}
    for repasse in repasses:
        if not isinstance(repasse, dict) or type(repasse.get('Amount')) is not int or repasse['Amount'] < 0:
            return False
        valores[uuid_pagamento(repasse.get('MerchantId'))] = repasse['Amount']
    try:
        return (uuid_pagamento(participante.get('SubordinateMerchantId')) == seller
                and participante.get('Amount') == valor
                and Decimal(str(tarifas.get('Mdr'))) == percentual
                and tarifas.get('Fee', 0) == 0
                and valores.keys() == {master, seller}
                and sum(valores.values()) == valor)
    except ArithmeticError:
        return False
