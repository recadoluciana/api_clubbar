import asyncio
import hashlib
import hmac
import json
import secrets
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from jose import JWTError, jwt
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.cliente_auth import exigir_cliente_autenticado
from app.core.security import get_usuario_logado
from app.database import SessionLocal, get_db
from app.models.carrinho import Carrinho
from app.models.checkout_asaas import CheckoutAsaas
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.loja import Loja
from app.models.stripe_connect import CheckoutStripe, LojaStripe
from app.models.venda import Venda
from app.routers.stripe_connect import HEADERS
from app.services import stripe_connect as stripe, stripe_venda
from app.services.carrinho_service import get_carrinho
from app.services.localidade_entrega_service import resolver_localidade_entrega
from app.services.validade_evento_produto import validar_itens_evento_para_compra


PREFIXO = '/pagamentos/apple-pay/stripe'
router = APIRouter(prefix=PREFIXO, tags=['Apple Pay via Stripe'])
EMISSOR = 'clubbar-stripe-apple-pay'
LOJA_MOTOR_ROCK = 1
LOJA_FORRO_DO_X = 2
SITUACOES_PENDENTES = ('CREATING', 'CREATING_PIX', 'ACTIVE', 'PENDING', 'IN_PROCESS', 'APPROVED', 'CONFIRMED', 'RECEIVED')


class EnderecoEntregaIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    cep: str = Field(pattern=r'^\d{5}-?\d{3}$')
    endereco: str = Field(min_length=2, max_length=255)
    numero: str = Field(min_length=1, max_length=20)
    complemento: str | None = Field(default=None, max_length=120)
    bairro: str = Field(min_length=1, max_length=120)
    cidade: str = Field(min_length=2, max_length=120)
    uf: str = Field(min_length=2, max_length=2)
    observacao: str | None = Field(default=None, max_length=255)


class IniciarIn(BaseModel):
    loja_id: int
    cliente_id: int
    valor_total_confirmado: Decimal = Field(gt=0, decimal_places=2, max_digits=10)
    valor_cashback: Decimal = Field(default=Decimal('0'), ge=0, decimal_places=2, max_digits=10)
    entrega: EnderecoEntregaIn | None = None
    embutido: bool = False


def _agora():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _centavos(valor):
    return int(valor * 100)


def _configurar():
    cfg = stripe.config()
    if not cfg or not cfg.pagamentos:
        raise HTTPException(503, 'Apple Pay via Stripe indisponível.')
    return cfg


def _conta_loja(db, cfg, loja):
    if loja and loja.sitloja == 'ATIVA':
        conta = stripe.vinculo(db, loja, cfg)
        if conta and conta.dominio_id and stripe.titular_ativo(db, loja):
            return conta
    return None


def disponivel(db, loja, usuario):
    if not stripe.novos_pagamentos_habilitados():
        return False
    cfg = stripe.config()
    cliente_id = str(usuario.get('sub', ''))
    return bool(usuario.get('role') == 'cliente' and cliente_id.isdecimal() and int(cliente_id) > 0
                and loja and cfg and cfg.pagamentos
                and stripe.loja_no_escopo(loja.loja_id) and stripe.cliente_no_escopo(cliente_id)
                and _conta_loja(db, cfg, loja))


def embutido_habilitado(loja_id):
    return loja_id in (LOJA_MOTOR_ROCK, LOJA_FORRO_DO_X)


def _carrinho_travado(db, referencia):
    return db.query(Carrinho).filter_by(carrinho_id=referencia).populate_existing().with_for_update().first()


def _verificar_pagamentos_pendentes(db, carrinho_id):
    from app.services.cielo_google_pay import exigir_sem_pagamento_cielo

    exigir_sem_pagamento_cielo(db, carrinho_id)
    for modelo in (CheckoutMercadoPago, CheckoutAsaas):
        if db.query(modelo).filter(modelo.carrinho_id == carrinho_id,
                                   modelo.status.in_(SITUACOES_PENDENTES)).with_for_update().first():
            raise HTTPException(409, 'Há um pagamento pendente. Confira sua carteira antes de tentar novamente.')


