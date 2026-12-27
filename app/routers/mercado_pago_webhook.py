from __future__ import annotations

import hashlib
import hmac
import logging
import re
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.core.config import (
    MERCADO_PAGO_CLIENT_ID, MERCADO_PAGO_WEBHOOK_SECRET,
    MERCADO_PAGO_WEBHOOK_SECRET_APPLE_PAY_DEV,
)
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.lojamercadopago import LojaMercadoPago
from app.models.reserva_ingresso import ReservaIngresso
from app.services.mercado_pago_service import buscar_pagamento_por_id, obter_token_loja
from app.services.venda_gateway_service import criar_venda_paga_por_carrinho_gateway
from app.services.reserva_mercado_pago_service import confirmar_pagamento_reserva_mp
from app.services.cashback_service import cancelar_uso_pendente
from app.services.compre_ganhe_reserva_service import liberar_reserva
from app.services import apple_pay_orders
from app.services import caixa_point_service as caixa_point, mercado_pago_point as point
from app.routers.pagamentos import _aplicar_order_apple_pay, _notificar_confirmacao_mercado_pago


router = APIRouter(tags=["Webhook Mercado Pago"])
logger = logging.getLogger(__name__)


def _assinatura_valida(request: Request, payment_id: str) -> bool:
    """Valida HMAC oficial quando a assinatura secreta foi configurada."""
    configurados = (MERCADO_PAGO_WEBHOOK_SECRET, MERCADO_PAGO_WEBHOOK_SECRET_APPLE_PAY_DEV)
    if not any(configurados):
        # A confirmação ainda consulta a API autenticada do vendedor; a
        # assinatura passa a ser obrigatória assim que o segredo for informado.
        return True
    # A interface de credenciais pode devolver a máscara em vez da chave.
    # Uma configuração inválida nunca deve habilitar o modo sem assinatura.
    secrets = [s for s in configurados if s and re.search(r'[a-zA-Z0-9]', s)]
    if not secrets:
        logger.error('Webhook Mercado Pago recusado: chave de assinatura inválida')
        return False
    assinatura = request.headers.get('x-signature', '')
    partes = dict(
        parte.strip().split('=', 1)
        for parte in assinatura.split(',')
        if '=' in parte
    )
    ts, recebida = partes.get('ts'), partes.get('v1')
    if not ts or not recebida or not re.fullmatch(r'[0-9a-f]{64}', recebida):
        logger.warning('Webhook Mercado Pago recusado: assinatura ausente ou incompleta')
        return False
    request_id = request.headers.get('x-request-id', '')
    # O Mercado Pago assina o data.id da URL, não o ID do corpo.
    data_id = (request.query_params.get('data.id') or '').strip().lower()
    manifest = (f'id:{data_id};' if data_id else '')
    if request_id:
        manifest += f'request-id:{request_id};'
    manifest += f'ts:{ts};'
    valida = any(hmac.compare_digest(
        hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest(),
        recebida,
    ) for secret in secrets)
    if not valida:
        logger.warning(
            'Webhook Mercado Pago recusado: HMAC divergente (data.id=%s, request-id=%s, ids_coincidem=%s)',
            bool(data_id), bool(request_id), not data_id or data_id == payment_id.lower(),
        )
    return valida


