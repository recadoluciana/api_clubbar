import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import httpx
from fastapi import HTTPException
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from app.core.cliente_auth import exigir_cliente_autenticado
from app.models.cliente import Cliente
from app.models.loja import Loja
from app.models.stripe_connect import CheckoutStripe
from app.routers import stripe_apple_pay as checkout_stripe
from app.services import stripe_connect as stripe, stripe_venda
from app.services.cashback_service import dinheiro
from app.utils.documento import validar_cpf_responsavel


logger = logging.getLogger(__name__)
LOJA_FORRO_DO_X = 2
PREFIXO_PAGAMENTO = 'stripe-pix-'
PENDENTE = 'PIX_PENDENTE'
PRAZO_PIX = timedelta(minutes=30)


def habilitado(loja_id):
    return (stripe.novos_pagamentos_habilitados()
            and loja_id == LOJA_FORRO_DO_X
            and os.getenv('STRIPE_CONNECT_PIX_LOJA_ID', '').strip() == str(loja_id))


def referencia(pagamento_id):
    match = re.fullmatch(rf'{PREFIXO_PAGAMENTO}([a-f0-9]{{32}})', pagamento_id)
    return match.group(1) if match else None


def _agora():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _centavos(valor):
    return int(valor * 100)


def _configuracao():
    cfg = stripe.config()
    if not cfg or not cfg.pagamentos:
        raise HTTPException(503, 'Pix via Stripe indisponível no momento.')
    return cfg


async def _chamar_stripe(cfg, metodo, caminho, **kwargs):
    try:
        return await stripe.api(cfg, metodo, caminho, **kwargs)
    except (httpx.HTTPError, ValueError) as exc:
        raise stripe.erro_stripe() from exc


def _validar_intent(intent, checkout):
    if (intent.get('id') != checkout.intent_id
            or intent.get('currency') != 'brl'
            or intent.get('livemode') is not checkout.producao
            or intent.get('capture_method') != 'automatic'
            or intent.get('amount') != _centavos(checkout.valor)
            or (intent.get('application_fee_amount') or 0) != _centavos(checkout.vrtaxaclubbar)
            or intent.get('payment_method_types') != ['pix']
            or (intent.get('metadata') or {}).get('clubbar_checkout') != checkout.referencia):
        raise HTTPException(409, 'O pagamento Pix da Stripe diverge desta compra.')


async def _consultar_intent(cfg, checkout):
    intent = await _chamar_stripe(
        cfg, 'GET', f'/v1/payment_intents/{checkout.intent_id}', conta=checkout.conta,
        params={'expand[]': 'latest_charge'},
    )
    _validar_intent(intent, checkout)
    return intent


def _resultado(db, checkout):
    from app.routers.pagamentos import _valor_cashback_gerado

    status = 'PENDENTE' if checkout.status == PENDENTE else checkout.status
    resultado = {'status': status, 'pagamento_id': f'{PREFIXO_PAGAMENTO}{checkout.referencia}'}
    if status == 'PAGO':
        resultado['venda_id'] = checkout.venda_id
        resultado['cashback_gerado'] = _valor_cashback_gerado(db, checkout.venda_id)
    return resultado


