# app/routers/pagamentos.py
from __future__ import annotations

import json
import traceback
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict
from contextlib import nullcontext
from decimal import Decimal, ROUND_HALF_UP

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from app.database import get_db
from app.core.security import get_usuario_logado
from app.core.cliente_auth import exigir_cliente_autenticado
from app.schemas.pagamentos import (
    CriarPedidoEntregaIn,
    PagarNovoIn,
    ResgatarCortesiaProdutoIn,
)

from app.models.carrinho import Carrinho
from app.models.itcarrinho import ItCarrinho
from app.models.itvenda import ItVenda
from app.models.pagvenda import PagVenda
from app.models.pedidoentrega import PedidoEntrega
from app.models.venda import Venda
from app.models.produto import Produto
from app.models.loja import Loja
from app.models.cardapio import Cardapio, CardapioItem, CardapioVersao, CardapioVersaoCategoria
from app.models.categoria import Categoria
from app.models.eventolote import EventoLote
from app.models.eventolotepreco import EventoLotePreco
from app.models.cashback_movimento import CashbackMovimento
from app.models.cliente import Cliente
from app.models.checkout_asaas import CheckoutAsaas
from app.models.checkout_asaas_item import CheckoutAsaasItem
from app.services.compre_ganhe_reserva_service import reservar_para_pagamento, liberar_reserva
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.lojamercadopago import LojaMercadoPago
from app.models.reserva_ingresso import ReservaIngresso
from app.core.config import APP_ENV, ASAAS_API_KEY, ASAAS_CLUBBAR_WALLET_ID, MERCADO_PAGO_PUBLIC_KEY

from app.services.carrinho_service import get_carrinho
from app.services.precos_cardapio import preco_item_loja
from app.services.campanhas_grupo import preco_grupo


from app.services.cliente_service import get_cliente
from app.services.localidade_entrega_service import resolver_localidade_entrega
from app.services.venda_service import criar_ou_obter_venda_idempotente, gerar_token_qr
from app.services.validade_evento_produto import evento_do_item, validar_itens_evento_para_compra
from app.services.pagamento_status_service import set_venda_como_paga
from app.services.notificacao_produtos_service import enviar_produtos_confirmados_da_venda
from app.services.notificacao_ingressos_service import enviar_ingressos_confirmados_da_venda

from app.routers.produtos import calcular_preco_final, _itens_cardapio_em_exibicao
from app.services.cortesia_produto_service import (
    validar_cliente_sem_cortesia_pendente,
    validar_cortesia_disponivel,
)
from app.utils.datetime_utils import FUSO_BRASIL

from app.services.asaas_service import (
    obter_ou_criar_customer_asaas,
    criar_checkout_asaas,
    criar_referencia_checkout_asaas,
    buscar_pagamento_confirmado_por_checkout,
    buscar_pagamento_confirmado_por_qrcode_pix,
    buscar_pagamento_confirmado_por_referencia,
    buscar_cobranca_por_referencia,
    CriacaoCobrancaAsaasRecusada,
    atualizar_cliente_por_customer_asaas,
    criar_cobranca_pix_asaas,
    obter_ou_criar_customer_asaas_loja,
    buscar_pagamento_confirmado_por_id,
    confirmar_pagamento_sandbox_asaas,
    cancelar_pagamento_asaas,
    cancelar_checkout_asaas,
    excluir_qrcode_pix_estatico_asaas,
    validar_endereco_cobranca_para_cartao,
)
from app.services.cashback_service import reservar_uso, vincular_uso_ao_checkout, cancelar_uso_pendente
from app.services.onboarding_parceiro_service import validar_publicacao_loja
from app.services.asaas_split_service import obter_conta_asaas_da_loja, montar_splits_pagamento
from app.services.asaas_webhook_service import garantir_webhook_pagamentos_asaas
from app.services import apple_pay_orders, stripe_apple_pay_piloto, stripe_pix
from app.services.gateway_checkout import GatewayCheckout, exigir_gateway, gateway_ativo
from app.services.stripe_connect import garantir_sem_captura_stripe
from app.services.mercado_pago_comprador import dados_basicos, dados_pagador_cartao
from app.services.mercado_pago_service import (
    buscar_pagamento_por_id as buscar_pagamento_mercado_pago_por_id,
    cancelar_pagamento_por_id as cancelar_pagamento_mercado_pago_por_id,
    buscar_pagamento_por_referencia as buscar_pagamento_mercado_pago,
    criar_pagamento_pix as criar_pagamento_pix_mercado_pago,
    criar_pagamento_cartao as criar_pagamento_cartao_mercado_pago,
    item_pagamento_cartao,
    criar_order_checkout_pro as criar_order_checkout_pro_mercado_pago,
    criar_preferencia as criar_preferencia_mercado_pago,
    obter_token_loja as obter_token_mercado_pago_loja,
    pix_em_sandbox,
)
from app.services.campanha_doacao_service import (
    obter_campanha_doacao_vigente,
    registrar_snapshot_doacao,
    validar_campanha_para_split,
)
from app.routers import mercado_pago_cartoes_teste, stripe_apple_pay
from app.utils.datetime_utils import iso_utc

router = APIRouter(prefix="/pagamentos", tags=["Pagamentos"])


def _exigir_revisao_precos_campanha(carrinho):
    if (carrinho or {}).get('precos_atualizados'):
        raise HTTPException(409, 'O preço de um produto mudou. Volte ao carrinho e revise os valores antes de pagar.')


def _exigir_valor_positivo(valor: float) -> None:
    if Decimal(str(valor)) <= 0:
        raise HTTPException(422, "O valor do pagamento deve ser maior que zero.")


def _calcular_comissao_produtos_mercado_pago(
    valor_venda: float,
    percentual_loja: object,
) -> Decimal:
    """Calcula a comissão do Clubbar sem alterar o valor do comprador.

    A porcentagem vem sempre do estabelecimento. O valor é enviado ao Mercado
    Pago como ``marketplace_fee`` e é descontado do recebimento do parceiro.
    """
    percentual = Decimal(str(percentual_loja or 0))
    if percentual < 0 or percentual > 100:
        raise HTTPException(422, "Taxa de produtos do estabelecimento inválida.")
    return (Decimal(str(valor_venda)) * percentual / Decimal("100")).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )


def _enviar_confirmacao_produtos_sem_bloquear(db: Session, venda_id: int) -> None:
    """O e-mail é complementar: uma falha nele não altera a venda já paga."""
    try:
        enviar_produtos_confirmados_da_venda(db, venda_id)
    except Exception as exc:
        print("[PRODUTO] Não foi possível enviar e-mail:", repr(exc))


def _notificar_confirmacao_mercado_pago(
    db: Session, checkout: CheckoutMercadoPago
) -> bool:
    """Envia a confirmação uma única vez, sem colocar a venda em risco.

    A venda já foi confirmada e commitada quando esta função é chamada. Se o
    Brevo/SMTP falhar, não registramos o marco: uma consulta posterior da
    compra pode tentar novamente. Assim, falha de e-mail nunca perde produto
    nem impede a retirada na Carteira.
    """
    if not checkout.venda_id or checkout.dtemailconfirmacao:
        return False
    try:
        enviar = (enviar_ingressos_confirmados_da_venda
                  if checkout.reserva_ingresso_id is not None
                  else enviar_produtos_confirmados_da_venda)
        enviado = enviar(db, int(checkout.venda_id))
        if not enviado:
            return False
        checkout.dtemailconfirmacao = datetime.now()
        db.commit()
        return True
    except Exception as exc:
        db.rollback()
        print("[MERCADO_PAGO] Não foi possível enviar e-mail:", repr(exc))
        return False


def _sincronizar_checkout_de_reserva_confirmada(
    db: Session, checkout: CheckoutAsaas
) -> bool:
    """Fecha tentativas antigas de ingresso que já possuem uma venda.

    Versões anteriores finalizavam a reserva, mas podiam deixar o checkout
    correspondente como ``PENDING``. Isso fazia a reconciliação de abertura
    do Client anunciar a mesma confirmação a cada recarregamento.
    """
    reserva_id = getattr(checkout, "reserva_ingresso_id", None)
    if not reserva_id:
        return False

    reserva = (
        db.query(ReservaIngresso)
        .filter(ReservaIngresso.reserva_ingresso_id == reserva_id)
        .first()
    )
    venda_id = getattr(reserva, "venda_id", None) if reserva else None
    if not venda_id:
        return False

    checkout.venda_id = venda_id
    checkout.status = "PAID"
    if not getattr(checkout, "dtconfirmacao", None):
        checkout.dtconfirmacao = datetime.now()
    db.commit()
    return True


