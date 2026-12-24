from decimal import Decimal
import hashlib
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import get_usuario_logado
from app.database import get_db
from app.models.carrinho import Carrinho
from app.models.checkout_cielo_google_pay import CheckoutCieloGooglePay as Checkout
from app.models.loja import Loja
from app.routers.pagamentos import _exigir_revisao_precos_campanha, _recalcular_itens_carrinho
from app.routers.stripe_apple_pay import _verificar_pagamentos_pendentes
from app.services import cielo_google_pay as cielo
from app.services.carrinho_service import get_carrinho
from app.services.stripe_connect import garantir_sem_captura_stripe


router = APIRouter(prefix='/pagamentos/cielo/google-pay', tags=['Google Pay Cielo Sandbox'])


class PagamentoIn(BaseModel):
    loja_id: int = Field(gt=0)
    valor_centavos: int = Field(gt=0)
    token: SecretStr


def _contexto(db, loja_id, usuario):
    cfg = cielo.configuracao()
    sub = str(usuario.get('sub', ''))
    if not cfg or usuario.get('role') != 'cliente' or not sub.isdecimal():
        return None
    cliente_id = int(sub)
    if loja_id not in cfg.lojas or cliente_id not in cfg.clientes:
        return None
    loja = db.query(Loja).filter_by(loja_id=loja_id, sitloja='ATIVA').first()
    return (cfg, cliente_id, loja) if loja else None


def _resposta(checkout):
    return {'pedido': checkout.pedido, 'status': checkout.status, 'venda_id': checkout.venda_id,
            'split_confirmado': checkout.venda_id is not None}


@router.get('/lojas/{loja_id}')
def disponibilidade(loja_id: int, db: Session = Depends(get_db), usuario: dict = Depends(get_usuario_logado)):
    contexto = _contexto(db, loja_id, usuario)
    if not contexto:
        return {'disponivel': False}
    cfg, cliente_id, _ = contexto
    pendente = db.query(Checkout).filter_by(loja_id=loja_id, cliente_id=cliente_id, status='PENDENTE').first()
    return {'disponivel': True, 'merchant_id': cfg.merchant_id,
            'pedido_pendente': pendente.pedido if pendente else None}


async def _confirmar(db, cfg, checkout):
    if checkout.status != 'PENDENTE':
        return _resposta(checkout)
    if checkout.merchant_id != cfg.merchant_id:
        raise HTTPException(409, 'A conta sandbox original precisa estar configurada para esta consulta.')
    dados = await cielo.consultar(cfg, checkout.pedido, checkout.payment_id)
    pagamento = dados.get('Payment')
    if not isinstance(pagamento, dict):
        return _resposta(checkout)
    db.query(Carrinho).filter_by(carrinho_id=checkout.carrinho_id).with_for_update().first()
    db.refresh(checkout, with_for_update=True)
    if checkout.status != 'PENDENTE':
        return _resposta(checkout)
    payment_id = cielo.uuid_pagamento(pagamento.get('PaymentId'))
    if (dados.get('MerchantOrderId') != checkout.pedido or not payment_id
            or (checkout.payment_id and checkout.payment_id != payment_id)
            or pagamento.get('Amount') != checkout.valor_centavos):
        raise HTTPException(409, 'A resposta da Cielo sandbox divergiu do pedido. Confira a conciliação.')
    status = pagamento.get('Status')
    if status == 2:
        if not cielo.split_confirmado(pagamento, master=checkout.merchant_id, seller=checkout.seller_id,
                                    valor=checkout.valor_centavos, percentual=checkout.percentual):
            raise HTTPException(409, 'Pagamento confirmado no sandbox, aguardando conferência do split.')
        from app.services.venda_gateway_service import criar_venda_paga_por_carrinho_gateway

        venda = await criar_venda_paga_por_carrinho_gateway(
            db, carrinho_id=checkout.carrinho_id, gateway='CIELO_SANDBOX', checkout_origem=checkout,
            metodo_pagamento='CREDITO', pagamento={
                'id': payment_id, 'externalReference': checkout.pedido,
                'value': Decimal(checkout.valor_centavos) / 100,
            },
        )
        checkout.venda_id = venda['venda_id']
        checkout.status = 'PAGO'
    elif status in (3, 10, 11, 13):
        checkout.status = 'RECUSADO'
    checkout.payment_id = payment_id
    resultado = _resposta(checkout)
    db.commit()
    return resultado