def _resumo(db, loja, cliente_id):
    from app.routers.pagamentos import _exigir_revisao_precos_campanha, _recalcular_itens_carrinho

    carrinho = get_carrinho(db, cliente_id, loja.loja_id, commit_revisao=False)
    _exigir_revisao_precos_campanha(carrinho)
    itens, total = _recalcular_itens_carrinho(db, carrinho.get('itens') or [], loja.loja_id, loja.organizacao_id)
    if not itens or total <= 0:
        raise HTTPException(409, 'Carrinho indisponível.')
    validar_itens_evento_para_compra(db, itens)
    campos = ('itcarrinho_id', 'produto_id', 'cardapioitem_id', 'qtitcarrinho', 'vrprecoprod', 'dsobsitcar', 'obs')
    campos_beneficio = ('campanha_id', 'grupoitem_id', 'beneficio_resgate_id', 'produto_brinde_id')
    if any(any(item.get(campo) is not None for campo in campos_beneficio) for item in itens):
        campos += (*campos_beneficio, 'qtitenspacote', 'vrpacote')
    snapshot = sorted(tuple(str(item.get(campo) or '') for campo in campos) for item in carrinho['itens'])
    itens_hash = hashlib.sha256(json.dumps(snapshot).encode('utf-8')).hexdigest()
    return carrinho['carrinho_id'], Decimal(str(total)), itens_hash, itens


def _validar_entrega(db, loja, endereco):
    if not endereco:
        return
    if loja.permiteentrega != 'S':
        raise HTTPException(400, 'Este estabelecimento não aceita delivery.')
    resolver_localidade_entrega(db, cidade_informada=endereco['cidade'], uf_informada=endereco['uf'], loja=loja)


def _ticket(cfg, checkout):
    return jwt.encode({'iss': EMISSOR, 'aud': cfg.origem, 'sub': checkout.referencia,
                       'exp': datetime.now(timezone.utc) + timedelta(hours=12)}, cfg.segredo, algorithm='HS256')


def _checkout_por_ticket(db, cfg, request):
    try:
        esquema, token = request.headers.get('authorization', '').split(' ', 1)
        if esquema != 'Bearer':
            raise ValueError()
        claims = jwt.decode(token, cfg.segredo, algorithms=['HS256'], issuer=EMISSOR,
                            audience=cfg.origem, options={'require_exp': True})
    except (ValueError, JWTError) as exc:
        raise HTTPException(403, 'Reabra o Apple Pay pelo checkout do Clubbar.') from exc
    checkout = db.get(CheckoutStripe, claims['sub'])
    if not checkout or checkout.metodo == 'PIX' or checkout.producao != cfg.producao:
        raise HTTPException(404, 'Tentativa de pagamento indisponível.')
    return checkout


