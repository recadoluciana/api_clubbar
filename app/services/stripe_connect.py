import logging
import os
import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

from app.core.config import APP_ENV
from app.models.carrinho import Carrinho
from app.models.stripe_connect import LojaStripe, CheckoutStripe
from app.models.titularfinanceiro import TitularFinanceiro
from app.services.gateway_checkout import GatewayCheckout, gateway_ativo

logger = logging.getLogger(__name__)

VERSAO = '2026-12-16.endive'
CONTA = re.compile(r'acct_[A-Za-z0-9]{8,59}')
PREFIXO = '/stripe-connect/lojas'


@dataclass(frozen=True)
class Config:
    origem: str
    destino_cliente: str
    client_id: str
    chave_oauth: str
    chave_api: str
    chave_publica: str
    segredo: str
    webhook: str
    producao: bool

    @property
    def pagamentos(self) -> bool:
        modo = 'live' if self.producao else 'test'
        return self.chave_publica.startswith(f'pk_{modo}_') and self.webhook.startswith('whsec_')

    @property
    def dominio(self) -> str:
        return urlsplit(self.origem).hostname

    @property
    def dominio_cliente(self) -> str:
        return urlsplit(self.destino_cliente).hostname


def _origem(valor):
    url = urlsplit(valor)
    if url.scheme != 'https' or not url.hostname or url.username or url.path or url.query or url.fragment:
        return ''
    return valor


def config() -> Config | None:
    producao = APP_ENV in {'production', 'prod'}
    modo = 'live' if producao else 'test'
    origem = _origem(os.getenv('STRIPE_CONNECT_BASE_URL', '').strip().rstrip('/'))
    destino = _origem(os.getenv('STRIPE_CONNECT_CLIENT_URL', '').strip().rstrip('/'))
    client_id = os.getenv('STRIPE_CONNECT_CLIENT_ID', '').strip()
    oauth = os.getenv('STRIPE_CONNECT_OAUTH_KEY', '').strip()
    api = os.getenv('STRIPE_CONNECT_API_KEY', '').strip()
    segredo = os.getenv('STRIPE_CONNECT_SIGNING_SECRET', '').strip()
    if (not origem or not destino or not re.fullmatch(r'ca_[A-Za-z0-9]{12,100}', client_id)
            or not all(k.startswith((f'rk_{modo}_', f'sk_{modo}_')) for k in (oauth, api))
            or len(segredo) < 32):
        return None
    return Config(origem, destino, client_id, oauth, api,
                  os.getenv('STRIPE_CONNECT_PUBLIC_KEY', '').strip(), segredo,
                  os.getenv('STRIPE_CONNECT_WEBHOOK_SECRET', '').strip(), producao)