@router.post('')
async def pagar(payload: PagamentoIn, db: Session = Depends(get_db), usuario: dict = Depends(get_usuario_logado)):
    contexto = _contexto(db, payload.loja_id, usuario)
    if not contexto:
        raise HTTPException(404, 'Google Pay de homologação indisponível.')
    cfg, cliente_id, loja = contexto
    try:
        token = cielo.TokenCarteira.ler(payload.token.get_secret_value())
    except ValueError:
        raise HTTPException(422, 'Abra o Google Pay para selecionar um cartão de teste.') from None
    digest = hashlib.sha256(token.mensagem.encode('utf-8')).hexdigest()
    anterior = db.query(Checkout).filter_by(token_hash=digest, cliente_id=cliente_id, loja_id=loja.loja_id).first()
    if anterior:
        return await _confirmar(db, cfg, anterior)

    carrinho = db.query(Carrinho).filter_by(
        cliente_id=cliente_id, loja_id=loja.loja_id, organizacao_id=loja.organizacao_id,
        usuario_id=None, sitcarrinho='ABERTO',
    ).with_for_update().first()
    if not carrinho:
        raise HTTPException(409, 'Carrinho de teste indisponível.')
    pendente = db.query(Checkout).filter_by(carrinho_id=carrinho.carrinho_id, status='PENDENTE').first()
    if pendente:
        return _resposta(pendente)
    garantir_sem_captura_stripe(db, carrinho.carrinho_id)
    _verificar_pagamentos_pendentes(db, carrinho.carrinho_id)
    resumo = get_carrinho(db, cliente_id, loja.loja_id, commit_revisao=False)
    _exigir_revisao_precos_campanha(resumo)
    itens, valor = _recalcular_itens_carrinho(db, (resumo or {}).get('itens') or [], loja.loja_id, loja.organizacao_id)
    if not itens or any(item.get('produto_brinde_id') or item.get('evento_produto_id') for item in itens):
        raise HTTPException(409, 'Escolha produtos de retirada sem brindes para o teste.')
    centavos = int(Decimal(str(valor)).quantize(Decimal('0.01')) * 100)
    if centavos != payload.valor_centavos:
        raise HTTPException(409, 'O total do carrinho mudou. Revise a compra.')
    taxa = loja.vrtaxaprod
    if not 0 < taxa < 100:
        raise HTTPException(409, 'Configure o percentual de split da loja em homologação.')
    pedido = uuid4().hex
    checkout = Checkout(pedido=pedido, carrinho_id=carrinho.carrinho_id, cliente_id=cliente_id,
                        loja_id=loja.loja_id, merchant_id=cfg.merchant_id, seller_id=cfg.lojas[loja.loja_id],
                        valor_centavos=centavos, percentual=taxa, token_hash=digest, status='PENDENTE')
    transacao = cielo.montar_transacao(pedido=pedido, valor=centavos, seller=checkout.seller_id,
                                     percentual=taxa, token=token)
    db.add(checkout)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, 'Este teste já foi enviado. Confira o status.') from None

    # O pedido fica registrado antes da chamada. Em caso de timeout, só consulte.
    resposta = await cielo.enviar(cfg, transacao)
    pagamento = resposta.get('Payment')
    if isinstance(pagamento, dict) and resposta.get('MerchantOrderId') == pedido:
        payment_id = cielo.uuid_pagamento(pagamento.get('PaymentId'))
        if payment_id:
            db.refresh(checkout, with_for_update=True)
            checkout.payment_id = payment_id
            db.commit()
    return await _confirmar(db, cfg, checkout)


@router.get('/pedidos/{pedido}')
async def status(pedido: str, db: Session = Depends(get_db), usuario: dict = Depends(get_usuario_logado)):
    if not cielo.configuracao():
        raise HTTPException(404, 'Google Pay de homologação indisponível.')
    checkout = db.get(Checkout, pedido)
    contexto = _contexto(db, checkout.loja_id, usuario) if checkout else None
    if not contexto or checkout.cliente_id != contexto[1]:
        raise HTTPException(404, 'Pedido de teste não encontrado.')
    return await _confirmar(db, contexto[0], checkout)