@router.post('/resgatar-cortesia-produto')
async def resgatar_cortesia_produto_direta(
    payload: ResgatarCortesiaProdutoIn,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    """Resgata uma cortesia diretamente na carteira, sem exibir o carrinho ao cliente."""
    exigir_cliente_autenticado(usuario, payload.cliente_id)

    try:
        validar_publicacao_loja(db, payload.loja_id)
        loja = (
            db.query(Loja)
            .filter(
                Loja.loja_id == payload.loja_id,
                Loja.organizacao_id == payload.organizacao_id,
            )
            .first()
        )
        if not loja:
            raise HTTPException(status_code=404, detail='Estabelecimento não encontrado.')

        # O bloqueio da conta do cliente serializa resgates simultâneos e
        # garante a regra de uma cortesia pendente por vez.
        cliente = (
            db.query(Cliente)
            .filter(Cliente.cliente_id == payload.cliente_id)
            .with_for_update()
            .first()
        )
        if not cliente:
            raise HTTPException(status_code=404, detail='Cliente não encontrado.')
        agora = datetime.now(FUSO_BRASIL).replace(tzinfo=None)
        cardapio_item = db.query(Cardapio.evento_id).join(CardapioVersao, CardapioVersao.cardapio_id == Cardapio.cardapio_id).join(CardapioItem, CardapioItem.cardapioversao_id == CardapioVersao.cardapioversao_id).filter(CardapioItem.cardapioitem_id == payload.cardapioitem_id).first()
        evento_id = cardapio_item[0] if cardapio_item else None
        itens_visiveis = _itens_cardapio_em_exibicao(db, payload.loja_id, agora, evento_id=evento_id)
        item_visivel = None
        for candidato in itens_visiveis.values():
            if int(candidato.cardapioitem_id) == payload.cardapioitem_id:
                item_visivel = candidato
                break
        if not item_visivel:
            raise HTTPException(status_code=404, detail='Produto não está disponível neste cardápio.')

        item = (
            db.query(CardapioItem)
            .filter(CardapioItem.cardapioitem_id == payload.cardapioitem_id)
            .with_for_update()
            .first()
        )
        produto = (
            db.query(Produto)
            .filter(
                Produto.produto_id == item.produto_id,
                Produto.organizacao_id == payload.organizacao_id,
                Produto.sitproduto == 'ATIVO',
            )
            .first()
            if item
            else None
        )
        if not item or not produto:
            raise HTTPException(status_code=404, detail='Produto não encontrado.')

        validar_cliente_sem_cortesia_pendente(
            db,
            cliente_id=payload.cliente_id,
            produto_id=int(produto.produto_id),
        )

        preco_final, _ = calcular_preco_final(
            preco_item_loja(db, item, payload.loja_id),
            tipodesconto=item.tipodesconto,
            vrdesconto=item.vrdesconto,
            dtinidesconto=item.dtinidesconto,
            dtfimdesconto=item.dtfimdesconto,
        )
        if Decimal(str(preco_final)) > 0:
            raise HTTPException(status_code=409, detail='Este produto não é uma cortesia disponível.')

        validar_cortesia_disponivel(
            db,
            cardapioitem_id=payload.cardapioitem_id,
            quantidade=1,
            bloquear_item=True,
        )

        # Toda venda de produto precisa estar vinculada a um carrinho no banco.
        # Criamos um carrinho técnico, já fechado na confirmação, para que o
        # resgate direto não apareça no carrinho aberto do cliente nem viole a
        # regra de integridade ``chk_venda_origem`` da tabela de vendas.
        carrinho_resgate = Carrinho(
            organizacao_id=payload.organizacao_id,
            loja_id=payload.loja_id,
            cliente_id=payload.cliente_id,
            sitcarrinho='ABERTO',
        )
        db.add(carrinho_resgate)
        db.flush()

        venda = Venda(
            loja_id=payload.loja_id,
            organizacao_id=payload.organizacao_id,
            cliente_id=payload.cliente_id,
            carrinho_id=int(carrinho_resgate.carrinho_id),
            tipovenda='PRODUTO',
            dsplataforma='OUTROS',
            sitvenda='PENDENTE',
            totalvenda=0,
        )
        db.add(venda)
        db.flush()

        evento_produto_id, fim_evento = evento_do_item(db, item.cardapioitem_id)
        item_venda = ItVenda(
            venda_id=venda.venda_id,
            tipoitem='PRODUTO',
            produto_id=produto.produto_id,
            cardapioitem_id=item.cardapioitem_id,
            evento_produto_id=evento_produto_id,
            dtexpiraevento=fim_evento,
            qtitvenda=1,
            vrunititvenda=0,
            identregaitvenda='NAO',
            qrtokenitvenda=gerar_token_qr(),
        )
        db.add(item_venda)
        db.flush()

        pagamento = PagVenda(
            venda_id=venda.venda_id,
            dsmetodopag='CORTESIA',
            vrpagvenda=0,
            sitpagvenda='PENDENTE',
            reference_id=f'CORTESIA-{venda.venda_id}',
            provedor='CORTESIA',
        )
        db.add(pagamento)
        db.flush()

        resultado_pagamento = set_venda_como_paga(
            db,
            venda_id=int(venda.venda_id),
            gateway='CORTESIA',
            payload={'id': f'CORTESIA-{venda.venda_id}', 'status': 'PAID'},
            finalizar_carrinho=True,
        )
        db.commit()
        if not resultado_pagamento.get('already_processed'):
            _enviar_confirmacao_produtos_sem_bloquear(db, int(venda.venda_id))
        return {
            'ok': True,
            'venda_id': int(venda.venda_id),
            'itvenda_id': int(item_venda.itvenda_id),
            'status': 'PAGA',
        }
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        print('[CORTESIA_DIRETA][ERRO]', repr(exc))
        print(traceback.format_exc())
        raise HTTPException(status_code=500, detail='Não foi possível resgatar a cortesia.')


@router.post('/resgatar-cortesia')
async def resgatar_cortesia_cliente(
    payload: PagarNovoIn,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    """Conclui um carrinho integralmente gratuito sem abrir o gateway."""
    exigir_cliente_autenticado(usuario, payload.cliente_id)
    if payload.usuario_id is not None or payload.origem_checkout != 'CLIENT':
        raise HTTPException(status_code=403, detail='Origem de pagamento inválida')

    try:
        validar_publicacao_loja(db, payload.loja_id)
        carrinho = get_carrinho(
            db,
            payload.cliente_id,
            payload.loja_id,
            payload.usuario_id,
        )
        _exigir_revisao_precos_campanha(carrinho)
        if not carrinho or not carrinho.get('itens'):
            raise HTTPException(status_code=400, detail='Carrinho vazio')

        carrinho_id = int(carrinho.get('carrinho_id') or 0)
        if not carrinho_id:
            raise HTTPException(status_code=400, detail='Carrinho inválido')

        itens_recalculados, total_recalculado = _recalcular_itens_carrinho(
            db,
            carrinho['itens'],
            payload.loja_id,
            payload.organizacao_id,
        )
        if not itens_recalculados:
            raise HTTPException(status_code=400, detail='Carrinho vazio')
        validar_itens_evento_para_compra(db, itens_recalculados)
        if Decimal(str(total_recalculado)) > 0:
            raise HTTPException(
                status_code=422,
                detail='Este carrinho possui itens pagos e deve seguir para o pagamento.',
            )

        await _cancelar_tentativas_anteriores(db, carrinho_id)

        carrinho_para_venda = dict(carrinho)
        carrinho_para_venda['itens'] = itens_recalculados
        carrinho_para_venda['total'] = 0
        venda_criada = await criar_ou_obter_venda_idempotente(
            db,
            cliente_id=payload.cliente_id,
            loja_id=payload.loja_id,
            organizacao_id=payload.organizacao_id,
            carrinho=carrinho_para_venda,
            plataforma='WEB',
            metodo_pagamento='OUTRO',
        )
        venda_id = int(venda_criada['venda_id'])
        pagamento = (
            db.query(PagVenda)
            .filter(PagVenda.venda_id == venda_id)
            .order_by(PagVenda.pagvenda_id.desc())
            .first()
        )
        if not pagamento:
            raise HTTPException(status_code=500, detail='Não foi possível concluir a cortesia.')
        pagamento.dsmetodopag = 'CORTESIA'
        pagamento.vrpagvenda = 0

        resultado_pagamento = set_venda_como_paga(
            db,
            venda_id=venda_id,
            gateway='CORTESIA',
            payload={'id': f'CORTESIA-{venda_id}', 'status': 'PAID'},
        )
        db.commit()
        if not resultado_pagamento.get('already_processed'):
            _enviar_confirmacao_produtos_sem_bloquear(db, venda_id)
        return {
            'ok': True,
            'venda_id': venda_id,
            'status': 'PAGA',
            'total': 0,
        }
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        print('[CORTESIA][ERRO]', repr(exc))
        print(traceback.format_exc())
        raise HTTPException(
            status_code=500,
            detail='Não foi possível resgatar a cortesia.',
        )


def _valor_cashback_gerado(db: Session, venda_id: int | None) -> float:
    if not venda_id:
        return 0.0
    movimento = (
        db.query(CashbackMovimento)
        .filter(
            CashbackMovimento.venda_origem_id == venda_id,
            CashbackMovimento.tipomovimento == "CREDITO",
            CashbackMovimento.sitcashback.in_(["PENDENTE", "DISPONIVEL"]),
        )
        .first()
    )
    return float(movimento.vrcashback or 0) if movimento else 0.0


async def _cancelar_tentativas_anteriores(
    db: Session,
    carrinho_id: int,
) -> None:
    tentativas = (
        db.query(CheckoutAsaas)
        .filter(
            CheckoutAsaas.carrinho_id == carrinho_id,
            CheckoutAsaas.venda_id.is_(None),
            CheckoutAsaas.status.notin_(['CANCELLED', 'CANCELED', 'EXPIRED']),
        )
        .order_by(CheckoutAsaas.checkout_asaas_id.desc())
        .all()
    )
    for tentativa in tentativas:
        if str(tentativa.status or '').upper() in {'CREATING', 'CREATING_PIX'}:
            raise HTTPException(409, 'O pagamento anterior ainda está em conciliação. Aguarde antes de tentar novamente.')
        api_key_tentativa = ASAAS_API_KEY
        if tentativa.asaas_wallet_loja:
            api_key_tentativa, _ = obter_conta_asaas_da_loja(db, tentativa.loja_id)
        if tentativa.payment_id:
            await cancelar_pagamento_asaas(tentativa.payment_id, api_key_tentativa)
        elif tentativa.pix_qr_code_id:
            await excluir_qrcode_pix_estatico_asaas(
                tentativa.pix_qr_code_id, api_key_tentativa
            )
        elif tentativa.checkout_id:
            await cancelar_checkout_asaas(tentativa.checkout_id, api_key_tentativa)
        tentativa.status = 'CANCELLED'
        cancelar_uso_pendente(db, tentativa)
        liberar_reserva(db, referencia=tentativa.external_reference)

    if tentativas:
        db.commit()


def db_tx(db: Session):
    return nullcontext() if db.in_transaction() else db.begin()


def _recalcular_itens_carrinho(
    db: Session,
    itens: list[Dict[str, Any]],
    loja_id: int,
    organizacao_id: int,
    *, validar_grupo: bool = True, incluir_descricao: bool = False, incluir_foto: bool = False,
) -> tuple[list[Dict[str, Any]], float]:
    itens_recalculados = []
    total_geral = 0.0


    for it in itens:
        tipo_prod  = (it.get("idtipoproduto") or "P").upper()
        if tipo_prod == "I" or it.get("lote_id"):
            raise HTTPException(
                status_code=409,
                detail="Carrinho aceita somente produtos. Compre ingressos pela reserva do evento.",
            )
        qt_prod    = (it.get("qtitcarrinho") or 1)
        produto_id = it.get("produto_id")
        lote_id    = it.get("lote_id")

        # >>>> verifica o produto no banco >>>>>>>>>>>>>>>>> #
        produto_id_int = int(produto_id or 0)
        produto = (
            db.query(Produto)
            .filter(Produto.produto_id == produto_id_int)
            .first()
        )

        if not produto:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Produto {produto_id_int} nÃ£o encontrado",
            )

        if (produto.sitproduto or "").upper() != "ATIVO":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Produto '{produto.nmproduto}' nÃ£o estÃ¡ mais disponÃ­vel. Retire do carrinho",
            )


        if tipo_prod == "I":
            lote_id_int = int(lote_id or 0)

            lote = (
                db.query(EventoLote)
                .filter(EventoLote.lote_id == lote_id_int)
                .first()
            )

            if not lote:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Lote {lote_id_int} nÃ£o encontrado",
                )

            preco = db.query(EventoLotePreco).filter(EventoLotePreco.lote_id == lote.lote_id, EventoLotePreco.tipopreco == "INTEIRA").first()
            vrunitario = round(float(preco.vrpreco if preco else 0), 2)
            subtotal   = round(vrunitario * qt_prod, 2)

            percentual_taxa = round(float(it.get("pctaxaitvenda") or 0), 2)
            # A taxa já foi calculada e congelada no carrinho, inclusive o piso por ingresso.
            taxa_unitaria = round(float(it.get("vrtaxaitvenda") or 0) / qt_prod, 2)
            taxa_linha = round(taxa_unitaria * qt_prod, 2)
            total_geral += subtotal + taxa_linha

            itens_recalculados.append(
                {
                    "produto_id"     : produto.produto_id,
                    "lote_id"        : lote.lote_id,
                    "idtipoproduto"  : "I",
                    "nmproduto"      : produto.nmproduto,
                    **({"dsproduto": produto.dsproduto} if incluir_descricao else {}),
                    "qt_prod"        : qt_prod,
                    "qtitcarrinho"   : qt_prod,
                    "vrunitario"     : vrunitario,
                    "subtotal"       : subtotal,
                    "total_com_taxa" : round(subtotal + taxa_linha, 2),
                    "tipodesconto"   : "NENHUM",
                    "vrdesconto"     : 0,
                    "descontoativo"  : False,
                    "dsobsitcar"     : it.get("dsobsitcar"),
                    "nmparticipante" : it.get("nmparticipante"),
                    "cpfparticipante": it.get("cpfparticipante"),
                    "pctaxaitvenda"  : it.get("pctaxaitvenda"),
                    "vrtaxaitvenda"  : taxa_unitaria,
                }
            )

            continue

        if produto.organizacao_id != organizacao_id:
            raise HTTPException(
                status_code=409,
                detail=f"O produto '{produto.nmproduto}' não pertence a esta organização.",
            )
        vrunitario = round(float(it.get("vrprecoprod") or 0), 2)
        if validar_grupo and it.get('grupoitem_id'):
            cardapioitem = db.query(CardapioItem).filter_by(cardapioitem_id=it.get('cardapioitem_id'), produto_id=produto_id_int, sititem='ATIVO').first()
            if not cardapioitem or Decimal(str(vrunitario)) != preco_grupo(db, int(it['grupoitem_id']), cardapioitem, loja_id, organizacao_id):
                raise HTTPException(409, 'O preço da promoção mudou. Atualize seu carrinho antes de pagar.')
        descontoativo = False
        subtotal   = round(vrunitario * qt_prod, 2)

        percentual_taxa = round(float(it.get("pctaxaitvenda") or 0), 2)
        taxa_unitaria = round(vrunitario * percentual_taxa / 100, 2)
        taxa_linha = round(taxa_unitaria * qt_prod, 2)
        total_geral += subtotal

        itens_recalculados.append(
            {
                "produto_id"     : produto.produto_id,
                "cardapioitem_id": it.get("cardapioitem_id"),
                "beneficio_resgate_id": it.get("beneficio_resgate_id"),
                "campanha_id": it.get("campanha_id"),
                "grupoitem_id": it.get("grupoitem_id"),
                "produto_brinde_id": it.get("produto_brinde_id"),
                "qtitenspacote": it.get("qtitenspacote"),
                "vrpacote": it.get("vrpacote"),
                "lote_id"        : None,
                "idtipoproduto"  : "P",
                "nmproduto"      : produto.nmproduto,
                **({"dsproduto": produto.dsproduto} if incluir_descricao else {}),
                **({"urlfotoproduto": produto.urlfotoproduto} if incluir_foto else {}),
                "qt_prod"        : qt_prod,
                "qtitcarrinho"   : qt_prod,
                "vrunitario"     : vrunitario,
                "subtotal"       : subtotal,
                "total_com_taxa" : subtotal,
                "tipodesconto"   : "NENHUM",
                "vrdesconto"     : 0,
                "descontoativo"  : descontoativo,
                "dsobsitcar"     : it.get("dsobsitcar") or it.get("obs"),
                "nmparticipante" : it.get("nmparticipante"),
                "cpfparticipante": it.get("cpfparticipante"),
                "pctaxaitvenda"  : it.get("pctaxaitvenda"),
                "vrtaxaitvenda"  : taxa_unitaria,
            }
        )

    return itens_recalculados, round(total_geral, 2)