async def api(cfg: Config, metodo: str, caminho: str, *, conta=None, dados=None, params=None, chave=None):
    headers = {'Stripe-Version': VERSAO}
    if conta:
        headers['Stripe-Account'] = conta
    if chave:
        headers['Idempotency-Key'] = chave
    async with httpx.AsyncClient(timeout=12) as client:
        resposta = await client.request(
            metodo, f'https://api.stripe.com{caminho}', auth=(cfg.chave_api, ''),
            headers=headers, data=dados, params=params,
        )
        if resposta.is_error:
            try:
                corpo = resposta.json()
            except ValueError:
                corpo = {}
            erro = corpo.get('error') if isinstance(corpo, dict) else None
            codigo = (erro.get('code') or erro.get('type')) if isinstance(erro, dict) else None
            if (not isinstance(codigo, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', codigo)
                    or codigo.startswith(('sk_', 'rk_', 'pk_', 'whsec_', 'pi_', 'tok_', 'pm_', 'acct_', 'cs_', 'ca_'))):
                codigo = 'indisponivel'
            request_id = resposta.headers.get('request-id', '')
            if not re.fullmatch(r'req_[A-Za-z0-9]{4,64}', request_id):
                request_id = 'indisponivel'
            logger.warning('Stripe %s %s HTTP %s codigo=%s request_id=%s',
                           metodo, '/'.join(caminho.split('/')[:3]), resposta.status_code, codigo, request_id)
        resposta.raise_for_status()
        return resposta.json()


def erro_stripe():
    # Nunca encaminha dados da requisição ou do provedor ao navegador.
    return HTTPException(502, 'Não foi possível consultar a Stripe. Tente novamente.')


async def conta_stripe(cfg: Config, conta: str):
    return await api(cfg, 'GET', f'/v1/accounts/{conta}')


def titular_ativo(db, loja):
    if not loja.titularfinanceiro_id:
        return False
    return db.query(TitularFinanceiro.titularfinanceiro_id).filter_by(
        titularfinanceiro_id=loja.titularfinanceiro_id,
        organizacao_id=loja.organizacao_id, sittitular='ATIVO',
    ).first() is not None


def conta_paga_tarifas(dados):
    pagador = ((dados.get('controller') or {}).get('fees') or {}).get('payer')
    # Contas Standard antigas podem omitir controller.
    return pagador == 'account' or (pagador is None and dados.get('type') == 'standard')


def conta_pronta(dados):
    return bool(
        dados.get('country') == 'BR' and conta_paga_tarifas(dados)
        and dados.get('charges_enabled') and dados.get('payouts_enabled')
        and (dados.get('capabilities') or {}).get('card_payments') == 'active'
    )


def dominio_pronto(dados, cfg, *, nome=None):
    return bool(dados.get('domain_name') == (nome or cfg.dominio) and dados.get('enabled')
                and dados.get('livemode') is cfg.producao
                and (dados.get('apple_pay') or {}).get('status') == 'active')


async def buscar_dominio_pagamento(cfg, conta, nome):
    resposta = await api(cfg, 'GET', '/v1/payment_method_domains', conta=conta,
                         params={'domain_name': nome})
    dominios = resposta.get('data') if isinstance(resposta, dict) else None
    if not isinstance(dominios, list):
        raise ValueError('A Stripe não retornou a lista de domínios.')
    return next((dominio for dominio in dominios if dominio.get('domain_name') == nome), None)


async def registrar_dominio_pagamento(cfg, conta, nome):
    dominio = await buscar_dominio_pagamento(cfg, conta, nome)
    if dominio is None:
        dominio = await api(cfg, 'POST', '/v1/payment_method_domains', conta=conta,
                            dados={'domain_name': nome}, chave=f'clubbar-dominio-{nome}')
    if dominio.get('domain_name') != nome or dominio.get('livemode') is not cfg.producao or not dominio.get('id'):
        raise ValueError('O domínio Stripe retornado não corresponde à configuração da loja.')
    if not dominio.get('enabled'):
        raise HTTPException(409, 'O domínio está desativado na Stripe. Confira as configurações da conta.')
    if not dominio_pronto(dominio, cfg, nome=nome):
        dominio = await api(cfg, 'POST', f"/v1/payment_method_domains/{dominio['id']}/validate", conta=conta)
    if not dominio_pronto(dominio, cfg, nome=nome):
        raise HTTPException(409, 'A Stripe ainda não validou o domínio do Apple Pay.')
    return dominio


def novos_pagamentos_habilitados() -> bool:
    return gateway_ativo() == GatewayCheckout.STRIPE


def loja_no_escopo(loja_id):
    lojas_configuradas = os.getenv('STRIPE_CONNECT_CHECKOUT_LOJA_PILOTO', '').strip()
    if not lojas_configuradas:
        return True
    return str(loja_id) in {loja.strip() for loja in lojas_configuradas.split(',')}


def cliente_no_escopo(cliente_id):
    cliente_piloto = os.getenv('STRIPE_CONNECT_CHECKOUT_CLIENTE_PILOTO', '').strip()
    return not cliente_piloto or cliente_piloto == str(cliente_id)


def vinculo(db, loja, cfg):
    return db.query(LojaStripe).filter_by(
        loja_id=loja.loja_id, titularfinanceiro_id=loja.titularfinanceiro_id,
        conectada=True, producao=cfg.producao,
    ).first()


def comissao(valor: Decimal, percentual: Decimal) -> Decimal:
    if not percentual.is_finite() or not Decimal('0') <= percentual <= Decimal('100'):
        raise HTTPException(422, 'Taxa de produtos do estabelecimento inválida.')
    return (valor * percentual / 100).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def garantir_sem_captura_stripe(db, carrinho_id, *, bloquear_carrinho=False):
    if not os.getenv('STRIPE_CONNECT_SIGNING_SECRET', '').strip():
        return
    if bloquear_carrinho:
        carrinho = db.query(Carrinho).filter_by(carrinho_id=carrinho_id).populate_existing().with_for_update().first()
        if not carrinho or carrinho.sitcarrinho != 'ABERTO':
            raise HTTPException(409, 'Carrinho indisponível para pagamento.')
    pendente = db.query(CheckoutStripe.status).filter(
        CheckoutStripe.carrinho_id == carrinho_id,
        CheckoutStripe.status.in_(('CAPTURANDO', 'PIX_PENDENTE')),
    ).with_for_update().first()
    if pendente and pendente.status == 'PIX_PENDENTE':
        raise HTTPException(409, 'Há um Pix pendente. Abra o Pix para consultar ou cancelar antes de tentar novamente.')
    if pendente:
        raise HTTPException(409, 'Há um pagamento Apple Pay em confirmação. Confira sua carteira antes de tentar novamente.')