@router.post('/iniciar', include_in_schema=False)
@router.post('/iniciar-compra')
async def iniciar(payload: IniciarIn, response: Response, db: Session = Depends(get_db), usuario: dict = Depends(get_usuario_logado)):
    exigir_cliente_autenticado(usuario, payload.cliente_id)
    if not stripe.novos_pagamentos_habilitados():
        raise HTTPException(404, 'Abra Apple Pay no checkout atualizado do Clubbar.')
    cfg = _configurar()
    if not stripe.loja_no_escopo(payload.loja_id) or not stripe.cliente_no_escopo(payload.cliente_id):
        raise HTTPException(404, 'Apple Pay via Stripe indisponível para esta compra.')
    if payload.embutido and not embutido_habilitado(payload.loja_id):
        raise HTTPException(404, 'Apple Pay embutido indisponível para esta loja.')
    loja = db.get(Loja, payload.loja_id)
    conta = _conta_loja(db, cfg, loja)
    if not conta:
        raise HTTPException(409, 'Apple Pay via Stripe indisponível para este estabelecimento.')
    try:
        consultar_conta = stripe.conta_stripe(cfg, conta.conta)
        consultar_dominio_api = stripe.api(
            cfg, 'GET', f'/v1/payment_method_domains/{conta.dominio_id}', conta=conta.conta,
        )
        if payload.embutido:
            nome = urlsplit(cfg.destino_cliente).hostname
            dados, dominio, dominios = await asyncio.gather(
                consultar_conta,
                consultar_dominio_api,
                stripe.api(cfg, 'GET', '/v1/payment_method_domains', conta=conta.conta,
                           params={'domain_name': nome, 'limit': 10}),
            )
            if not any(stripe.dominio_pronto(d, cfg, nome=nome) for d in dominios['data']):
                raise HTTPException(409, 'Apple Pay indisponível neste domínio.')
        else:
            dados, dominio = await asyncio.gather(consultar_conta, consultar_dominio_api)
    except (httpx.HTTPError, ValueError) as exc:
        raise stripe.erro_stripe() from exc
    if not stripe.conta_pronta(dados) or not stripe.dominio_pronto(dominio, cfg):
        raise HTTPException(409, 'Apple Pay via Stripe indisponível para este estabelecimento.')
    # Encerra as leituras de prontidão antes de bloquear o carrinho.
    db.commit()
    carrinho_id, total, snapshot, _ = _resumo(db, loja, payload.cliente_id)
    stripe.garantir_sem_captura_stripe(db, carrinho_id)
    _verificar_pagamentos_pendentes(db, carrinho_id)
    endereco = payload.entrega.model_dump() if payload.entrega else None
    _validar_entrega(db, loja, endereco)
    valor_cobrado = total - payload.valor_cashback
    if valor_cobrado <= 0 or valor_cobrado != payload.valor_total_confirmado:
        raise HTTPException(409, 'O total da compra mudou. Revise o carrinho antes de pagar.')
    percentual = Decimal(str(loja.vrtaxaprod or 0))
    taxa = stripe.comissao(valor_cobrado, percentual)
    if taxa >= valor_cobrado:
        raise HTTPException(422, 'A comissão da loja precisa ser menor que o total da compra.')
    checkout = CheckoutStripe(
        referencia=uuid4().hex, carrinho_id=carrinho_id, cliente_id=payload.cliente_id,
        loja_id=loja.loja_id, titularfinanceiro_id=conta.titularfinanceiro_id, conta=conta.conta,
        producao=cfg.producao, status='ABERTO', expira_em=_agora() + timedelta(minutes=20),
        itens_hash=snapshot, valor=valor_cobrado, percentual=percentual, vrtaxaclubbar=taxa,
        vrcashbackusado=payload.valor_cashback, dadosentrega=json.dumps(endereco) if endereco else None,
    )
    db.add(checkout)
    consulta = '?embutido=true' if payload.embutido else ''
    url = f'{cfg.origem}{PREFIXO}/checkout{consulta}#{_ticket(cfg, checkout)}'
    db.commit()
    response.headers.update(HEADERS)
    resultado = {'url': url}
    if payload.embutido:
        resultado['referencia'] = checkout.referencia
    return resultado


@router.get('/checkout', include_in_schema=False)
def pagina_checkout(embutido: bool = False):
    nonce = secrets.token_urlsafe(18)
    pagina = Path(__file__).with_name('stripe_apple_pay.html').read_text(encoding='utf-8')
    origem = _configurar().destino_cliente if embutido else None
    origem_json = json.dumps(origem).replace('<', r'\u003c')
    conteudo = pagina.replace('NONCE_DO_SCRIPT', nonce).replace('ORIGEM_CHECKOUT_EMBUTIDO_JSON', origem_json)
    ancestrais = origem or "'none'"
    return HTMLResponse(conteudo, headers={**HEADERS, 'Content-Security-Policy':
        f"default-src 'none'; script-src 'nonce-{nonce}' https://js.stripe.com https://*.js.stripe.com; "
        "style-src 'unsafe-inline'; frame-src https://js.stripe.com https://*.js.stripe.com https://hooks.stripe.com; "
        "connect-src 'self' https://api.stripe.com https://*.stripe.com; img-src https://*.stripe.com data:; "
        f"frame-ancestors {ancestrais}; form-action 'none'; base-uri 'none'"})


@router.get('/retorno', include_in_schema=False)
def retorno(request: Request, embutido: bool = False):
    request.scope['query_string'] = b''
    consulta = '?embutido=true' if embutido else ''
    return RedirectResponse(f'{PREFIXO}/checkout{consulta}', status_code=303, headers=HEADERS)


async def _consultar_intent(cfg, checkout):
    return await stripe.api(cfg, 'GET', f'/v1/payment_intents/{checkout.intent_id}', conta=checkout.conta,
                            params={'expand[]': 'latest_charge'})


def _dados_intent(dados, checkout):
    if (dados.get('id') != checkout.intent_id or dados.get('currency') != 'brl'
            or dados.get('livemode') is not checkout.producao or dados.get('capture_method') != 'manual'
            or dados.get('amount') != _centavos(checkout.valor)
            or (dados.get('application_fee_amount') or 0) != _centavos(checkout.vrtaxaclubbar)
            or (dados.get('metadata') or {}).get('clubbar_checkout') != checkout.referencia):
        raise HTTPException(409, 'A autorização da Stripe não corresponde a esta compra.')


