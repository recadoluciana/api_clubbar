from decimal import Decimal

from fastapi import HTTPException

from app.models.itvenda import ItVenda
from app.models.pagvenda import PagVenda
from app.models.reserva_compre_ganhe import ReservaCompreGanhe
from app.models.venda import Venda
from app.services.cashback_service import (
    cancelar_uso_pendente, confirmar_uso, dinheiro, gerar_cashback_venda,
    reservar_uso, vincular_uso_ao_checkout,
)
from app.services.compre_ganhe_reserva_service import concluir_reserva, liberar_reserva, reservar_para_pagamento
from app.services.cortesia_produto_service import validar_cortesias_da_venda
from app.services.pagamento_status_service import set_venda_como_paga
from app.services.venda_service import adicionar_itens_produto_venda


def _ratear_comissao(db, checkout, total):
    itens = db.query(ItVenda).filter_by(venda_id=checkout.venda_id).order_by(ItVenda.itvenda_id).all()
    acumulado = Decimal('0')
    rateado = Decimal('0')
    for item in itens:
        acumulado += dinheiro(item.vrunititvenda) * item.qtitvenda
        taxa = dinheiro(checkout.vrtaxaclubbar * acumulado / total)
        item.pctaxaitvenda = checkout.percentual
        item.vrtaxaitvenda = taxa - rateado
        rateado = taxa
    if acumulado != total or rateado != checkout.vrtaxaclubbar:
        raise HTTPException(409, 'Os itens da venda não correspondem ao total da compra.')


def preparar_venda(db, checkout, loja, itens, total, *, metodo='APPLE_PAY'):
    venda = Venda(loja_id=loja.loja_id, organizacao_id=loja.organizacao_id,
                  cliente_id=checkout.cliente_id, carrinho_id=checkout.carrinho_id,
                  tipovenda='PRODUTO', sitvenda='PENDENTE', totalvenda=total)
    db.add(venda)
    db.flush()
    checkout.venda_id = venda.venda_id
    if checkout.vrcashbackusado:
        reservado, debitos = reservar_uso(
            db, cliente_id=checkout.cliente_id, organizacao_id=loja.organizacao_id,
            loja_id=loja.loja_id, total_produtos=total, valor_solicitado=checkout.vrcashbackusado,
        )
        if reservado != checkout.vrcashbackusado:
            raise HTTPException(409, 'O saldo de cashback mudou. Atualize o resumo antes de pagar.')
        vincular_uso_ao_checkout(db, debitos, checkout)
    reservar_para_pagamento(db, itens=itens, carrinho_id=checkout.carrinho_id, referencia=checkout.referencia)
    adicionar_itens_produto_venda(db, venda_id=venda.venda_id, itens=itens)
    db.add(PagVenda(venda_id=venda.venda_id, provedor='STRIPE', dsmetodopag=metodo,
                    sitpagvenda='PENDENTE', vrpagvenda=checkout.valor, checkout_id=checkout.intent_id,
                    idtransacaopagvenda=checkout.intent_id, reference_id=checkout.referencia))
    db.flush()
    validar_cortesias_da_venda(db, venda.venda_id)
    _ratear_comissao(db, checkout, total)


def cancelar_venda(db, checkout):
    if checkout.venda_id is None:
        return
    venda = db.query(Venda).filter_by(venda_id=checkout.venda_id).with_for_update().one()
    pagamento = _pagamento_pendente(db, checkout)
    if venda.sitvenda != 'PENDENTE':
        raise HTTPException(409, 'A venda Stripe precisa ser conciliada.')
    cancelar_uso_pendente(db, checkout)
    liberar_reserva(db, referencia=checkout.referencia)
    venda.sitvenda = 'CANCELADA'
    pagamento.sitpagvenda = 'CANCELADO'


def confirmar_venda(db, checkout):
    from app.services.venda_gateway_service import _criar_delivery

    _pagamento_pendente(db, checkout)
    set_venda_como_paga(db, venda_id=checkout.venda_id, gateway='STRIPE',
                        payload={'id': checkout.intent_id, 'status': 'succeeded'})
    _criar_delivery(db, checkout, checkout.venda_id)
    if checkout.vrcashbackusado:
        confirmar_uso(db, checkout, checkout.venda_id)
    gerar_cashback_venda(db, checkout.venda_id)
    if db.query(ReservaCompreGanhe).filter_by(referencia=checkout.referencia).first():
        concluir_reserva(db, referencia=checkout.referencia, venda_id=checkout.venda_id)


def _pagamento_pendente(db, checkout):
    pagamento = db.query(PagVenda).filter_by(venda_id=checkout.venda_id, provedor='STRIPE',
        checkout_id=checkout.intent_id, reference_id=checkout.referencia, sitpagvenda='PENDENTE').with_for_update().first()
    if not pagamento or pagamento.vrpagvenda != checkout.valor:
        raise HTTPException(409, 'O pagamento Stripe diverge da venda registrada.')
    return pagamento