@router.post('/mercado-pago/webhook', include_in_schema=False)
async def receber_webhook_mercado_pago(request: Request):
    """Confirma somente após consultar o pagamento na API do Mercado Pago.

    O conteúdo da notificação não é suficiente para concluir uma venda; ele
    apenas informa qual pagamento consultar com o token OAuth da própria loja.
    """
    try:
        corpo = await request.json()
    except Exception:
        corpo = {}
    tipo = str(corpo.get('type') or request.query_params.get('type') or '').lower()
    payment_id = str(
        (corpo.get('data') or {}).get('id') or request.query_params.get('data.id') or ''
    ).strip()
    user_id = str(corpo.get('user_id') or request.query_params.get('user_id') or '').strip()
    eh_order = tipo in {'order', 'orders'}
    if not payment_id or (not eh_order and (tipo not in {'payment', 'payments'} or not user_id)):
        return {'ok': True, 'ignorado': True}
    if not _assinatura_valida(request, payment_id):
        application_id = str(corpo.get('application_id') or '').strip()
        railway_id = request.headers.get('x-railway-request-id', '')
        request_id = request.headers.get('x-request-id', '')
        logger.warning(
            'Webhook Mercado Pago: modo=%s, aplicacao=%s, request_id_railway=%s',
            'producao' if corpo.get('live_mode') is True else
            'teste' if corpo.get('live_mode') is False else 'desconhecido',
            ('corresponde' if application_id == MERCADO_PAGO_CLIENT_ID else 'divergente')
            if application_id and MERCADO_PAGO_CLIENT_ID else 'indisponivel',
            bool(railway_id and request_id and railway_id == request_id),
        )
        raise HTTPException(401, 'Assinatura do webhook Mercado Pago inválida.')
    query_payment_id = str(request.query_params.get('data.id') or '').strip()
    if query_payment_id and query_payment_id.lower() != payment_id.lower():
        raise HTTPException(400, 'Identificador do pagamento divergente.')

    db: Session = SessionLocal()
    try:
        if eh_order:
            dados = corpo.get('data') or {}
            ref_point = str(dados.get('external_reference') or '')
            eh_point = dados.get('type') == 'point' or ref_point.startswith(point.PREFIXO_REFERENCIA)
            checkout_point = None
            if point.ORDER_ID.fullmatch(payment_id):
                consulta_point = db.query(CheckoutMercadoPago).filter_by(metodo_solicitado=point.PAGAMENTO)
                if eh_point and ref_point:
                    checkout_point = consulta_point.filter_by(external_reference=ref_point).first()
                if not checkout_point:
                    checkout_point = consulta_point.filter_by(preference_id=payment_id).first()
            if checkout_point or eh_point:
                if not checkout_point:
                    return {'ok': True, 'ignorado': True}
                token, conta = await caixa_point.credencial_point(
                    db, checkout_point.loja_id, checkout_point.lojamercadopago_id,
                )
                if user_id and str(conta.mercadopago_user_id) != user_id:
                    return {'ok': True, 'ignorado': True}
                resultado = await caixa_point.consultar(
                    db, checkout_point, token, payment_id, origem='WEBHOOK',
                )
                return {'ok': True, 'status': resultado['status']}
            if not apple_pay_orders.id_valido(payment_id):
                return {'ok': True, 'ignorado': True}
            referencia = str((corpo.get('data') or {}).get('external_reference') or '')
            # A referência e o ID da order são únicos. O vínculo original
            # define a conta OAuth, inclusive após troca de titular da loja.
            consulta = db.query(CheckoutMercadoPago).filter_by(
                metodo_solicitado=apple_pay_orders.METODO,
            )
            # O evento pode chegar antes da resposta do POST.
            checkout = (consulta.filter_by(external_reference=referencia) if referencia
                        else consulta.filter_by(preference_id=payment_id)).first()
            if not checkout or not checkout.lojamercadopago_id:
                return {'ok': True, 'ignorado': True}
            token, conta = await obter_token_loja(db, checkout.loja_id, checkout.lojamercadopago_id)
            if user_id and str(conta.mercadopago_user_id) != user_id:
                return {'ok': True, 'ignorado': True}
            order = await apple_pay_orders.consultar(access_token=token, checkout=checkout, order_id=payment_id)
            if not order:
                raise HTTPException(503, 'Order ainda não confirmada pelo Mercado Pago.')
            resultado = await _aplicar_order_apple_pay(db, checkout, order, origem='WEBHOOK')
            return {'ok': True, 'status': resultado['status']}
        configuracoes = db.query(LojaMercadoPago).filter(
            LojaMercadoPago.mercadopago_user_id == user_id,
        ).all()
        if not configuracoes:
            return {'ok': True, 'ignorado': True}
        checkout = None
        ultimo_erro = None
        pagamento = None
        for configuracao in configuracoes:
            loja_token = configuracao.loja_id
            if loja_token is None:
                # Contas vinculadas ao titular financeiro podem atender várias
                # lojas. Um checkout histórico autoriza recuperar o token; o
                # pagamento ainda precisa corresponder ao checkout consultado.
                historico = db.query(CheckoutMercadoPago.loja_id).filter(
                    CheckoutMercadoPago.lojamercadopago_id == configuracao.lojamercadopago_id,
                    CheckoutMercadoPago.loja_id.isnot(None),
                ).first()
                if not historico:
                    continue
                loja_token = historico[0]
            try:
                token, conta = await obter_token_loja(db, int(loja_token), int(configuracao.lojamercadopago_id))
                pagamento = await buscar_pagamento_por_id(access_token=token, payment_id=payment_id)
            except HTTPException as erro:
                ultimo_erro = erro
                continue
            if not pagamento:
                continue
            referencia = str(pagamento.get('external_reference') or '')
            filtros = [
                CheckoutMercadoPago.external_reference == referencia,
                CheckoutMercadoPago.lojamercadopago_id == configuracao.lojamercadopago_id,
            ]
            if configuracao.loja_id is not None:
                filtros.append(CheckoutMercadoPago.loja_id == configuracao.loja_id)
            if referencia.startswith(point.PREFIXO_REFERENCIA):
                # Uma notificação de payment pode sinalizar o Pix da Point.
                # Só a Orders API confirma o pedido e baixa sua reserva de estoque.
                checkout_point = db.query(CheckoutMercadoPago).filter(
                    *filtros, CheckoutMercadoPago.metodo_solicitado == point.PAGAMENTO,
                ).first()
                if not checkout_point or str(conta.mercadopago_user_id) != user_id:
                    continue
                resultado = await caixa_point.consultar(db, checkout_point, token, origem='WEBHOOK')
                if pagamento.get('status') == 'approved' and resultado['status'] in caixa_point.EM_ABERTO:
                    raise HTTPException(503, 'O pagamento Point ainda aguarda a confirmação da ordem.')
                return {'ok': True, 'status': resultado['status']}
            checkout = db.query(CheckoutMercadoPago).filter(*filtros).with_for_update().first()
            if checkout:
                break
        if not checkout:
            if ultimo_erro:
                raise ultimo_erro
            return {'ok': True, 'ignorado': True}
        if getattr(checkout, 'metodo_solicitado', None) == apple_pay_orders.METODO:
            return {'ok': True, 'ignorado': True}
        status_checkout = str(checkout.status or '').upper()
        if status_checkout == 'REFUNDED':
            return {'ok': True, 'ignorado': True, 'motivo': 'checkout_encerrado'}
        status_pagamento = str(pagamento.get('status') or '').lower()
        if status_pagamento in {'rejected', 'cancelled', 'canceled', 'expired'} and not checkout.venda_id:
            if checkout.payment_id and str(checkout.payment_id) != payment_id:
                raise HTTPException(409, 'Identificador Mercado Pago divergente.')
            checkout.payment_id = payment_id
            checkout.status = status_pagamento.upper()
            cancelar_uso_pendente(db, checkout)
            liberar_reserva(db, referencia=checkout.external_reference)
            db.commit()
            return {'ok': True, 'status': checkout.status}
        if status_pagamento != 'approved':
            return {'ok': True, 'pendente': True}
        recebido = Decimal(str(pagamento.get('transaction_amount') or 0)).quantize(Decimal('0.01'))
        esperado = Decimal(str(checkout.valor or 0)).quantize(Decimal('0.01'))
        if recebido != esperado:
            raise HTTPException(409, 'Valor Mercado Pago divergente do checkout.')
        if checkout.payment_id and str(checkout.payment_id) != payment_id:
            raise HTTPException(409, 'Identificador Mercado Pago divergente.')
        if checkout.venda_id:
            _notificar_confirmacao_mercado_pago(db, checkout)
            return {'ok': True, 'venda_id': checkout.venda_id}

        if status_checkout in {'CANCELLED', 'CANCELED', 'EXPIRED', 'REJECTED'} and not checkout.reserva_ingresso_id:
            logger.error('Pagamento aprovado em checkout encerrado; conciliação necessária: checkout=%s pagamento=%s', checkout.checkout_mercadopago_id, payment_id)
            raise HTTPException(503, 'Pagamento aprovado em checkout encerrado; necessária conciliação.')

        if checkout.reserva_ingresso_id:
            resultado = await confirmar_pagamento_reserva_mp(
                db, checkout=checkout, pagamento=pagamento, access_token=token,
            )
            if resultado.get('estornado'):
                db.commit()
                return {'ok': True, 'estornado': True}
        else:
            resultado = await criar_venda_paga_por_carrinho_gateway(
                db,
                carrinho_id=int(checkout.carrinho_id),
                gateway='MERCADO_PAGO',
                pagamento={
                    **pagamento,
                    'value': float(recebido),
                    'externalReference': checkout.external_reference,
                },
                checkout_origem=checkout,
            )
        if not resultado.get('venda_id'):
            raise HTTPException(503, 'Pagamento aprovado sem venda vinculada; necessária conciliação.')
        checkout.payment_id = payment_id
        if checkout.metodo_solicitado == apple_pay_orders.METODO_PAYMENTS:
            checkout.preference_id = payment_id
        checkout.status = 'APPROVED'
        checkout.venda_id = resultado.get('venda_id')
        checkout.dsorigemconfirmacao = 'WEBHOOK'
        checkout.dtconfirmacao = datetime.now()
        db.commit()
        _notificar_confirmacao_mercado_pago(db, checkout)
        return {'ok': True, 'venda_id': checkout.venda_id}
    except HTTPException:
        db.rollback()
        raise
    except Exception as erro:
        db.rollback()
        raise HTTPException(500, 'Falha ao processar webhook Mercado Pago.') from erro
    finally:
        db.close()