async def _criar_intent(cfg, checkout):
    dados = {'amount': _centavos(checkout.valor), 'currency': 'brl', 'capture_method': 'manual',
             'allowed_payment_method_types[]': 'card', 'metadata[clubbar_checkout]': checkout.referencia,
             'description': 'Compra Clubbar · Apple Pay'}
    if checkout.vrtaxaclubbar:
        dados['application_fee_amount'] = _centavos(checkout.vrtaxaclubbar)
    chave = f'clubbar-{checkout.referencia}-criar'
    try:
        return await stripe.api(cfg, 'POST', '/v1/payment_intents', conta=checkout.conta, dados=dados, chave=chave)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 400:
            raise
        corpo = exc.response.json()
        erro = corpo.get('error') if isinstance(corpo, dict) else None
        if (not isinstance(erro, dict) or erro.get('code') == 'idempotency_key_in_use'
                or 'idempotency_error' not in (erro.get('type'), erro.get('code'))):
            raise
        # A Stripe vinculou a chave anterior ao formato antigo. A nova chave
        # também é fixa por checkout, inclusive se a resposta se perder.
        return await stripe.api(cfg, 'POST', '/v1/payment_intents', conta=checkout.conta,
                                dados=dados, chave=f'{chave}-v2')


def _situacao_checkout(cfg, checkout):
    if checkout.status == 'PAGO' and checkout.venda_id:
        retorno = urlencode({'pagamento': 'stripe_apple_pay', 'referencia': checkout.referencia})
        return {'status': 'PAGO', 'url_sucesso': f'{cfg.destino_cliente}/?{retorno}'}
    return {'status': 'CANCELADO' if checkout.status == 'CANCELADO' else 'PENDENTE'}


def _exigir_checkout_vigente(checkout):
    if checkout.status == 'CANCELADO' or (checkout.status == 'ABERTO' and checkout.expira_em < _agora()):
        raise HTTPException(409, 'Tentativa expirada. Volte ao Clubbar para reabrir o pagamento.')


@router.get('/intent', include_in_schema=False)
@router.post('/intent', include_in_schema=False)
async def consultar_configuracao(request: Request, response: Response, db: Session = Depends(get_db)):
    cfg = _configurar()
    checkout = _checkout_por_ticket(db, cfg, request)
    response.headers.update(HEADERS)
    resultado = {'voltar': cfg.destino_cliente}
    if checkout.status == 'PAGO':
        return {**resultado, **_situacao_checkout(cfg, checkout)}
    _exigir_checkout_vigente(checkout)
    intent = {}
    if checkout.intent_id:
        try:
            intent = await _consultar_intent(cfg, checkout)
            _dados_intent(intent, checkout)
        except (httpx.HTTPError, ValueError) as exc:
            raise stripe.erro_stripe() from exc
    status = intent.get('status', 'ABERTO')
    # O POST antigo pode retomar um Intent existente, mas a consulta nunca cria um.
    return {**resultado, 'conta': checkout.conta, 'chave_publica': cfg.chave_publica,
            'status': status, 'valor': str(checkout.valor), 'valor_centavos': _centavos(checkout.valor),
            'client_secret': intent.get('client_secret') if request.method == 'POST'
            and status in {'requires_payment_method', 'requires_confirmation'}
            and stripe.novos_pagamentos_habilitados() else None}


@router.post('/autorizar', include_in_schema=False)
async def preparar_intent(request: Request, response: Response, db: Session = Depends(get_db)):
    cfg = _configurar()
    checkout = _checkout_por_ticket(db, cfg, request)
    response.headers.update(HEADERS)
    resultado = {'voltar': cfg.destino_cliente}
    if checkout.status == 'PAGO':
        return {**resultado, **_situacao_checkout(cfg, checkout)}
    if not stripe.novos_pagamentos_habilitados():
        raise HTTPException(409, 'Abra Apple Pay no checkout atualizado do Clubbar.')
    _exigir_checkout_vigente(checkout)
    try:
        if checkout.intent_id:
            intent = await _consultar_intent(cfg, checkout)
        else:
            intent = await _criar_intent(cfg, checkout)
        db.refresh(checkout, with_for_update=True)
        if checkout.status == 'PAGO':
            return {**resultado, **_situacao_checkout(cfg, checkout)}
        _exigir_checkout_vigente(checkout)
        if not checkout.intent_id:
            checkout.intent_id = intent['id']
        _dados_intent(intent, checkout)
    except (httpx.HTTPError, ValueError) as exc:
        raise stripe.erro_stripe() from exc
    db.commit()
    return {**resultado, 'conta': checkout.conta, 'chave_publica': cfg.chave_publica,
            'status': intent['status'], 'valor': str(checkout.valor),
            'client_secret': intent.get('client_secret') if intent['status'] in {'requires_payment_method', 'requires_confirmation'} else None}