async def _atualizar(db, cfg, checkout, intent, *, cancelar=False):
    if checkout.status != PENDENTE:
        return _resultado(db, checkout)
    expirado = checkout.expira_em <= _agora()
    status = intent['status']
    if (cancelar or expirado) and status in {'requires_action', 'requires_payment_method', 'requires_confirmation'}:
        try:
            await _chamar_stripe(
                cfg, 'POST', f'/v1/payment_intents/{checkout.intent_id}/cancel', conta=checkout.conta,
                chave=f'clubbar-pix-{checkout.referencia}-cancelar',
            )
        except HTTPException:
            intent = await _consultar_intent(cfg, checkout)
            if intent['status'] not in {'succeeded', 'canceled', 'processing'}:
                raise
        else:
            intent = await _consultar_intent(cfg, checkout)
        status = intent['status']
    if status == 'succeeded':
        charge = intent.get('latest_charge') or {}
        tipo = (charge.get('payment_method_details') or {}).get('type')
        if (tipo != 'pix' or intent.get('amount_received') != _centavos(checkout.valor)
                or charge.get('captured') is not True or charge.get('amount_refunded') != 0
                or charge.get('refunded') or charge.get('disputed')):
            raise HTTPException(409, 'O Pix precisa ser conciliado antes de liberar a compra.')
        stripe_venda.confirmar_venda(db, checkout)
        checkout.status = 'PAGO'
        db.commit()
        await run_in_threadpool(checkout_stripe._enviar_confirmacao_stripe, checkout.venda_id)
    elif status == 'canceled':
        stripe_venda.cancelar_venda(db, checkout)
        checkout.status = 'EXPIRADO' if expirado else 'CANCELADO'
        db.commit()
    return _resultado(db, checkout)


def _travar_checkout(db, checkout):
    checkout_stripe._carrinho_travado(db, checkout.carrinho_id)
    db.refresh(checkout, with_for_update=True)


async def processar(db, cfg, checkout, *, cancelar=False):
    _travar_checkout(db, checkout)
    if checkout.status != PENDENTE:
        return _resultado(db, checkout)
    intent = await _consultar_intent(cfg, checkout)
    return await _atualizar(db, cfg, checkout, intent, cancelar=cancelar)


def _cliente_pagador(db, cliente_id):
    cliente = db.get(Cliente, cliente_id)
    if not cliente or not cliente.nmcliente.strip() or not cliente.emailcliente.strip():
        raise HTTPException(422, 'Confira seu nome e e-mail no Perfil para pagar com Pix.')
    try:
        cpf = validar_cpf_responsavel(cliente.nrcpfcliente)
    except ValueError as exc:
        raise HTTPException(422, 'Informe um CPF válido no Perfil para pagar com Pix.') from exc
    return {
        'payment_method_data[type]': 'pix',
        'payment_method_data[billing_details][name]': cliente.nmcliente.strip(),
        'payment_method_data[billing_details][email]': cliente.emailcliente.strip(),
        'payment_method_data[billing_details][tax_id]': cpf,
        'payment_method_data[billing_details][address][country]': 'BR',
    }


async def _criar_checkout(db, cfg, loja, cliente_id, carrinho_id, total, snapshot, itens, cashback, entrega):
    stripe.garantir_sem_captura_stripe(db, carrinho_id)
    checkout_stripe._verificar_pagamentos_pendentes(db, carrinho_id)
    vinculo = stripe.vinculo(db, loja, cfg)
    if not vinculo or not stripe.titular_ativo(db, loja):
        raise HTTPException(409, 'A loja ainda não habilitou o Pix via Stripe.')
    conta = await _chamar_stripe(cfg, 'GET', f'/v1/accounts/{vinculo.conta}')
    if (conta.get('country') != 'BR' or not conta.get('charges_enabled') or not conta.get('payouts_enabled')
            or not stripe.conta_paga_tarifas(conta)
            or (conta.get('capabilities') or {}).get('pix_payments') != 'active'):
        raise HTTPException(409, 'A Stripe ainda não liberou o Pix para esta loja.')
    valor = total - cashback
    if valor < Decimal('0.50'):
        raise HTTPException(422, 'O valor a pagar com Pix deve ser de pelo menos R$ 0,50.')
    percentual = Decimal(str(loja.vrtaxaprod or 0))
    taxa = stripe.comissao(valor, percentual)
    if taxa >= valor:
        raise HTTPException(422, 'A comissão da loja precisa ser menor que o total da compra.')
    checkout = CheckoutStripe(
        referencia=uuid4().hex, carrinho_id=carrinho_id, cliente_id=cliente_id, loja_id=loja.loja_id,
        titularfinanceiro_id=vinculo.titularfinanceiro_id, conta=vinculo.conta, producao=cfg.producao,
        metodo='PIX', status=PENDENTE, expira_em=_agora() + PRAZO_PIX, itens_hash=snapshot, valor=valor,
        percentual=percentual, vrtaxaclubbar=taxa, vrcashbackusado=cashback,
        dadosentrega=json.dumps(entrega) if entrega else None,
    )
    dados = {
        'amount': _centavos(valor), 'currency': 'brl', 'capture_method': 'automatic',
        'allowed_payment_method_types[]': 'pix', 'metadata[clubbar_checkout]': checkout.referencia,
        'description': 'Compra Clubbar · Pix',
    }
    if taxa:
        dados['application_fee_amount'] = _centavos(taxa)
    intent = await _chamar_stripe(
        cfg, 'POST', '/v1/payment_intents', dados=dados, conta=checkout.conta,
        chave=f'clubbar-pix-{checkout.referencia}-criar',
    )
    checkout.intent_id = intent['id']
    _validar_intent(intent, checkout)
    db.add(checkout)
    stripe_venda.preparar_venda(db, checkout, loja, itens, total, metodo='PIX')
    db.commit()
    return checkout