def _montar_itens_asaas(
    itens_recalculados: list[Dict[str, Any]],
) -> tuple[list[Dict[str, Any]], float, float]:

    itens_asaas = []
    vr_taxa_clubbar = 0.0
    valor_total_com_taxa = 0.0

    for item in itens_recalculados:
        nome = item.get("nmproduto") or "Item Clubbar"
        tipo = (item.get("idtipoproduto") or "P").upper()

        quantidade     = int(item.get("qtitcarrinho") or 1)
        valor_unitario = round(float(item.get("vrunitario") or 0), 2)
        subtotal_item  = round(valor_unitario * quantidade, 2)

        valor_total_com_taxa += subtotal_item

        if tipo == "I":
            descricao_item = f"Ingresso LOTE-{item.get('lote_id') or 'SEM-ID'}"
            referencia = f"LOTE-{item.get('lote_id') or 'SEM-ID'}"
        else:
            descricao_item = "Produto"
            referencia = f"PRODUTO-{item.get('produto_id') or 'SEM-ID'}"

        if tipo == "I":
            taxa_linha = round(float(item.get("vrtaxaitvenda") or 0), 2)
            valor_total_com_taxa += taxa_linha
            vr_taxa_clubbar += taxa_linha

        itens_asaas.append(
            {
                "externalReference": referencia,
                "name": nome[:30],
                "description": descricao_item,
                "quantity": quantidade,
                "value": valor_unitario,
            }
        )

    vr_taxa_clubbar = round(vr_taxa_clubbar, 2)
    valor_total_com_taxa = round(valor_total_com_taxa, 2)


    if any((item.get("idtipoproduto") or "P").upper() == "I" and float(item.get("vrtaxaitvenda") or 0) > 0 for item in itens_recalculados):
        itens_asaas.append(
            {
                "externalReference": "TAXA-CONVENIENCIA",
                "name": "Taxa de servi\u00e7o Clubbar",
                "description": "Taxa de servi\u00e7o Clubbar",
                "quantity": 1,
                "value": vr_taxa_clubbar,
            }
        )

    return itens_asaas, valor_total_com_taxa, vr_taxa_clubbar


def _salvar_snapshot_checkout(
    db: Session,
    checkout_asaas_id: int,
    itens: list[Dict[str, Any]],
) -> None:
    for item in itens:
        db.add(CheckoutAsaasItem(
            checkout_asaas_id=checkout_asaas_id,
            produto_id=int(item['produto_id']),
            cardapioitem_id=item.get('cardapioitem_id'),
            beneficioprodutocampanha_id=item.get('campanha_id'),
            grupoitem_id=item.get('grupoitem_id'),
            produto_brinde_id=item.get('produto_brinde_id'),
            beneficioprodutoresgate_id=item.get('beneficio_resgate_id'),
            lote_id=item.get('lote_id'),
            idtipoproduto=str(item.get('idtipoproduto') or 'P'),
            nmproduto=str(item.get('nmproduto') or 'Produto'),
            quantidade=int(item.get('qtitcarrinho') or item.get('qt_prod') or 1),
            vrunitario=float(item.get('vrunitario') or 0),
            subtotal=float(item.get('subtotal') or 0),
            total_com_taxa=float(item.get('total_com_taxa') or 0),
            pctaxaitvenda=float(item.get('pctaxaitvenda') or 0),
            vrtaxaitvenda=float(item.get('vrtaxaitvenda') or 0),
            dsobsitem=item.get('dsobsitcar'),
            nmparticipante=item.get('nmparticipante'),
            cpfparticipante=item.get('cpfparticipante'),
        ))


def _reservar_checkout_asaas_compre_ganhe(
    db: Session, *, itens: list[dict], carrinho_id: int, cliente_id: int,
    loja_id: int, referencia: str, valor: float, taxa: float,
    cashback: Decimal, wallet_loja: str, entrega: object, pix: bool, debitos: list,
    campanha_doacao: object,
) -> CheckoutAsaas | None:
    if not any(item.get("produto_brinde_id") for item in itens):
        return None
    reservar_para_pagamento(db, itens=itens, carrinho_id=carrinho_id, referencia=referencia)
    checkout = CheckoutAsaas(
        carrinho_id=carrinho_id, cliente_id=cliente_id, loja_id=loja_id,
        checkout_id=referencia, external_reference=referencia,
        status="CREATING_PIX" if pix else "CREATING", valor=valor,
        vrtaxaclubbar=taxa, vrcashbackusado=cashback,
        asaas_wallet_loja=wallet_loja, asaas_wallet_clubbar=ASAAS_CLUBBAR_WALLET_ID,
        dadosentrega=json.dumps(entrega) if entrega else None,
    )
    db.add(checkout)
    db.flush()
    _salvar_snapshot_checkout(db, checkout.checkout_asaas_id, itens)
    registrar_snapshot_doacao(db, checkout_asaas_id=checkout.checkout_asaas_id, campanha=campanha_doacao)
    vincular_uso_ao_checkout(db, debitos, checkout)
    # A reserva e a referência devem sobreviver a uma resposta perdida do provedor.
    db.commit()
    return checkout


def _liberar_checkout_asaas_recusado(db: Session, checkout: CheckoutAsaas | None) -> None:
    if checkout is None:
        return
    registro = db.query(CheckoutAsaas).filter_by(checkout_asaas_id=checkout.checkout_asaas_id).populate_existing().with_for_update().first()
    if registro and not registro.venda_id and str(registro.status or '').upper() in {'CREATING', 'CREATING_PIX'} and not registro.payment_id:
        registro.status = 'REJECTED'
        cancelar_uso_pendente(db, registro)
        liberar_reserva(db, referencia=registro.external_reference)
        db.commit()