def _validar_captura(dados, checkout):
    _dados_intent(dados, checkout)
    carteira = (((dados.get('latest_charge') or {}).get('payment_method_details') or {}).get('card') or {}).get('wallet') or {}
    if carteira.get('type') != 'apple_pay':
        raise HTTPException(409, 'Esta autorização não foi feita com o Apple Pay.')


def _reservar_venda(db, cfg, checkout, carrinho, intent, conta_pronta, *, capturado=False):
    _validar_captura(intent, checkout)
    if capturado:
        charge = intent.get('latest_charge') or {}
        if (charge.get('captured') is not True or charge.get('amount_refunded') != 0
                or charge.get('refunded') or charge.get('disputed')):
            raise HTTPException(409, 'A captura da Stripe requer conciliação manual.')
    campo_valor = 'amount_received' if capturado else 'amount_capturable'
    if (not carrinho or carrinho.sitcarrinho != 'ABERTO' or carrinho.cliente_id != checkout.cliente_id
            or carrinho.loja_id != checkout.loja_id or (not capturado and checkout.expira_em < _agora())
            or intent.get(campo_valor) != _centavos(checkout.valor)):
        raise HTTPException(409, 'A tentativa expirou ou o carrinho foi alterado.')
    stripe.garantir_sem_captura_stripe(db, checkout.carrinho_id)
    _verificar_pagamentos_pendentes(db, checkout.carrinho_id)
    loja = db.get(Loja, checkout.loja_id)
    vinculo = _conta_loja(db, cfg, loja)
    if not vinculo or vinculo.conta != checkout.conta or vinculo.titularfinanceiro_id != checkout.titularfinanceiro_id:
        raise HTTPException(409, 'Os recebimentos da loja mudaram. Reabra o checkout.')
    carrinho_id, total, itens_hash, itens = _resumo(db, loja, checkout.cliente_id)
    if (carrinho_id, total - checkout.vrcashbackusado, itens_hash) != (checkout.carrinho_id, checkout.valor, checkout.itens_hash):
        raise HTTPException(409, 'O carrinho mudou. Volte ao Clubbar para revisar a compra.')
    if not capturado and not conta_pronta:
        raise HTTPException(409, 'A Stripe ainda precisa liberar esta conta.')
    _validar_entrega(db, loja, json.loads(checkout.dadosentrega) if checkout.dadosentrega else None)
    # Toda a compra é validada e reservada antes da captura. Se uma regra da
    # compra falhar, a transação interna não deixa fichas nem cashback pendentes.
    with db.begin_nested():
        stripe_venda.preparar_venda(db, checkout, loja, itens, total)


def _enviar_confirmacao_stripe(venda_id):
    from app.routers.pagamentos import _enviar_confirmacao_produtos_sem_bloquear

    with SessionLocal() as db:
        _enviar_confirmacao_produtos_sem_bloquear(db, venda_id)