async def iniciar(db, payload, usuario):
    exigir_cliente_autenticado(usuario, payload.cliente_id)
    if payload.usuario_id is not None or payload.origem_checkout != 'CLIENT' or not habilitado(payload.loja_id):
        raise HTTPException(403, 'Pix via Stripe indisponível para esta compra.')
    cfg = _configuracao()
    loja = db.get(Loja, payload.loja_id)
    if not loja or loja.sitloja != 'ATIVA' or loja.organizacao_id != payload.organizacao_id:
        raise HTTPException(404, 'Estabelecimento não encontrado.')
    pagador = _cliente_pagador(db, payload.cliente_id)
    try:
        entrega = checkout_stripe.EnderecoEntregaIn.model_validate(payload.entrega).model_dump() if payload.entrega else None
    except ValidationError as exc:
        raise HTTPException(422, 'Confira os dados de entrega antes de pagar.') from exc
    checkout_stripe._validar_entrega(db, loja, entrega)
    valor_cashback = Decimal(str(payload.valor_cashback or 0)) if payload.usar_cashback else Decimal('0')
    if not valor_cashback.is_finite():
        raise HTTPException(422, 'O valor do cashback é inválido.')
    cashback = dinheiro(valor_cashback)
    db.commit()
    carrinho_id, total, snapshot, itens = checkout_stripe._resumo(db, loja, payload.cliente_id)
    carrinho = checkout_stripe._carrinho_travado(db, carrinho_id)
    if (not carrinho or carrinho.sitcarrinho != 'ABERTO' or carrinho.cliente_id != payload.cliente_id
            or carrinho.loja_id != payload.loja_id):
        raise HTTPException(409, 'Carrinho indisponível para pagamento.')
    if payload.valor_total_confirmado is not None and total - cashback != payload.valor_total_confirmado:
        raise HTTPException(409, 'O carrinho mudou. Revise a compra antes de pagar.')

    checkout = db.query(CheckoutStripe).filter_by(
        carrinho_id=carrinho_id, cliente_id=payload.cliente_id, producao=cfg.producao,
        metodo='PIX', status=PENDENTE,
    ).with_for_update().one_or_none()
    if checkout:
        intent = await _consultar_intent(cfg, checkout)
        if checkout.expira_em <= _agora() or intent['status'] in {'canceled', 'succeeded'}:
            estado = await _atualizar(db, cfg, checkout, intent)
            if estado['status'] != 'PENDENTE':
                raise HTTPException(409, 'Confira a situação do Pix antes de iniciar outra compra.')
        if (checkout.itens_hash != snapshot or checkout.valor != total - cashback
                or checkout.vrcashbackusado != cashback
                or (json.loads(checkout.dadosentrega) if checkout.dadosentrega else None) != entrega):
            raise HTTPException(409, 'Há um Pix pendente para este carrinho. Cancele-o antes de alterar a compra.')
    else:
        checkout = await _criar_checkout(
            db, cfg, loja, payload.cliente_id, carrinho_id, total, snapshot, itens, cashback, entrega,
        )
        _travar_checkout(db, checkout)
        intent = await _consultar_intent(cfg, checkout)

    if checkout.status != PENDENTE or checkout.expira_em <= _agora():
        raise HTTPException(409, 'Reabra o Pix para conferir a situação da compra.')
    if intent['status'] in {'requires_confirmation', 'requires_payment_method'}:
        pagador['payment_method_options[pix][expires_at]'] = int(checkout.expira_em.replace(tzinfo=timezone.utc).timestamp())
        pagador['return_url'] = cfg.destino_cliente
        try:
            intent = await stripe.api(
                cfg, 'POST', f'/v1/payment_intents/{checkout.intent_id}/confirm',
                dados=pagador, conta=checkout.conta, chave=f'clubbar-pix-{checkout.referencia}-confirmar',
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in {400, 402, 403}:
                atual = await _consultar_intent(cfg, checkout)
                if atual['status'] in {'requires_confirmation', 'requires_payment_method'}:
                    await _atualizar(db, cfg, checkout, atual, cancelar=True)
            raise stripe.erro_stripe() from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise stripe.erro_stripe() from exc
        _validar_intent(intent, checkout)
    qr = (intent.get('next_action') or {}).get('pix_display_qr_code') or {}
    if intent['status'] != 'requires_action' or not qr.get('data') or not qr.get('expires_at'):
        raise HTTPException(409, 'O Pix ainda está em processamento. Confira sua carteira antes de tentar novamente.')
    checkout.expira_em = datetime.fromtimestamp(qr['expires_at'], timezone.utc).replace(tzinfo=None)
    resultado = {
        **_resultado(db, checkout), 'pix_copia_cola': qr['data'],
        'pix_expiration_date': checkout.expira_em.replace(tzinfo=timezone.utc).isoformat(),
        'valor_total': float(checkout.valor),
    }
    db.commit()
    return resultado


def _checkout_cliente(db, cfg, referencia_checkout, usuario):
    checkout = db.get(CheckoutStripe, referencia_checkout)
    if not checkout or checkout.metodo != 'PIX' or checkout.producao != cfg.producao:
        raise HTTPException(404, 'Pix não encontrado.')
    exigir_cliente_autenticado(usuario, checkout.cliente_id)
    return checkout


async def consultar(db, referencia_checkout, usuario, *, cancelar=False):
    cfg = _configuracao()
    checkout = _checkout_cliente(db, cfg, referencia_checkout, usuario)
    resultado = await processar(db, cfg, checkout, cancelar=cancelar)
    if cancelar and resultado['status'] not in {'CANCELADO', 'EXPIRADO'}:
        raise HTTPException(409, 'O Pix não pode ser cancelado. Confira a situação na carteira.')
    return resultado


async def reconciliar(db, cliente_id):
    cfg = stripe.config()
    if not cfg or not cfg.pagamentos:
        return []
    pendentes = db.query(CheckoutStripe).filter_by(
        cliente_id=cliente_id, producao=cfg.producao, metodo='PIX', status=PENDENTE,
    ).order_by(CheckoutStripe.expira_em).limit(20).all()
    confirmados = []
    for checkout in pendentes:
        ref = checkout.referencia
        try:
            resultado = await processar(db, cfg, checkout)
            db.commit()
            if resultado['status'] == 'PAGO':
                confirmados.append(resultado)
        except HTTPException:
            db.rollback()
            logger.warning('Pix Stripe pendente de conciliação referencia=%s', ref)
    return confirmados