@router.get('/lojas/{loja_id}/provedor')
async def consultar_provedor_pagamento_loja(
    loja_id: int,
    usuario: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    """Informa ao Client qual checkout deve abrir, sem revelar credenciais."""
    loja = db.query(Loja).filter(Loja.loja_id == loja_id, Loja.sitloja == 'ATIVA').first()
    if not loja:
        raise HTTPException(404, 'Estabelecimento não encontrado ou indisponível.')
    provedor = gateway_ativo()
    mercado_pago_pronto = False
    configuracao = None
    if provedor == GatewayCheckout.MERCADO_PAGO:
        if loja.provedor_pagamento != GatewayCheckout.MERCADO_PAGO:
            raise HTTPException(409, 'Conecte sua conta do Mercado Pago antes de vender.')
        if not loja.titularfinanceiro_id:
            raise HTTPException(409, 'Selecione o titular financeiro do estabelecimento.')
        configuracao = db.query(LojaMercadoPago).filter(
            LojaMercadoPago.titularfinanceiro_id == loja.titularfinanceiro_id,
            LojaMercadoPago.ambiente == APP_ENV,
            LojaMercadoPago.statusintegracao == 'ATIVA',
        ).first()
        mercado_pago_pronto = bool(configuracao and configuracao.access_token_criptografado)
        if not mercado_pago_pronto:
            raise HTTPException(409, 'Conecte sua conta do Mercado Pago antes de vender.')
    public_key = None
    if mercado_pago_pronto:
        public_key = MERCADO_PAGO_PUBLIC_KEY or None
    apple_pay_stripe = stripe_apple_pay.disponivel(db, loja, usuario)
    return {
        'provedor_pagamento': provedor,
        'mercado_pago_pronto': mercado_pago_pronto,
        'mercado_pago_public_key': public_key,
        'apple_pay_produtos': bool(
            mercado_pago_pronto and public_key
            and apple_pay_orders.loja_elegivel(loja, APP_ENV, usuario)
        ),
        'stripe_apple_pay_piloto': not apple_pay_stripe and await stripe_apple_pay_piloto.disponivel(db, usuario, loja_id),
        'stripe_apple_pay': apple_pay_stripe,
        'stripe_apple_pay_embutido': apple_pay_stripe and stripe_apple_pay.embutido_habilitado(loja_id),
        'stripe_pix': stripe_pix.habilitado(loja_id),
    }


@router.post('/lojas/{loja_id}/apple-pay/stripe-piloto')
def iniciar_stripe_apple_pay_piloto(
    loja_id: int,
    resposta: Response,
    usuario: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    if stripe_apple_pay.disponivel(db, db.get(Loja, loja_id), usuario):
        raise HTTPException(409, 'Abra Apple Pay via Stripe no checkout atualizado.')
    resposta.headers['Cache-Control'] = 'no-store'
    return {'url': stripe_apple_pay_piloto.criar_link(db, usuario, loja_id)}


@router.post('/pagar-mercado-pago')
async def pagar_mercado_pago_cliente(
    payload: PagarNovoIn,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    if gateway_ativo() == GatewayCheckout.STRIPE:
        exigir_cliente_autenticado(usuario, payload.cliente_id)
        if payload.dsmetodopag != 'PIX':
            raise HTTPException(409, 'Cartão comum indisponível no gateway selecionado.')
        if not stripe_pix.habilitado(payload.loja_id):
            raise HTTPException(409, 'Pix indisponível para este estabelecimento.')
        return await stripe_pix.iniciar(db, payload, usuario)
    return await _pagar_produtos_mp(payload, db, usuario, usar_orders=False)


@router.post('/apple-pay/orders')
async def pagar_apple_pay_orders(
    payload: PagarNovoIn,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    return await _pagar_produtos_mp(payload, db, usuario, usar_orders=True)


def _categorias_itens_cardapio(db: Session, itens: list[dict]) -> dict[int, str]:
    ids_cardapio = {item["cardapioitem_id"] for item in itens if item.get("cardapioitem_id")}
    if not ids_cardapio:
        return {}
    categorias = (
        db.query(CardapioItem.cardapioitem_id, Categoria.nmcategoria)
        .join(CardapioVersaoCategoria, CardapioItem.cardapioversaocategoria_id == CardapioVersaoCategoria.cardapioversaocategoria_id)
        .join(Categoria, Categoria.categoria_id == CardapioVersaoCategoria.categoria_id)
        .filter(CardapioItem.cardapioitem_id.in_(ids_cardapio))
        .all()
    )
    return {item_id: "-".join(nome.lower().split()) for item_id, nome in categorias}


def _itens_cartao_mercado_pago(db: Session, itens: list[dict]) -> list[dict]:
    categorias = _categorias_itens_cardapio(db, itens)
    return [
        item_pagamento_cartao(
            id_item=item["produto_id"],
            titulo=item["nmproduto"],
            descricao=item.get("dsproduto"),
            categoria=(
                "tickets" if item.get("idtipoproduto") == "I" else
                categorias.get(item.get("cardapioitem_id")) or "others"
            ),
            quantidade=item["qtitcarrinho"],
            valor_unitario=Decimal(str(item["vrunitario"])),
        )
        for item in itens if item["vrunitario"] > 0
    ]


async def _pagar_produtos_mp(payload: PagarNovoIn, db: Session, usuario: dict, *, usar_orders: bool):
    """Cria uma cobrança de produtos com reserva de cashback vinculada ao checkout."""
    exigir_cliente_autenticado(usuario, payload.cliente_id)
    if payload.usuario_id is not None or payload.origem_checkout != 'CLIENT':
        raise HTTPException(403, detail='Origem de pagamento inválida')
    exigir_gateway(GatewayCheckout.MERCADO_PAGO)
    if usar_orders:
        apple_pay_orders.validar_compra(payload)
    metodo = str(payload.dsmetodopag or '').upper()
    if metodo not in {'PIX', 'CREDIT_CARD', 'CREDITO'}:
        raise HTTPException(422, 'Método de pagamento Mercado Pago não suportado.')
    if metodo in {'CREDIT_CARD', 'CREDITO'} and payload.installments not in (None, 1):
        raise HTTPException(422, 'Compras de produtos devem ser pagas em uma única parcela.')
    customer_teste = None
    email_teste = None
    email_cartao = payload.payer_email
    documento_cartao = payload.payer_document
    if payload.usar_cartao_salvo and payload.usar_cartao_salvo_teste:
        raise HTTPException(422, 'Seleção de cartão inválida.')
    if payload.usar_cartao_global and (payload.usar_cartao_salvo or payload.usar_cartao_salvo_teste or metodo not in {'CREDIT_CARD', 'CREDITO'}):
        raise HTTPException(422, 'Seleção de cartão inválida.')
    if payload.usar_cartao_salvo and metodo not in {'CREDIT_CARD', 'CREDITO'}:
        raise HTTPException(422, 'Cartão salvo disponível somente para pagamento com cartão.')
    if payload.usar_cartao_salvo_teste:
        if metodo not in {'CREDIT_CARD', 'CREDITO'}:
            raise HTTPException(422, 'Cartão salvo disponível somente para pagamento com cartão.')
        token_teste, email_teste = await mercado_pago_cartoes_teste._contexto(payload.loja_id, usuario, db)
        customer_teste = await mercado_pago_cartoes_teste.cartoes.buscar_cliente_teste(token_vendedor=token_teste, email=email_teste)
        if not customer_teste:
            raise HTTPException(404, 'Cliente de teste não encontrado.')
    if metodo in {'CREDIT_CARD', 'CREDITO'} and (
        not (payload.card_token or '').strip()
        or not (payload.payment_method_id or '').strip()
    ):
        raise HTTPException(422, 'Token e método do cartão são obrigatórios. Atualize o aplicativo e tente novamente.')
    checkout = None
    reserva_registrada = False
    try:
        loja = db.query(Loja).filter(Loja.loja_id == payload.loja_id).first()
        if not loja:
            raise HTTPException(404, 'Estabelecimento não encontrado.')
        if int(loja.organizacao_id) != payload.organizacao_id:
            raise HTTPException(409, 'Organização e estabelecimento divergentes.')
        if str(getattr(loja, 'provedor_pagamento', 'MERCADO_PAGO')).upper() != 'MERCADO_PAGO':
            raise HTTPException(409, 'Este estabelecimento está configurado para receber pelo Asaas.')
        if usar_orders and not apple_pay_orders.loja_elegivel(loja, APP_ENV, usuario):
            raise HTTPException(409, 'Apple Pay indisponível para este estabelecimento.')
        if payload.entrega and loja.permiteentrega != 'S':
            raise HTTPException(400, detail='Este estabelecimento não aceita delivery.')

        carrinho = get_carrinho(db, payload.cliente_id, payload.loja_id, None)
        _exigir_revisao_precos_campanha(carrinho)
        if not carrinho or not carrinho.get('itens'):
            raise HTTPException(400, 'Carrinho vazio')
        cliente = db.query(Cliente).filter(
            Cliente.cliente_id == payload.cliente_id
        ).first()
        if not cliente:
            raise HTTPException(404, 'Cliente não encontrado.')
        if usar_orders:
            dados_basicos(cliente, payload.payer_document, cpf_obrigatorio=True)
        elif metodo != 'PIX' and not (payload.usar_cartao_salvo_teste or payload.usar_cartao_global):
            dados_pagador_cartao(cliente, email_cartao, documento_cartao)
        carrinho_id = int(carrinho.get('carrinho_id') or 0)
        if not carrinho_id:
            raise HTTPException(400, 'Carrinho inválido')
        piloto_payments = apple_pay_orders.piloto_payments(
            APP_ENV, loja_id=payload.loja_id, cliente_id=payload.cliente_id, carrinho_id=carrinho_id,
        ) if usar_orders else None
        enviar_orders = usar_orders and piloto_payments is None
        itens, _ = _recalcular_itens_carrinho(
            db, carrinho['itens'], payload.loja_id, payload.organizacao_id,
            incluir_descricao=metodo != 'PIX', incluir_foto=enviar_orders,
        )
        validar_itens_evento_para_compra(db, itens)
        itens_checkout, valor_total, _ = _montar_itens_asaas(itens)
        _exigir_valor_positivo(valor_total)
        itens_cartao = (
            _itens_cartao_mercado_pago(db, itens)
            if not enviar_orders and metodo != 'PIX'
            else []
        )

        from app.services import mercado_pago_cartao_central_experimento as central_experimento
        experimento_central = payload.usar_cartao_salvo and central_experimento.elegivel(payload.loja_id, payload.cliente_id)
        if experimento_central and Decimal(str(valor_total)) > Decimal('5.00'):
            raise HTTPException(422, 'O teste de cartão central está limitado a R$ 5,00.')

        # Serializa as tentativas do mesmo carrinho. Um Pix anterior pode
        # continuar pagável no provedor mesmo se cancelado apenas no Clubbar.
        carrinho_db = db.query(Carrinho).filter(Carrinho.carrinho_id == carrinho_id).with_for_update().one()
        garantir_sem_captura_stripe(db, carrinho_id)
        if carrinho_db.sitcarrinho == 'FECHADO':
            raise HTTPException(409, 'Carrinho indisponível para pagamento.')
        if usar_orders and (carrinho_db.sitcarrinho != 'ABERTO' or carrinho_db.loja_id != payload.loja_id
                            or carrinho_db.cliente_id != payload.cliente_id):
            raise HTTPException(409, 'Carrinho indisponível para o Apple Pay.')
        pendentes = db.query(CheckoutMercadoPago).filter(
            CheckoutMercadoPago.carrinho_id == carrinho_id,
            CheckoutMercadoPago.venda_id.is_(None),
            CheckoutMercadoPago.status.in_(['CREATING', 'PENDING', 'IN_PROCESS', 'ACTIVE', 'APPROVED']),
        ).with_for_update().all()
        if pendentes and (usar_orders or any(c.metodo_solicitado == apple_pay_orders.METODO for c in pendentes)):
            raise HTTPException(409, 'Há um pagamento pendente. Confira a carteira antes de tentar novamente.')
        if pendentes and (any(i.get('produto_brinde_id') for i in itens) or any(payload.usar_cashback or Decimal(str(c.vrcashbackusado or 0)) > 0 for c in pendentes)):
            raise HTTPException(409, 'Há um pagamento pendente para este carrinho. Aguarde a confirmação ou o cancelamento no Mercado Pago.')

        # Tentações antigas do próprio Mercado Pago são invalidadas no Clubbar.
        # A preferência anterior não é reaproveitada nem pode confirmar uma
        # venda nova porque a referência é única e o status é validado.
        db.query(CheckoutMercadoPago).filter(
            CheckoutMercadoPago.carrinho_id == carrinho_id,
            CheckoutMercadoPago.venda_id.is_(None),
            CheckoutMercadoPago.status.in_(['CREATING', 'PENDING', 'IN_PROCESS', 'ACTIVE']),
        ).update({'status': 'CANCELLED'}, synchronize_session=False)
        # A tentativa anterior não pode continuar elegível enquanto o novo
        # método é criado. O webhook também ignora checkouts cancelados.
        token, conta_mp = await obter_token_mercado_pago_loja(db, payload.loja_id)
        if payload.usar_cartao_global:
            from app.services.mercado_pago_cartao_global import buscar, credencial_central, dados_do_cartao
            _, conta_central_id, _ = await credencial_central()
            vinculo_global = buscar(db, payload.cliente_id, conta_central_id)
            if not vinculo_global:
                raise HTTPException(404, 'Cartão Clubbar não encontrado.')
            customer_teste = vinculo_global.customer_id
            dados = dados_do_cartao(db, vinculo_global, payload.cartao_salvo_id)
            email_cartao = dados.email if dados else None
            documento_cartao = dados.cpf if dados else None
            dados_pagador_cartao(cliente, email_cartao, documento_cartao)
        if payload.usar_cartao_salvo:
            from app.services.cliente_mercadopago_service import buscar_vinculo
            conta_cartao = conta_mp
            if experimento_central:
                _, conta_cartao = await central_experimento.contexto_central(db)
                if conta_cartao.mercadopago_user_id == conta_mp.mercadopago_user_id:
                    raise HTTPException(409, 'O teste exige vendedor diferente da conta central.')
            vinculo = buscar_vinculo(db, payload.cliente_id, conta_cartao.lojamercadopago_id)
            if not vinculo:
                raise HTTPException(404, 'Cartão salvo não encontrado para este estabelecimento.')
            customer_teste = vinculo.customer_id
        referencia = f'MP-{APP_ENV.upper()}-CLIENT-{carrinho_id}-{uuid.uuid4().hex[:12]}'
        if usar_orders:
            referencia = apple_pay_orders.referencia_token(payload.card_token)
            if db.query(CheckoutMercadoPago).filter_by(external_reference=referencia).first():
                raise HTTPException(409, 'Esta autorização do Apple Pay já foi recebida.')
        if piloto_payments:
            referencia = f'MP-AP-PAYMENTS-PILOTO-{carrinho_id}'
            if db.query(CheckoutMercadoPago).filter_by(external_reference=referencia).first():
                raise HTTPException(409, 'Esta compra de teste já foi enviada. Confira a tentativa anterior.')
            if (
                str(conta_mp.mercadopago_user_id) != piloto_payments.vendedor_id
                or payload.usar_cashback or payload.entrega
                or len(itens) != 1 or itens[0]['produto_id'] != piloto_payments.produto_id
                or itens[0]['qtitcarrinho'] != 1
                or Decimal(str(valor_total)).quantize(Decimal('0.01')) != piloto_payments.valor
                or payload.valor_total_confirmado != piloto_payments.valor
            ):
                raise HTTPException(409, 'A conta recebedora ou o pedido diverge da compra de teste autorizada.')
        valor_cashback, debitos = reservar_uso(
            db, cliente_id=payload.cliente_id, organizacao_id=payload.organizacao_id,
            loja_id=payload.loja_id, total_produtos=valor_total,
            valor_solicitado=payload.valor_cashback,
        ) if payload.usar_cashback else (Decimal('0'), [])
        if payload.usar_cashback and (payload.valor_cashback is None or valor_cashback != Decimal(str(payload.valor_cashback)).quantize(Decimal('0.01'))):
            raise HTTPException(409, 'O saldo de cashback mudou. Atualize o resumo antes de pagar.')
        valor_cobrado = Decimal(str(valor_total)).quantize(Decimal('0.01')) - valor_cashback
        _exigir_valor_positivo(valor_cobrado)
        if payload.valor_total_confirmado is not None and payload.valor_total_confirmado != valor_cobrado:
            raise HTTPException(409, 'O total da compra mudou. Confira o carrinho antes de pagar.')
        if usar_orders:
            db.refresh(loja, with_for_update=True)
            if (not apple_pay_orders.loja_elegivel(loja, APP_ENV, usuario)
                    or loja.titularfinanceiro_id != conta_mp.titularfinanceiro_id
                    or loja.organizacao_id != payload.organizacao_id):
                raise HTTPException(409, 'Apple Pay indisponível para este estabelecimento.')
        if enviar_orders:
            itens_order = apple_pay_orders.montar_itens(
                itens, categorias=_categorias_itens_cardapio(db, itens),
                cashback=valor_cashback, valor=valor_cobrado,
            )
            # Orders é enviado sem split. A isenção vale só para este checkout.
            valor_taxa_clubbar = Decimal('0.00')
        else:
            valor_taxa_clubbar = _calcular_comissao_produtos_mercado_pago(valor_cobrado, loja.vrtaxaprod)
        if piloto_payments and valor_taxa_clubbar <= 0:
            raise HTTPException(409, 'A compra de teste exige uma comissão do Clubbar maior que zero.')
        if experimento_central and Decimal(str(valor_taxa_clubbar)) <= 0:
            raise HTTPException(409, 'O teste precisa de uma comissão do Clubbar maior que zero.')
        checkout = CheckoutMercadoPago(
            lojamercadopago_id=conta_mp.lojamercadopago_id, carrinho_id=carrinho_id,
            cliente_id=payload.cliente_id, loja_id=payload.loja_id,
            preference_id=referencia, external_reference=referencia, status='CREATING',
            metodo_solicitado=apple_pay_orders.METODO if enviar_orders else payload.dsmetodopag,
            valor=valor_cobrado,
            vrcashbackusado=valor_cashback, vrtaxaclubbar=valor_taxa_clubbar,
            dadosentrega=json.dumps(payload.entrega) if payload.entrega else None,
        )
        db.add(checkout)
        db.flush()
        reservar_para_pagamento(db, itens=itens, carrinho_id=carrinho_id, referencia=referencia)
        vincular_uso_ao_checkout(db, debitos, checkout)
        # A reserva e a referência devem existir antes de chamar o provedor:
        # uma resposta perdida pode corresponder a um pagamento real.
        db.commit()
        reserva_registrada = True
        if enviar_orders:
            order = await apple_pay_orders.criar(
                access_token=token, checkout=checkout, cliente=cliente, payload=payload,
                itens=itens_order,
            )
            # Depois do envio, falhas de conciliação jamais liberam outra cobrança.
            reserva_registrada = False
            if order:
                await _aplicar_order_apple_pay(db, checkout, order, origem='ORDERS')
            else:
                db.refresh(checkout, with_for_update=True)
                if checkout.status == 'CREATING':
                    checkout.status = 'PENDING'
                db.commit()
            return {'ok': True, 'gateway': 'MERCADO_PAGO', 'pagamento_id': checkout.preference_id,
                    'status': checkout.status, 'valor_cobrado': float(checkout.valor),
                    'external_reference': checkout.external_reference}
        # Pix direto preserva o split via application_fee no token OAuth da loja.
        if metodo == 'PIX':
            pagamento_pix = await criar_pagamento_pix_mercado_pago(
                access_token=token,
                external_reference=referencia,
                titulo='PRODUTOS',
                nome_loja=loja.nmloja,
                valor=valor_cobrado,
                valor_taxa_clubbar=Decimal(str(valor_taxa_clubbar)),
                email_pagador=cliente.emailcliente,
                documento_pagador=cliente.nrcpfcliente,
                chave_idempotencia=str(uuid.uuid4()),
            )
            dados_pix = (
                (pagamento_pix.get('point_of_interaction') or {})
                .get('transaction_data')
                or {}
            )
            db.refresh(checkout, with_for_update=True)
            checkout.preference_id = str(pagamento_pix['id'])
            checkout.payment_id = str(pagamento_pix['id'])
            if not checkout.venda_id:
                checkout.status = 'PENDING'
            checkout.checkout_url = dados_pix.get('ticket_url')
            db.commit()
            return {
                'ok': True,
                'gateway': 'MERCADO_PAGO',
                'pagamento_id': checkout.preference_id,
                'status': checkout.status,
                'valor': float(checkout.valor),
                'pix_copia_cola': dados_pix['qr_code'],
                'qr_code_text': dados_pix['qr_code'],
                'ambiente_teste': pix_em_sandbox(),
                'expiration_date': pagamento_pix.get('date_of_expiration'),
                'external_reference': checkout.external_reference,
            }

        if metodo in {'CREDIT_CARD', 'CREDITO'} and payload.card_token:
            pagamento_cartao = await criar_pagamento_cartao_mercado_pago(
                loja_id=payload.loja_id, checkout_id=checkout.checkout_mercadopago_id,
                access_token=token, external_reference=referencia, titulo='PRODUTOS', nome_loja=loja.nmloja,
                valor=valor_cobrado, valor_taxa_clubbar=Decimal(str(valor_taxa_clubbar)),
                card_token=payload.card_token, payment_method_id=payload.payment_method_id or '',
                installments=payload.installments or 1, issuer_id=payload.issuer_id,
                itens=itens_cartao,
                comprador=None if payload.usar_cartao_salvo_teste else cliente,
                payer_email=email_teste if payload.usar_cartao_salvo_teste else email_cartao,
                payer_document=documento_cartao,
                device_id=payload.device_id,
                chave_idempotencia=(
                    str(uuid.uuid5(uuid.NAMESPACE_URL, referencia)) if piloto_payments
                    else payload.idempotency_key or str(uuid.uuid4())
                ),
                **({'customer_id_teste': customer_teste} if customer_teste else {}),
            )
            db.refresh(checkout, with_for_update=True)
            checkout.preference_id = str(pagamento_cartao['id'])
            checkout.payment_id = str(pagamento_cartao['id'])
            if not checkout.venda_id:
                checkout.status = str(pagamento_cartao.get('status') or 'PENDING').upper()
            if checkout.status in {'REJECTED', 'CANCELLED', 'CANCELED', 'EXPIRED'}:
                cancelar_uso_pendente(db, checkout)
                liberar_reserva(db, referencia=checkout.external_reference)
            db.commit()
            return {'ok': True, 'gateway': 'MERCADO_PAGO', 'pagamento_id': checkout.payment_id,
                    'status': checkout.status, 'valor_cobrado': float(checkout.valor),
                    'external_reference': checkout.external_reference}

    except HTTPException as erro:
        db.rollback()
        recusa_order = usar_orders and erro.status_code == 402
        if reserva_registrada and checkout is not None and (recusa_order or erro.status_code in (409, 422)):
            db.refresh(checkout, with_for_update=True)
            if not checkout.venda_id:
                checkout.status = 'REJECTED'
                cancelar_uso_pendente(db, checkout)
                liberar_reserva(db, referencia=checkout.external_reference)
                db.commit()
            if recusa_order:
                return {'ok': True, 'gateway': 'MERCADO_PAGO', 'pagamento_id': checkout.preference_id,
                        'status': checkout.status, 'valor_cobrado': float(checkout.valor),
                        'external_reference': checkout.external_reference}
        raise
    except Exception as erro:
        db.rollback()
        print('[MERCADO_PAGO][ERRO]', type(erro).__name__ if metodo != 'PIX' else repr(erro))
        raise HTTPException(500, 'Não foi possível criar o checkout Mercado Pago.') from erro


async def _aplicar_order_apple_pay(db: Session, checkout: CheckoutMercadoPago, order: dict, *, origem: str):
    """Uma única confirmação para retorno imediato, reconciliação e webhook."""
    db.refresh(checkout, with_for_update=True)
    pagamento = apple_pay_orders.interpretar(order, checkout)
    if checkout.venda_id:
        return {'status': 'PAGO', 'pagamento_id': checkout.preference_id,
                'loja_id': checkout.loja_id, 'venda_id': checkout.venda_id}
    if checkout.status in {'REJECTED', 'CANCELLED', 'CANCELED', 'EXPIRED', 'REFUNDED'}:
        if pagamento['status'] == 'APPROVED':
            raise HTTPException(503, 'Order aprovada em checkout encerrado. Conciliação necessária.')
        return {'status': 'CANCELADO', 'pagamento_id': checkout.preference_id}
    checkout.preference_id = order['id']
    checkout.payment_id = pagamento['id']
    checkout.status = pagamento['status']
    if checkout.status != 'APPROVED':
        if checkout.status == 'REJECTED':
            cancelar_uso_pendente(db, checkout)
            liberar_reserva(db, referencia=checkout.external_reference)
        db.commit()
        return {'status': 'CANCELADO' if checkout.status == 'REJECTED' else 'PENDENTE',
                'pagamento_id': checkout.preference_id}
    from app.services.venda_gateway_service import criar_venda_paga_por_carrinho_gateway
    resultado = await criar_venda_paga_por_carrinho_gateway(
        db, carrinho_id=checkout.carrinho_id, gateway='MERCADO_PAGO',
        pagamento=pagamento, checkout_origem=checkout,
    )
    if not resultado.get('venda_id'):
        raise HTTPException(503, 'Order aprovada sem venda. Conciliação necessária.')
    checkout.venda_id = resultado['venda_id']
    checkout.dsorigemconfirmacao = origem
    checkout.dtconfirmacao = datetime.now()
    db.commit()
    _notificar_confirmacao_mercado_pago(db, checkout)
    return {'status': 'PAGO', 'pagamento_id': checkout.preference_id,
            'venda_id': checkout.venda_id, 'loja_id': checkout.loja_id,
            'cashback_gerado': resultado.get('cashback_gerado', 0)}


def _responder_checkout_mercado_pago_pago(db: Session, checkout: CheckoutMercadoPago) -> dict:
    _notificar_confirmacao_mercado_pago(db, checkout)
    return {
        'pagamento_id': str(checkout.preference_id),
        'status': 'PAGO',
        'venda_id': checkout.venda_id,
        'loja_id': checkout.loja_id,
        'tipo_compra': 'INGRESSO' if checkout.reserva_ingresso_id else 'PRODUTO',
        'cashback_gerado': _valor_cashback_gerado(db, checkout.venda_id),
    }


async def _consultar_status_checkout_mercado_pago(
    *, checkout: CheckoutMercadoPago, db: Session
) -> dict:
    preference_id = str(checkout.preference_id)
    if checkout.venda_id:
        return _responder_checkout_mercado_pago_pago(db, checkout)
    if str(checkout.status).upper() in {'CANCELLED', 'EXPIRED'}:
        return {'pagamento_id': preference_id, 'status': 'SUBSTITUIDO'}

    usa_orders = getattr(checkout, 'metodo_solicitado', None) == apple_pay_orders.METODO
    if usa_orders and checkout.status in {'REJECTED', 'CANCELED', 'REFUNDED'}:
        return {'pagamento_id': preference_id, 'status': 'CANCELADO'}
    if not checkout.lojamercadopago_id:
        raise HTTPException(409, 'Conta original do Mercado Pago não identificada para este pagamento.')
    token, _ = await obter_token_mercado_pago_loja(
        db, checkout.loja_id, lojamercadopago_id=checkout.lojamercadopago_id
    )
    if usa_orders:
        order = await apple_pay_orders.consultar(access_token=token, checkout=checkout)
        if not order:
            return {'pagamento_id': preference_id, 'status': 'PENDENTE'}
        return await _aplicar_order_apple_pay(db, checkout, order, origem='CONSULTA')
    if checkout.payment_id:
        pagamento = await buscar_pagamento_mercado_pago_por_id(
            access_token=token, payment_id=str(checkout.payment_id)
        )
    else:
        pagamento = await buscar_pagamento_mercado_pago(
            access_token=token, external_reference=checkout.external_reference, incluir_pendentes=True
        )
    status_pagamento = str((pagamento or {}).get('status') or '').lower()
    encerrado = status_pagamento in {'rejected', 'cancelled', 'canceled', 'expired'}
    if not encerrado and status_pagamento != 'approved':
        return {'pagamento_id': preference_id, 'status': 'PENDENTE'}

    # O webhook pode ter concluído este checkout durante a consulta ao provedor.
    db.refresh(checkout, with_for_update=True)
    if checkout.venda_id:
        db.commit()
        return _responder_checkout_mercado_pago_pago(db, checkout)

    if encerrado:
        if (checkout.payment_id and str(pagamento.get('id') or '') != str(checkout.payment_id)) or str(pagamento.get('external_reference') or '') != str(checkout.external_reference):
            raise HTTPException(409, 'Identificação Mercado Pago divergente.')
        checkout.status = status_pagamento.upper()
        checkout.payment_id = str(pagamento.get('id') or '') or checkout.payment_id
        cancelar_uso_pendente(db, checkout)
        liberar_reserva(db, referencia=checkout.external_reference)
        db.commit()
        return {'pagamento_id': preference_id, 'status': 'CANCELADO'}

    if checkout.payment_id and str(pagamento.get('id') or '') != str(checkout.payment_id):
        raise HTTPException(409, 'Identificador Mercado Pago divergente.')
    recebido = Decimal(str(pagamento.get('transaction_amount') or 0)).quantize(Decimal('0.01'))
    esperado = Decimal(str(checkout.valor or 0)).quantize(Decimal('0.01'))
    if recebido != esperado:
        raise HTTPException(409, 'Valor aprovado no Mercado Pago diverge da venda.')
    if str(pagamento.get('external_reference') or '') != str(checkout.external_reference):
        raise HTTPException(409, 'Referência Mercado Pago divergente.')
    if str(checkout.status).upper() in {'CANCELLED', 'CANCELED', 'EXPIRED', 'REFUNDED'}:
        raise HTTPException(409, 'Pagamento aprovado em checkout encerrado. É necessária a conciliação.')

    from app.services.venda_gateway_service import criar_venda_paga_por_carrinho_gateway
    resultado = await criar_venda_paga_por_carrinho_gateway(
        db,
        carrinho_id=int(checkout.carrinho_id),
        gateway='MERCADO_PAGO',
        pagamento={
            **pagamento,
            'id': str(pagamento.get('id') or ''),
            'value': float(recebido),
            'externalReference': checkout.external_reference,
        },
        checkout_origem=checkout,
    )
    if not resultado.get('venda_id'):
        raise HTTPException(409, 'Pagamento aprovado, mas a compra ainda não foi liberada. É necessária a conciliação.')
    checkout.payment_id = str(pagamento.get('id') or '') or None
    checkout.status = 'APPROVED'
    checkout.venda_id = resultado.get('venda_id')
    checkout.dsorigemconfirmacao = 'CONSULTA'
    checkout.dtconfirmacao = datetime.now()
    db.commit()
    _notificar_confirmacao_mercado_pago(db, checkout)
    return {
        'pagamento_id': preference_id,
        'status': 'PAGO',
        'venda_id': resultado.get('venda_id'),
        'cashback_gerado': resultado.get('cashback_gerado', 0),
        'loja_id': getattr(checkout, 'loja_id', None),
        'tipo_compra': 'INGRESSO' if checkout.reserva_ingresso_id else 'PRODUTO',
    }


@router.get('/mercado-pago/status/{preference_id}')
async def consultar_status_checkout_mercado_pago(
    preference_id: str,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    referencia_pix = stripe_pix.referencia(preference_id)
    if referencia_pix:
        return await stripe_pix.consultar(db, referencia_pix, usuario)
    checkout = db.query(CheckoutMercadoPago).filter(
        CheckoutMercadoPago.preference_id == preference_id
    ).first()
    if not checkout:
        raise HTTPException(404, 'Checkout Mercado Pago não encontrado.')
    exigir_cliente_autenticado(usuario, checkout.cliente_id)
    return await _consultar_status_checkout_mercado_pago(checkout=checkout, db=db)


@router.post('/mercado-pago/pix/{preference_id}/cancelar')
async def cancelar_pix_mercado_pago_para_editar(
    preference_id: str,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    referencia_pix = stripe_pix.referencia(preference_id)
    if referencia_pix:
        return await stripe_pix.consultar(db, referencia_pix, usuario, cancelar=True)
    checkout = db.query(CheckoutMercadoPago).filter(
        CheckoutMercadoPago.preference_id == preference_id
    ).with_for_update().first()
    if not checkout:
        raise HTTPException(404, 'Pagamento não encontrado.')
    exigir_cliente_autenticado(usuario, checkout.cliente_id)
    if (str(checkout.metodo_solicitado or '').upper() != 'PIX'
            or checkout.reserva_ingresso_id is not None or not checkout.carrinho_id):
        raise HTTPException(409, 'Esta opção está disponível para Pix de produtos.')
    if checkout.venda_id or str(checkout.status or '').upper() == 'APPROVED':
        raise HTTPException(409, 'Este pagamento já foi aprovado. Confira sua compra na carteira.')
    if not checkout.payment_id or not checkout.lojamercadopago_id:
        raise HTTPException(409, 'Não foi possível identificar o Pix no Mercado Pago. Verifique o pagamento antes de tentar novamente.')

    token, _ = await obter_token_mercado_pago_loja(
        db, checkout.loja_id, lojamercadopago_id=checkout.lojamercadopago_id
    )
    pagamento = await buscar_pagamento_mercado_pago_por_id(
        access_token=token, payment_id=str(checkout.payment_id)
    )
    if (not pagamento or str(pagamento.get('id') or '') != str(checkout.payment_id)
            or str(pagamento.get('external_reference') or '') != str(checkout.external_reference)):
        raise HTTPException(409, 'Não foi possível confirmar os dados do Pix. Tente novamente.')
    status_mp = str(pagamento.get('status') or '').lower()
    if status_mp == 'approved':
        raise HTTPException(409, 'Este pagamento já foi aprovado. Verifique sua compra antes de continuar.')
    if status_mp in {'pending', 'in_process'}:
        pagamento = await cancelar_pagamento_mercado_pago_por_id(
            access_token=token, payment_id=str(checkout.payment_id)
        )
        status_mp = str(pagamento.get('status') or '').lower()
        if (str(pagamento.get('id') or '') != str(checkout.payment_id)
                or str(pagamento.get('external_reference') or '') != str(checkout.external_reference)):
            raise HTTPException(409, 'Não foi possível confirmar o cancelamento do Pix. Tente novamente.')
    if status_mp not in {'cancelled', 'canceled', 'expired', 'rejected'}:
        raise HTTPException(409, 'O Pix ainda não foi cancelado. Verifique o pagamento antes de continuar.')
    checkout.status = status_mp.upper()
    cancelar_uso_pendente(db, checkout)
    liberar_reserva(db, referencia=checkout.external_reference)
    db.commit()
    return {'ok': True, 'status': 'CANCELADO'}


@router.get('/mercado-pago/status/referencia/{external_reference}')
async def consultar_status_checkout_mercado_pago_por_referencia(
    external_reference: str,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    """Confirma o retorno web usando a referência que o Mercado Pago devolve."""
    checkout = db.query(CheckoutMercadoPago).filter(
        CheckoutMercadoPago.external_reference == external_reference
    ).first()
    if not checkout:
        raise HTTPException(404, 'Checkout Mercado Pago não encontrado.')
    exigir_cliente_autenticado(usuario, checkout.cliente_id)
    return await _consultar_status_checkout_mercado_pago(checkout=checkout, db=db)


@router.post('/pix')
async def criar_pix_cliente(payload: PagarNovoIn, db: Session = Depends(get_db), usuario: dict = Depends(get_usuario_logado)):
    exigir_cliente_autenticado(usuario, payload.cliente_id)
    if payload.usuario_id is not None or payload.origem_checkout != "CLIENT":
        raise HTTPException(status_code=403, detail="Origem de pagamento inválida")
    exigir_gateway(GatewayCheckout.ASAAS)
    try:
        carrinho = get_carrinho(
            db, payload.cliente_id, payload.loja_id, payload.usuario_id
        )
        _exigir_revisao_precos_campanha(carrinho)
        if not carrinho:
            raise HTTPException(status_code=404, detail='Carrinho nao encontrado')
        itens = carrinho.get('itens') or []
        if not itens:
            raise HTTPException(status_code=400, detail='Carrinho vazio')
        loja = db.query(Loja).filter(Loja.loja_id == payload.loja_id).first()
        if not loja:
            raise HTTPException(404, 'Estabelecimento não encontrado.')
        if payload.entrega and (not loja or loja.permiteentrega != 'S'):
            raise HTTPException(status_code=400, detail='Este estabelecimento não aceita delivery.')
        carrinho_id = int(carrinho.get('carrinho_id') or 0)
        if not carrinho_id:
            raise HTTPException(status_code=400, detail='Carrinho invalido')

        agora = datetime.now()
        await _cancelar_tentativas_anteriores(db, carrinho_id)
        itens_recalculados, _ = _recalcular_itens_carrinho(db, itens, payload.loja_id, payload.organizacao_id)
        validar_itens_evento_para_compra(db, itens_recalculados)
        _, valor_total, valor_taxa = _montar_itens_asaas(itens_recalculados)
        valor_taxa = round(sum(float(item.get("vrtaxaitvenda") or 0) * int(item.get("qtitcarrinho") or 1) for item in itens_recalculados), 2)
        valor_cashback, debitos_cashback = reservar_uso(db, cliente_id=payload.cliente_id, organizacao_id=payload.organizacao_id, loja_id=payload.loja_id, total_produtos=valor_total, valor_solicitado=payload.valor_cashback) if payload.usar_cashback else (Decimal("0"), [])
        valor_cobrado = round(float(Decimal(str(valor_total)) - valor_cashback), 2)
        _exigir_valor_positivo(valor_cobrado)
        valor_taxa = round(valor_taxa * (valor_cobrado / valor_total), 2) if valor_total else 0
        external_reference = (
            f'PIX-{APP_ENV.upper()}-CLIENT-{carrinho_id}-{uuid.uuid4().hex[:12]}'
        )
        api_key_loja, wallet_loja = obter_conta_asaas_da_loja(db, payload.loja_id)
        campanha_doacao = obter_campanha_doacao_vigente(db, loja_id=payload.loja_id)
        campanha_doacao = validar_campanha_para_split(
            campanha_doacao, wallet_loja=wallet_loja
        )
        await garantir_webhook_pagamentos_asaas(api_key_loja)
        customer_id = await obter_ou_criar_customer_asaas_loja(
            db, cliente_id=payload.cliente_id, loja_id=payload.loja_id,
            api_key=api_key_loja,
        )
        garantir_sem_captura_stripe(db, carrinho_id, bloquear_carrinho=True)
        checkout_previo = _reservar_checkout_asaas_compre_ganhe(
            db, itens=itens_recalculados, carrinho_id=carrinho_id, cliente_id=payload.cliente_id,
            loja_id=payload.loja_id, referencia=external_reference, valor=valor_cobrado,
            taxa=valor_taxa, cashback=valor_cashback, wallet_loja=wallet_loja,
            entrega=payload.entrega, pix=True, debitos=debitos_cashback, campanha_doacao=campanha_doacao,
        )
        cobranca = await criar_cobranca_pix_asaas(
            customer_id=customer_id,
            valor=valor_cobrado,
            descricao=f'Clubbar carrinho {carrinho_id}',
            external_reference=external_reference,
            api_key=api_key_loja,
            splits=montar_splits_pagamento(
                valor_taxa, campanha_doacao=campanha_doacao
            ),
            due_date=agora.date().isoformat(),
        )
        pagamento = cobranca['payment']
        qr = cobranca['qrCode']
        pix_id = str(pagamento['id'])
        if checkout_previo:
            registro = db.query(CheckoutAsaas).filter_by(checkout_asaas_id=checkout_previo.checkout_asaas_id).populate_existing().with_for_update().one()
            if str(registro.status or '').upper() in {'CANCELLED', 'CANCELED', 'EXPIRED', 'REJECTED'}:
                raise HTTPException(409, 'Esta cobrança já foi encerrada. Inicie um novo pagamento.')
            registro.checkout_id = pix_id
            registro.payment_id = pix_id
            registro.pix_payload = str(qr['payload'])
            registro.pix_encoded_image = str(qr.get('encodedImage') or '')
            registro.pix_expiration_date = agora + timedelta(minutes=5)
            if not registro.venda_id:
                registro.status = 'PENDING'
        else:
            registro = CheckoutAsaas(
                carrinho_id=carrinho_id,
                cliente_id=payload.cliente_id,
                loja_id=payload.loja_id,
                venda_id=None,
                checkout_id=pix_id,
                payment_id=pix_id,
                pix_qr_code_id=None,
                pix_payload=str(qr['payload']),
                pix_encoded_image=str(qr.get('encodedImage') or ''),
                pix_expiration_date=agora + timedelta(minutes=5),
                external_reference=external_reference,
                status='PENDING',
                valor=valor_cobrado,
                vrtaxaclubbar=valor_taxa,
                vrcashbackusado=valor_cashback,
                asaas_wallet_loja=wallet_loja,
                asaas_wallet_clubbar=ASAAS_CLUBBAR_WALLET_ID,
                dadosentrega=json.dumps(payload.entrega) if payload.entrega else None,
            )
            db.add(registro)
            db.flush()
            _salvar_snapshot_checkout(
                db,
                registro.checkout_asaas_id,
                itens_recalculados,
            )
        if not checkout_previo:
            registrar_snapshot_doacao(
                db,
                checkout_asaas_id=registro.checkout_asaas_id,
                campanha=campanha_doacao,
            )
        if not checkout_previo:
            vincular_uso_ao_checkout(db, debitos_cashback, registro)
        db.commit()
        return {
            'venda_id': None,
            'pagamento_id': pix_id,
            'pix_qr_code_id': None,
            'pix_copia_cola': qr['payload'],
            'encoded_image': qr.get('encodedImage'),
            'expiration_date': iso_utc(registro.pix_expiration_date),
            'valor_total': valor_cobrado,
            'valor_original': valor_total,
            'cashback_utilizado': float(valor_cashback),
            'status': 'PENDENTE',
            'reutilizado': False,
        }
    except CriacaoCobrancaAsaasRecusada:
        db.rollback()
        _liberar_checkout_asaas_recusado(db, locals().get('checkout_previo'))
        raise
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        print('[ASAAS PIX CLIENT][ERRO]', repr(exc))
        print(traceback.format_exc())
        raise HTTPException(
            status_code=500,
            detail=f'Erro ao gerar PIX Asaas ({type(exc).__name__}): {exc}',
        )


@router.post('/pedido-entrega')
async def criar_pedido_entrega(
    payload: CriarPedidoEntregaIn,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    """Fecha o carrinho de produtos como um pedido com pagamento na entrega.

    O estado financeiro permanece PENDENTE. O entregador o confirma somente
    quando lê o QR Code do pedido no endereço do cliente.
    """
    exigir_cliente_autenticado(usuario, payload.cliente_id)

    loja = (
        db.query(Loja)
        .filter(
            Loja.loja_id == payload.loja_id,
            Loja.organizacao_id == payload.organizacao_id,
            Loja.sitloja == 'ATIVA',
        )
        .first()
    )
    if not loja:
        raise HTTPException(status_code=404, detail='Estabelecimento não encontrado ou indisponível.')
    if loja.permiteentrega != 'S':
        raise HTTPException(status_code=400, detail='Este estabelecimento não aceita delivery.')

    carrinho = get_carrinho(db, payload.cliente_id, payload.loja_id, None)
    _exigir_revisao_precos_campanha(carrinho)
    if not carrinho or not carrinho.get('itens'):
        raise HTTPException(status_code=400, detail='Carrinho vazio')

    carrinho_id = int(carrinho.get('carrinho_id') or 0)
    if not carrinho_id:
        raise HTTPException(status_code=400, detail='Carrinho inválido')

    existente = (
        db.query(PedidoEntrega)
        .join(Venda, Venda.venda_id == PedidoEntrega.venda_id)
        .filter(
            Venda.carrinho_id == carrinho_id,
            Venda.cliente_id == payload.cliente_id,
        )
        .order_by(PedidoEntrega.pedidoentrega_id.desc())
        .first()
    )
    if existente:
        return {
            'pedidoentrega_id': int(existente.pedidoentrega_id),
            'venda_id': int(existente.venda_id),
            'situacao': existente.situacaopedido,
            'qrcode_token': existente.qrcode_token,
            'mensagem': 'Este pedido de entrega já foi criado.',
        }

    try:
        garantir_sem_captura_stripe(db, carrinho_id, bloquear_carrinho=True)
        itens_recalculados, total = _recalcular_itens_carrinho(
            db,
            carrinho.get('itens') or [],
            payload.loja_id,
            payload.organizacao_id,
        )
        if not itens_recalculados:
            raise HTTPException(status_code=400, detail='Carrinho vazio')
        validar_itens_evento_para_compra(db, itens_recalculados)
        if any(item.get('produto_brinde_id') for item in itens_recalculados):
            raise HTTPException(409, 'A promoção Compre e ganhe está disponível para pagamento online. Escolha PIX ou cartão.')

        carrinho_para_venda = dict(carrinho)
        carrinho_para_venda['itens'] = itens_recalculados
        carrinho_para_venda['total'] = total
        venda_criada = await criar_ou_obter_venda_idempotente(
            db,
            cliente_id=payload.cliente_id,
            loja_id=payload.loja_id,
            organizacao_id=payload.organizacao_id,
            carrinho=carrinho_para_venda,
            plataforma='WEB',
            metodo_pagamento='OUTRO',
        )
        venda_id = int(venda_criada['venda_id'])
        venda = db.query(Venda).filter(Venda.venda_id == venda_id).first()
        pagamento = (
            db.query(PagVenda)
            .filter(PagVenda.venda_id == venda_id)
            .order_by(PagVenda.pagvenda_id.desc())
            .first()
        )
        if not venda or not pagamento:
            raise HTTPException(status_code=500, detail='Não foi possível preparar o pedido.')

        cidade, estado = resolver_localidade_entrega(
            db,
            cidade_informada=payload.cidade,
            uf_informada=payload.uf,
            loja=loja,
        )

        pagamento.dsmetodopag = 'PAGAMENTO_ENTREGA'
        pagamento.provedor = 'ENTREGA'
        pagamento.sitpagvenda = 'PENDENTE'
        pagamento.vrpagvenda = total
        venda.sitvenda = 'PENDENTE'
        venda.totalvenda = total

        pedido = PedidoEntrega(
            venda_id=venda_id,
            qrcode_token=gerar_token_qr(),
            situacaopedido='AGUARDANDO_ACEITE',
            cepentrega=payload.cep.strip(),
            enderecoentrega=payload.endereco.strip(),
            numeroentrega=payload.numero.strip(),
            complementoentrega=(payload.complemento or '').strip() or None,
            bairroentrega=payload.bairro.strip(),
            cidade_id=cidade.cidade_id,
            estado_id=estado.estado_id,
            cidadeentrega=cidade.nmcidade,
            ufentrega=estado.sgestado,
            observacaoentrega=(payload.observacao or '').strip() or None,
        )
        db.add(pedido)

        carrinho_db = db.query(Carrinho).filter(Carrinho.carrinho_id == carrinho_id).first()
        if carrinho_db:
            carrinho_db.sitcarrinho = 'FECHADO'
        db.commit()
        db.refresh(pedido)
        return {
            'pedidoentrega_id': int(pedido.pedidoentrega_id),
            'venda_id': venda_id,
            'situacao': pedido.situacaopedido,
            'qrcode_token': pedido.qrcode_token,
            'mensagem': 'Pedido enviado ao estabelecimento. Aguarde o aceite.',
        }
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        print('[PEDIDO ENTREGA][ERRO]', repr(exc))
        raise HTTPException(status_code=500, detail='Não foi possível criar o pedido de entrega.')


@router.post("/pagar-asaas")
async def pagar_asaas_cliente(
    payload: PagarNovoIn,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    exigir_cliente_autenticado(usuario, payload.cliente_id)
    if payload.usuario_id is not None or payload.origem_checkout != "CLIENT":
        raise HTTPException(status_code=403, detail="Origem de pagamento inválida")
    exigir_gateway(GatewayCheckout.ASAAS)
    return await pagar_asaas(payload, db)


async def pagar_asaas(
    payload: PagarNovoIn,
    db: Session = Depends(get_db),
):
    try:
        validar_publicacao_loja(db, payload.loja_id)
        loja = db.query(Loja).filter(Loja.loja_id == payload.loja_id).first()
        if not loja:
            raise HTTPException(404, 'Estabelecimento não encontrado.')
        if payload.entrega and (not loja or loja.permiteentrega != 'S'):
            raise HTTPException(status_code=400, detail='Este estabelecimento não aceita delivery.')

        carrinho = get_carrinho(
            db,
            payload.cliente_id,
            payload.loja_id,
            payload.usuario_id,
        )
        _exigir_revisao_precos_campanha(carrinho)

        if not carrinho:
            raise HTTPException(status_code=404, detail="Carrinho nÃ£o encontrado")

        itens_car = carrinho.get("itens") or []

        if not isinstance(itens_car, list):
            raise HTTPException(
                status_code=500,
                detail="Formato invÃ¡lido dos itens do carrinho",
            )

        if not itens_car:
            raise HTTPException(status_code=400, detail="Carrinho vazio")


        itens_recalculados, total_recalculado = _recalcular_itens_carrinho(
            db,
            itens_car,
            payload.loja_id,
            payload.organizacao_id,
        )
        validar_itens_evento_para_compra(db, itens_recalculados)

        carrinho_id = int(carrinho.get("carrinho_id") or 0)

        if carrinho_id == 0:
            raise HTTPException(status_code=400, detail="Carrinho invÃ¡lido")

        await _cancelar_tentativas_anteriores(db, carrinho_id)

        cliente = (
            db.query(Cliente)
            .filter(Cliente.cliente_id == payload.cliente_id)
            .first()
        )

        if not cliente:
            raise HTTPException(status_code=404, detail="Cliente nÃ£o encontrado")

        validar_endereco_cobranca_para_cartao(cliente)

        api_key_loja, wallet_loja = obter_conta_asaas_da_loja(db, payload.loja_id)
        campanha_doacao = obter_campanha_doacao_vigente(db, loja_id=payload.loja_id)
        campanha_doacao = validar_campanha_para_split(
            campanha_doacao, wallet_loja=wallet_loja
        )
        await garantir_webhook_pagamentos_asaas(api_key_loja)
        external_reference = criar_referencia_checkout_asaas(carrinho_id)
        items_asaas, valor_total_com_taxa, valor_taxa_clubbar = _montar_itens_asaas(
            itens_recalculados
        )
        valor_cashback, debitos_cashback = reservar_uso(db, cliente_id=payload.cliente_id, organizacao_id=payload.organizacao_id, loja_id=payload.loja_id, total_produtos=valor_total_com_taxa, valor_solicitado=payload.valor_cashback) if payload.usar_cashback else (Decimal("0"), [])
        valor_cobrado = round(float(Decimal(str(valor_total_com_taxa)) - valor_cashback), 2)
        _exigir_valor_positivo(valor_cobrado)
        taxa_produtos = round(sum(float(item.get("vrtaxaitvenda") or 0) * int(item.get("qtitcarrinho") or 1) for item in itens_recalculados), 2)
        valor_taxa_clubbar = round(taxa_produtos * (valor_cobrado / valor_total_com_taxa), 2) if valor_total_com_taxa else 0
        if valor_cashback > 0:
            items_asaas = [{"externalReference": f"CARRINHO-{carrinho_id}", "name": "Compra Clubbar", "description": "Produtos com desconto de cashback", "quantity": 1, "value": valor_cobrado}]

        garantir_sem_captura_stripe(db, carrinho_id, bloquear_carrinho=True)
        checkout_previo = _reservar_checkout_asaas_compre_ganhe(
            db, itens=itens_recalculados, carrinho_id=carrinho_id, cliente_id=payload.cliente_id,
            loja_id=payload.loja_id, referencia=external_reference, valor=valor_cobrado,
            taxa=valor_taxa_clubbar, cashback=valor_cashback, wallet_loja=wallet_loja,
            entrega=payload.entrega, pix=False, debitos=debitos_cashback, campanha_doacao=campanha_doacao,
        )
        pagamento = await criar_checkout_asaas(
            valor=valor_cobrado,
            descricao=f"Compra Clubbar - Carrinho {carrinho_id}",
            external_reference=external_reference,
            carrinho_id=carrinho_id,
            api_key=api_key_loja,
            splits=montar_splits_pagamento(
                valor_taxa_clubbar,
                campanha_doacao=campanha_doacao,
                para_checkout=True,
            ),
            nome_cliente=cliente.nmcliente,
            email_cliente=cliente.emailcliente,
            cpf_cliente=cliente.nrcpfcliente,
            celular_cliente=cliente.nrtelcliente,
            endcliente=cliente.endcliente,
            nrendcliente=cliente.nrendcliente,
            complcliente=cliente.complcliente,
            bairrocliente=cliente.bairrocliente,
            cepcliente=cliente.cepcliente,
            items=items_asaas,
            billing_types=(
                ["PIX"]
                if payload.dsmetodopag == "PIX"
                else ["CREDIT_CARD"]
                if payload.dsmetodopag in {"CREDIT_CARD", "CREDITO"}
                else ["PIX", "CREDIT_CARD"]
            ),
            origem_checkout=payload.origem_checkout,
        )

        checkout_id = pagamento.get("id")
        checkout_url = pagamento.get("link")
        status_checkout = pagamento.get("status") or "ACTIVE"

        if not checkout_id or not checkout_url:
            raise HTTPException(
                status_code=500,
                detail={
                    "erro": "Asaas nÃ£o retornou id ou link do checkout.",
                    "asaas_response": pagamento,
                },
            )

        if checkout_previo:
            novo = db.query(CheckoutAsaas).filter_by(checkout_asaas_id=checkout_previo.checkout_asaas_id).populate_existing().with_for_update().one()
            if str(novo.status or '').upper() in {'CANCELLED', 'CANCELED', 'EXPIRED', 'REJECTED'}:
                raise HTTPException(409, 'Esta cobrança já foi encerrada. Inicie um novo pagamento.')
            novo.checkout_id = checkout_id
            novo.checkout_url = checkout_url
            if not novo.venda_id:
                novo.status = status_checkout
        else:
            novo = CheckoutAsaas(
                carrinho_id=carrinho_id,
                cliente_id=payload.cliente_id,
                loja_id=payload.loja_id,
                checkout_id=checkout_id,
                checkout_url=checkout_url,
                external_reference=external_reference,
                status=status_checkout,
                valor=valor_cobrado,
                vrtaxaclubbar=valor_taxa_clubbar,
                vrcashbackusado=valor_cashback,
                asaas_wallet_loja=wallet_loja,
                asaas_wallet_clubbar=ASAAS_CLUBBAR_WALLET_ID,
                dadosentrega=json.dumps(payload.entrega) if payload.entrega else None,
            )

            db.add(novo)
            db.flush()
        if not checkout_previo:
            registrar_snapshot_doacao(
                db,
                checkout_asaas_id=novo.checkout_asaas_id,
                campanha=campanha_doacao,
            )
        if not checkout_previo:
            vincular_uso_ao_checkout(db, debitos_cashback, novo)
        db.commit()

        return {
            "ok": True,
            "gateway": "ASAAS",
            "carrinho_id": carrinho_id,
            "pagamento_id": checkout_id,
            "status": status_checkout,
            "checkout_url": checkout_url,
            "external_reference": external_reference,
            "reutilizado": False,
            "valor_original": valor_total_com_taxa,
            "valor_cobrado": valor_cobrado,
            "cashback_utilizado": float(valor_cashback),
        }

    except CriacaoCobrancaAsaasRecusada:
        db.rollback()
        _liberar_checkout_asaas_recusado(db, locals().get('checkout_previo'))
        raise
    except HTTPException:
        db.rollback()
        raise

    except Exception as e:
        db.rollback()
        print("[ASAAS][ERRO]", repr(e))
        print(traceback.format_exc())

        raise HTTPException(
            status_code=500,
            detail=f"Erro ao gerar pagamento Asaas ({type(e).__name__}): {e}",
        )

@router.get("/pendente")
async def pagamento_pendente(
    cliente_id: int,
    organizacao_id: int,
    loja_id: int,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    exigir_cliente_autenticado(usuario, cliente_id)
    venda = (
        db.query(Venda)
        .filter(
            Venda.cliente_id == cliente_id,
            Venda.loja_id == loja_id,
            Venda.sitvenda.in_(["PENDENTE", "PAGA"]),
        )
        .order_by(Venda.venda_id.desc())
        .first()
    )

    if not venda:
        return {"ok": True, "found": False}

    return {
        "ok": True,
        "found": True,
        "venda_id": venda.venda_id,
        "sitvenda": venda.sitvenda,
    }


@router.get("/asaas/status/{checkout_id}")
async def consultar_status_checkout_asaas(
    checkout_id: str,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    checkout = db.query(CheckoutAsaas).filter(CheckoutAsaas.checkout_id == checkout_id).first()
    if not checkout:
        raise HTTPException(status_code=404, detail="Checkout Asaas nao encontrado")
    exigir_cliente_autenticado(usuario, checkout.cliente_id)
    return await status_checkout_asaas(checkout_id, db)


@router.post("/asaas/sandbox/confirmar/{checkout_id}")
async def confirmar_checkout_sandbox_asaas(
    checkout_id: str,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    """Rota autenticada para homologar PIX sem movimentar dinheiro real."""
    checkout = db.query(CheckoutAsaas).filter(CheckoutAsaas.checkout_id == checkout_id).first()
    if not checkout:
        raise HTTPException(status_code=404, detail="Checkout Asaas nao encontrado")
    exigir_cliente_autenticado(usuario, checkout.cliente_id)
    if not checkout.payment_id:
        raise HTTPException(status_code=422, detail="Esta tentativa não possui cobrança PIX")
    api_key_loja, _ = obter_conta_asaas_da_loja(db, checkout.loja_id)
    await confirmar_pagamento_sandbox_asaas(checkout.payment_id, api_key_loja)
    # A confirmação pode acionar o webhook antes desta resposta. Recarrega o
    # registro para não confundir uma venda já concluída com uma tentativa
    # substituída.
    db.refresh(checkout)
    return await status_checkout_asaas(checkout_id, db)


async def status_checkout_asaas(checkout_id: str, db: Session = Depends(get_db)):
    checkout_consultado = (
        db.query(CheckoutAsaas)
        .filter(CheckoutAsaas.checkout_id == checkout_id)
        .first()
    )
    if (
        checkout_consultado
        and getattr(checkout_consultado, 'carrinho_id', None) is not None
        and not getattr(checkout_consultado, 'venda_id', None)
    ):
        tentativa_atual = (
            db.query(CheckoutAsaas)
            .filter(
                CheckoutAsaas.carrinho_id == checkout_consultado.carrinho_id,
                CheckoutAsaas.venda_id.is_(None),
            )
            .order_by(CheckoutAsaas.checkout_asaas_id.desc())
            .first()
        )
        if (
            (checkout_consultado.status or '').upper()
            in {'CANCELLED', 'CANCELED', 'EXPIRED'}
            or tentativa_atual is None
            or tentativa_atual.checkout_asaas_id
            != checkout_consultado.checkout_asaas_id
        ):
            return {
                'pagamento_id': checkout_consultado.checkout_id,
                'status': 'SUBSTITUIDO',
                'detail': 'Esta tentativa foi substituida por uma mais recente.',
                'tipo_compra': 'INGRESSO'
                if getattr(checkout_consultado, 'reserva_ingresso_id', None)
                else 'PRODUTO',
            }
    checkout = checkout_consultado
    if not checkout:
        raise HTTPException(status_code=404, detail="Checkout Asaas nao encontrado")
    api_key_checkout = ASAAS_API_KEY
    if getattr(checkout, "asaas_wallet_loja", None):
        api_key_checkout, _ = obter_conta_asaas_da_loja(db, checkout.loja_id)
    status_atual = (checkout.status or "PENDENTE").upper()
    if status_atual == "CREATING_PIX" and not checkout.payment_id and api_key_checkout:
        cobranca = await buscar_cobranca_por_referencia(checkout.external_reference, api_key_checkout)
        if cobranca and cobranca.get("id"):
            checkout = db.query(CheckoutAsaas).filter_by(checkout_asaas_id=checkout.checkout_asaas_id).populate_existing().with_for_update().one()
            if not checkout.venda_id and (checkout.status or "").upper() == "CREATING_PIX":
                checkout.payment_id = str(cobranca["id"])
                checkout.pix_expiration_date = checkout.dtcriacao + timedelta(minutes=5)
                checkout.status = "PENDING"
                db.commit()
                status_atual = "PENDING"
    if (
        status_atual not in {"PAID", "RECEIVED", "CONFIRMED"}
        and api_key_checkout
        and getattr(checkout, "checkout_asaas_id", None)
    ):
        if getattr(checkout, "payment_id", None):
            pagamento = await buscar_pagamento_confirmado_por_id(
                checkout.payment_id, api_key_checkout
            )
        elif getattr(checkout, "pix_qr_code_id", None):
            pagamento = await buscar_pagamento_confirmado_por_qrcode_pix(
                checkout.pix_qr_code_id, api_key_checkout
            )
        else:
            pagamento = None
            if status_atual not in {"CREATING", "CREATING_PIX"}:
                pagamento = await buscar_pagamento_confirmado_por_checkout(
                    checkout.checkout_id, api_key_checkout
                )
            if not pagamento:
                pagamento = await buscar_pagamento_confirmado_por_referencia(
                    getattr(checkout, "external_reference", ""), api_key_checkout
                )
        if pagamento:
            from app.services.venda_gateway_service import (
                criar_venda_paga_por_carrinho_gateway,
                criar_venda_paga_por_checkout_snapshot,
                validar_confirmacao_asaas_checkout,
            )

            checkout_bloqueado = (
                db.query(CheckoutAsaas)
                .filter(CheckoutAsaas.checkout_asaas_id == checkout.checkout_asaas_id)
                .with_for_update()
                .first()
            )
            if not checkout_bloqueado:
                raise HTTPException(404, 'Checkout Asaas nao encontrado')
            checkout = checkout_bloqueado
            if checkout.venda_id:
                db.commit()
                return {
                    'pagamento_id': checkout.checkout_id,
                    'status': 'PAGO',
                    'venda_id': checkout.venda_id,
                    'loja_id': getattr(checkout, 'loja_id', None),
                    'tipo_compra': 'INGRESSO'
                    if getattr(checkout, 'reserva_ingresso_id', None)
                    else 'PRODUTO',
                    'cashback_gerado': _valor_cashback_gerado(
                        db, checkout.venda_id
                    ),
                }

            validar_confirmacao_asaas_checkout(
                db,
                checkout=checkout,
                pagamento=pagamento,
                origem_confirmacao='CONSULTA',
            )
            possui_snapshot = (
                db.query(CheckoutAsaasItem)
                .filter(
                    CheckoutAsaasItem.checkout_asaas_id
                    == checkout.checkout_asaas_id
                )
                .first()
                is not None
            )
            if possui_snapshot:
                resultado_venda = await criar_venda_paga_por_checkout_snapshot(
                    db,
                    checkout_asaas_id=checkout.checkout_asaas_id,
                    origem_confirmacao='CONSULTA',
                    gateway="ASAAS",
                    pagamento=pagamento,
                )
            else:
                resultado_venda = await criar_venda_paga_por_carrinho_gateway(
                    db,
                    carrinho_id=checkout.carrinho_id,
                    gateway="ASAAS",
                    pagamento=pagamento,
                )
            checkout.venda_id = resultado_venda.get('venda_id')
            checkout.status = "PAID"
            checkout.payment_id = str(pagamento.get("id") or "") or None
            db.commit()
            if (
                not checkout.reserva_ingresso_id
                and not resultado_venda.get('already_processed')
                and resultado_venda.get('venda_id')
            ):
                _enviar_confirmacao_produtos_sem_bloquear(
                    db, int(resultado_venda['venda_id'])
                )
            if (
                str(pagamento.get("billingType") or "").upper()
                in {"CREDIT_CARD", "DEBIT_CARD"}
                and pagamento.get("customer")
                and checkout.cliente_id
            ):
                try:
                    await atualizar_cliente_por_customer_asaas(
                        db,
                        cliente_id=checkout.cliente_id,
                        customer_id=str(pagamento["customer"]),
                        api_key=api_key_checkout,
                    )
                except Exception as exc:
                    # O pagamento e a venda permanecem válidos mesmo se a
                    # atualização complementar do perfil falhar.
                    print("[ASAAS] Erro ao atualizar endereco do cliente:", repr(exc))
            status_atual = "PAID"
        elif (
            checkout.payment_id
            and checkout.pix_expiration_date
            and checkout.pix_expiration_date <= datetime.now()
        ):
            await cancelar_pagamento_asaas(checkout.payment_id, api_key_checkout)
            checkout.status = "EXPIRED"
            cancelar_uso_pendente(db, checkout)
            liberar_reserva(db, referencia=checkout.external_reference)
            db.commit()
            status_atual = "EXPIRED"
    pago = status_atual in {"PAID", "RECEIVED", "CONFIRMED"}
    return {
        "pagamento_id": checkout.checkout_id,
        "status": "PAGO" if pago else status_atual,
        "loja_id": getattr(checkout, 'loja_id', None),
        "tipo_compra": "INGRESSO"
        if getattr(checkout, "reserva_ingresso_id", None)
        else "PRODUTO",
        "venda_id": checkout.venda_id if pago else None,
        "cashback_gerado": _valor_cashback_gerado(db, checkout.venda_id)
        if pago
        else 0.0,
    }


@router.post("/asaas/reconciliar-pendentes")
async def reconciliar_pagamentos_pendentes_asaas(
    db: Session = Depends(get_db),
    payload: dict = Depends(get_usuario_logado),
):
    """Confere compras pagas enquanto o aplicativo estava fechado."""
    if payload.get("role") != "cliente":
        raise HTTPException(status_code=403, detail="Acesso exclusivo do cliente")
    try:
        cliente_id = int(payload.get("sub"))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=403, detail="Cliente inválido") from exc

    pendentes = (
        db.query(CheckoutAsaas)
        .filter(
            CheckoutAsaas.cliente_id == cliente_id,
            CheckoutAsaas.venda_id.is_(None),
            CheckoutAsaas.status.notin_(["PAID", "CANCELLED", "CANCELED", "EXPIRED"]),
        )
        .order_by(CheckoutAsaas.checkout_asaas_id.asc())
        .limit(20)
        .all()
    )
    confirmados = []
    pendentes_com_erro = 0
    for checkout in pendentes:
        try:
            # Corrige registros legados de ingressos já vendidos sem tratá-los
            # como uma nova confirmação. Assim o aviso é exibido somente na
            # primeira conciliação real do pagamento.
            if _sincronizar_checkout_de_reserva_confirmada(db, checkout):
                continue
            if checkout.reserva_ingresso_id:
                from app.routers.reservas_ingressos import status_reserva

                resultado = await status_reserva(
                    int(checkout.reserva_ingresso_id), cliente_id, db
                )
                status_pagamento = str(
                    resultado.get("status_pagamento") or ""
                ).upper()
            else:
                resultado = await status_checkout_asaas(checkout.checkout_id, db)
                status_pagamento = str(resultado.get("status") or "").upper()
            if status_pagamento == "PAGO":
                confirmados.append(
                    {
                        "pagamento_id": checkout.checkout_id,
                        "venda_id": resultado.get("venda_id"),
                    }
                )
        except HTTPException as exc:
            # Uma tentativa pendente não pode impedir a reconciliação das demais.
            db.rollback()
            pendentes_com_erro += 1
            print("[ASAAS RECONCILIACAO] Pendente não conciliado:", exc.detail)
        except Exception as exc:
            # A reconciliação é executada em segundo plano pelo cliente. Uma
            # falha isolada do Asaas não deve interromper o uso do aplicativo
            # nem impedir que as demais cobranças sejam verificadas.
            db.rollback()
            pendentes_com_erro += 1
            print(
                "[ASAAS RECONCILIACAO] Erro inesperado no checkout "
                f"{getattr(checkout, 'checkout_id', None)}:",
                repr(exc),
            )

    return {
        "ok": True,
        "pagamentos_confirmados": confirmados,
        "pendentes_com_erro": pendentes_com_erro,
    }


@router.post('/mercado-pago/reconciliar-pendentes')
async def reconciliar_pagamentos_pendentes_mercado_pago(
    db: Session = Depends(get_db),
    payload: dict = Depends(get_usuario_logado),
):
    """Reconcilia compras Mercado Pago quando o webhook ou retorno falhar.

    A API do Mercado Pago é a fonte de verdade: mesmo que o navegador seja
    fechado ou uma notificação seja atrasada, uma compra aprovada é entregue
    na próxima abertura autenticada do Client.
    """
    if payload.get('role') != 'cliente':
        raise HTTPException(status_code=403, detail='Acesso exclusivo do cliente')
    try:
        cliente_id = int(payload.get('sub'))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=403, detail='Cliente inválido') from exc

    consulta = (
        db.query(CheckoutMercadoPago)
        .filter(
            CheckoutMercadoPago.cliente_id == cliente_id,
            or_(
                and_(
                    CheckoutMercadoPago.venda_id.is_(None),
                    CheckoutMercadoPago.status.notin_(
                        ['CANCELLED', 'EXPIRED']
                    ),
                ),
                and_(
                    CheckoutMercadoPago.venda_id.isnot(None),
                    CheckoutMercadoPago.carrinho_id.isnot(None),
                    CheckoutMercadoPago.dtemailconfirmacao.is_(None),
                ),
            ),
        )
    )
    confirmados = []
    ultimo_id = 0
    while True:
        pendentes = (consulta
            .filter(CheckoutMercadoPago.checkout_mercadopago_id > ultimo_id)
            .order_by(CheckoutMercadoPago.checkout_mercadopago_id.asc())
            .limit(20).all())
        if not pendentes:
            break
        ultimo_id = pendentes[-1].checkout_mercadopago_id
        for checkout in pendentes:
            try:
                venda_ja_confirmada = checkout.venda_id is not None
                if checkout.reserva_ingresso_id:
                    from app.routers.reservas_ingressos import status_reserva

                    if not venda_ja_confirmada:
                        reserva = db.query(ReservaIngresso).filter(
                            ReservaIngresso.reserva_ingresso_id == checkout.reserva_ingresso_id,
                            ReservaIngresso.cliente_id == cliente_id,
                        ).first()
                        venda_ja_confirmada = bool(reserva and reserva.venda_id)
                    resultado = await status_reserva(
                        int(checkout.reserva_ingresso_id), cliente_id, db
                    )
                    pago = str(resultado.get('status_pagamento') or '').upper() == 'PAGO'
                else:
                    resultado = await _consultar_status_checkout_mercado_pago(
                        checkout=checkout, db=db
                    )
                    pago = str(resultado.get('status') or '').upper() == 'PAGO'
                if pago and not venda_ja_confirmada:
                    confirmados.append(
                        {
                            'pagamento_id': checkout.preference_id,
                            'venda_id': resultado.get('venda_id'),
                        }
                    )
            except HTTPException as exc:
                # Uma consulta transitória de um checkout não pode impedir as
                # demais reconciliações pendentes do mesmo cliente.
                db.rollback()
                print('[MERCADO PAGO RECONCILIACAO] Pendente não conciliado:', exc.detail)
            except Exception:
                db.rollback()
                import logging
                logging.getLogger(__name__).exception(
                    'Falha inesperada na conciliação Mercado Pago: checkout=%s',
                    checkout.checkout_mercadopago_id,
                )


    confirmados.extend(await stripe_pix.reconciliar(db, cliente_id))
    return {'ok': True, 'pagamentos_confirmados': confirmados}