async def _processar(db, cfg, checkout, *, somente_capturado=False):
    from app.services.venda_gateway_service import criar_venda_paga_por_carrinho_gateway

    if checkout.status == 'PAGO':
        return {'status': 'PAGO'}
    if not checkout.intent_id:
        return {'status': 'PENDENTE'}
    intent = await _consultar_intent(cfg, checkout)
    if somente_capturado and intent['status'] != 'succeeded':
        return {'status': 'PENDENTE'}
    conta_pronta = False
    if checkout.status == 'ABERTO' and intent['status'] == 'requires_capture':
        conta_pronta = stripe.conta_pronta(await stripe.conta_stripe(cfg, checkout.conta))
    carrinho = _carrinho_travado(db, checkout.carrinho_id)
    db.refresh(checkout, with_for_update=True)
    if checkout.status == 'PAGO':
        return {'status': 'PAGO'}
    _dados_intent(intent, checkout)
    if intent['status'] == 'canceled':
        if checkout.status == 'CAPTURANDO':
            stripe_venda.cancelar_venda(db, checkout)
        checkout.status = 'CANCELADO'
        db.commit()
        return {'status': 'CANCELADO'}
    if intent['status'] not in {'requires_capture', 'succeeded'}:
        return {'status': 'PENDENTE'}
    mensagem_cancelamento = None
    if checkout.status == 'ABERTO' and intent['status'] == 'succeeded':
        _reservar_venda(db, cfg, checkout, carrinho, intent, conta_pronta, capturado=True)
        checkout.status = 'CAPTURANDO'
    elif checkout.status == 'ABERTO' and intent['status'] == 'requires_capture':
        try:
            _reservar_venda(db, cfg, checkout, carrinho, intent, conta_pronta)
        except HTTPException as exc:
            if exc.status_code >= 500:
                raise
            checkout.status = 'CANCELANDO'
            mensagem_cancelamento = str(exc.detail)
        else:
            checkout.status = 'CAPTURANDO'
    if checkout.status == 'CANCELANDO' and intent['status'] == 'requires_capture':
        db.commit()
        cancelado = await stripe.api(cfg, 'POST', f'/v1/payment_intents/{checkout.intent_id}/cancel',
                                    conta=checkout.conta, chave=f'clubbar-{checkout.referencia}-cancelar')
        if cancelado.get('status') != 'canceled':
            raise HTTPException(502, 'A Stripe ainda não confirmou o cancelamento.')
        checkout.status = 'CANCELADO'
        db.commit()
        return {'status': 'CANCELADO', 'mensagem': mensagem_cancelamento}
    if checkout.status != 'CAPTURANDO':
        raise HTTPException(409, 'Esta autorização requer conciliação.')
    # A venda pendente e suas fichas ficam reservadas antes da captura. Libere
    # os bloqueios do banco inclusive quando um webhook retomar a tentativa.
    db.commit()
    if intent['status'] == 'requires_capture':
        _validar_captura(intent, checkout)
        if intent.get('amount_capturable') != _centavos(checkout.valor):
            raise HTTPException(409, 'Valor autorizado divergente do checkout.')
        dados = {'amount_to_capture': _centavos(checkout.valor)}
        if checkout.vrtaxaclubbar:
            dados['application_fee_amount'] = _centavos(checkout.vrtaxaclubbar)
        await stripe.api(cfg, 'POST', f'/v1/payment_intents/{checkout.intent_id}/capture', conta=checkout.conta,
                         dados=dados, chave=f'clubbar-{checkout.referencia}-capturar')
        intent = await _consultar_intent(cfg, checkout)
    if intent['status'] != 'succeeded':
        return {'status': 'PENDENTE'}
    _validar_captura(intent, checkout)
    if intent.get('amount_received') != _centavos(checkout.valor):
        raise HTTPException(409, 'Valor recebido divergente do checkout.')
    _carrinho_travado(db, checkout.carrinho_id)
    db.refresh(checkout, with_for_update=True)
    if checkout.status == 'PAGO':
        return {'status': 'PAGO'}
    if checkout.venda_id is not None:
        stripe_venda.confirmar_venda(db, checkout)
    else:
        # Retoma capturas que já estavam em andamento antes do registro prévio da venda.
        resultado = await criar_venda_paga_por_carrinho_gateway(
            db, carrinho_id=checkout.carrinho_id, gateway='STRIPE', metodo_pagamento='APPLE_PAY',
            pagamento={'id': checkout.intent_id, 'value': checkout.valor, 'externalReference': checkout.referencia},
            checkout_origem=checkout,
        )
        checkout.venda_id = resultado['venda_id']
    checkout.status = 'PAGO'
    db.commit()
    await run_in_threadpool(_enviar_confirmacao_stripe, checkout.venda_id)
    return {'status': 'PAGO'}


@router.get('/situacao', include_in_schema=False)
def consultar_situacao(request: Request, response: Response, db: Session = Depends(get_db)):
    cfg = _configurar()
    checkout = _checkout_por_ticket(db, cfg, request)
    response.headers.update(HEADERS)
    return _situacao_checkout(cfg, checkout)


def _checkout_do_cliente(db, cfg, referencia, usuario):
    checkout = db.get(CheckoutStripe, referencia)
    if not checkout or checkout.metodo == 'PIX' or checkout.producao != cfg.producao:
        raise HTTPException(404, 'Tentativa de pagamento indisponível.')
    exigir_cliente_autenticado(usuario, checkout.cliente_id)
    return checkout


@router.get('/situacao-cliente', include_in_schema=False)
def consultar_situacao_cliente(
    response: Response, referencia: str = Query(pattern=r'^[a-f0-9]{32}$'),
    db: Session = Depends(get_db), usuario: dict = Depends(get_usuario_logado),
):
    cfg = _configurar()
    checkout = _checkout_do_cliente(db, cfg, referencia, usuario)
    response.headers.update(HEADERS)
    return _situacao_checkout(cfg, checkout)


@router.get('/retorno-cliente', include_in_schema=False)
def consultar_retorno_cliente(
    response: Response, referencia: str = Query(pattern=r'^[a-f0-9]{32}$'),
    db: Session = Depends(get_db), usuario: dict = Depends(get_usuario_logado),
):
    from app.routers.pagamentos import _valor_cashback_gerado

    checkout = _checkout_do_cliente(db, _configurar(), referencia, usuario)
    if checkout.status != 'PAGO' or not checkout.venda_id:
        raise HTTPException(409, 'O pagamento ainda não está disponível na Carteira.')
    venda = db.get(Venda, checkout.venda_id)
    if (not venda or venda.sitvenda != 'PAGA' or venda.cliente_id != checkout.cliente_id
            or venda.loja_id != checkout.loja_id):
        raise HTTPException(409, 'O pagamento ainda não está disponível na Carteira.')
    response.headers.update(HEADERS)
    return {'status': 'PAGO', 'loja_id': checkout.loja_id,
            'cashback_gerado': _valor_cashback_gerado(db, venda.venda_id)}


@router.post('/confirmar', include_in_schema=False)
async def confirmar(request: Request, response: Response, db: Session = Depends(get_db)):
    cfg = _configurar()
    checkout = _checkout_por_ticket(db, cfg, request)
    response.headers.update(HEADERS)
    try:
        resultado = await _processar(db, cfg, checkout)
        return _situacao_checkout(cfg, checkout) if resultado['status'] == 'PAGO' else resultado
    except (httpx.HTTPError, ValueError) as exc:
        raise stripe.erro_stripe() from exc


def _evento_webhook(body, assinatura, segredo):
    try:
        partes = [par.split('=', 1) for par in assinatura.split(',')]
        timestamp = next(valor for chave, valor in partes if chave == 't')
        esperado = hmac.new(segredo.encode(), timestamp.encode() + b'.' + body, hashlib.sha256).hexdigest()
        if abs(time.time() - int(timestamp)) > 300 or not any(
            chave == 'v1' and valor.isascii() and hmac.compare_digest(esperado, valor) for chave, valor in partes
        ):
            raise ValueError()
        return json.loads(body)
    except (ValueError, StopIteration) as exc:
        raise HTTPException(400, 'Assinatura Stripe inválida.') from exc


@router.post('/webhook', include_in_schema=False)
async def webhook(request: Request, db: Session = Depends(get_db)):
    cfg = _configurar()
    evento = _evento_webhook(await request.body(), request.headers.get('stripe-signature', ''), cfg.webhook)
    if evento.get('livemode') is not cfg.producao or not evento.get('account'):
        return {'ok': True}
    tipo = evento.get('type')
    if tipo == 'account.application.deauthorized':
        db.query(LojaStripe).filter_by(conta=evento['account'], producao=cfg.producao).update({'conectada': False})
        db.commit()
    elif tipo in {'payment_intent.amount_capturable_updated', 'payment_intent.succeeded', 'payment_intent.canceled'}:
        intent = evento['data']['object']
        checkout = db.query(CheckoutStripe).filter_by(conta=evento['account'], intent_id=intent['id'],
                                                      producao=cfg.producao).first()
        if checkout:
            try:
                if checkout.metodo == 'PIX':
                    from app.services import stripe_pix

                    await stripe_pix.processar(db, cfg, checkout)
                else:
                    await _processar(db, cfg, checkout)
            except (httpx.HTTPError, ValueError) as exc:
                raise stripe.erro_stripe() from exc
    return {'ok': True}
