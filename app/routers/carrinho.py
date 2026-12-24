from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi import Query
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy.orm import Session
from sqlalchemy import func, or_
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from app.database import get_db
from app.core.security import get_usuario_logado
from app.core.cliente_auth import exigir_cliente_autenticado
from app.models.carrinho import Carrinho
from app.models.itcarrinho import ItCarrinho
from app.models.produto import Produto
from app.models.loja import Loja
from app.models.eventolote import EventoLote
from app.models.eventolotepreco import EventoLotePreco
from app.models.evento import Evento
from app.models.cardapio import Cardapio, CardapioItem, CardapioLoja, CardapioVersao
from app.models.evento import Evento
from app.models.beneficio_produto import BeneficioProdutoResgate, BeneficioProdutoCampanha
from app.models.venda import Venda
from app.models.itvenda import ItVenda
from app.models.reserva_compre_ganhe import ReservaCompreGanhe
from app.services.stripe_connect import garantir_sem_captura_stripe
from app.services.cielo_google_pay import exigir_sem_pagamento_cielo
from app.models.checkout_asaas import CheckoutAsaas
from app.models.checkout_mercadopago import CheckoutMercadoPago

from app.schemas.carrinho import AddItemIn, AddItemOut, CarrinhoItemAgrupadoOut,LojaCarrinhoOut,AlterarParticipanteIn
from app.schemas.revisao_precos import RevisarPrecosIn
from app.services.carrinho_service import (
    limpar_carrinhos_abertos_cliente,
    limpar_itens_indisponiveis,
    revalidar_precos_carrinho,
    pagamento_pendente_com_grupo,
)
from app.services.cortesia_produto_service import validar_cortesia_disponivel
from app.services.precos_cardapio import preco_item_loja
from app.services.escopo_campanha import validar_cardapio_da_campanha
from app.services.campanhas_grupo import preco_grupo
from app.utils.datetime_utils import FUSO_BRASIL


router = APIRouter(prefix="/carrinho", tags=["Carrinho"])


@router.post('/{carrinho_id}/revisar-precos')
def revisar_precos(carrinho_id: int, payload: RevisarPrecosIn,
                   db: Session = Depends(get_db), usuario: dict = Depends(get_usuario_logado)):
    exigir_cliente_autenticado(usuario, payload.cliente_id)
    carrinho = (db.query(Carrinho).filter_by(carrinho_id=carrinho_id,
        cliente_id=payload.cliente_id, sitcarrinho='ABERTO').with_for_update().first())
    if not carrinho:
        raise HTTPException(404, 'Carrinho não encontrado.')
    garantir_sem_captura_stripe(db, carrinho_id)
    pendentes = revalidar_precos_carrinho(db, carrinho)
    enviados = {int(x.itcarrinho_id): Decimal(str(x.preco_atual)).quantize(Decimal('0.01')) for x in payload.itens}
    atuais = {x['itcarrinho_id']: Decimal(str(x['preco_atual'])).quantize(Decimal('0.01')) for x in pendentes}
    if len(enviados) != len(payload.itens) or not atuais or enviados != atuais:
        db.commit()
        raise HTTPException(409, 'Os valores mudaram novamente. Revise o carrinho atualizado.')
    for item in db.query(ItCarrinho).filter(ItCarrinho.carrinho_id == carrinho_id,
            ItCarrinho.itcarrinho_id.in_(atuais)).with_for_update().all():
        item.vrpreco_antes_revisao = None
    db.commit()
    return {'revisado': True}


def _verificar_carrinho_sem_pagamento_promocional(db, carrinho_id):
    db.query(Carrinho).filter(Carrinho.carrinho_id == carrinho_id).with_for_update().first()
    exigir_sem_pagamento_cielo(db, carrinho_id)
    garantir_sem_captura_stripe(db, carrinho_id)
    pendente = db.query(ReservaCompreGanhe).filter_by(carrinho_id=carrinho_id, situacao="RESERVADA").with_for_update().first()
    if pendente:
        raise HTTPException(409, "Há um pagamento pendente. Aguarde sua confirmação ou cancelamento para alterar o carrinho.")
    if pagamento_pendente_com_grupo(db, carrinho_id):
        raise HTTPException(409, "Há um pagamento pendente. Aguarde sua confirmação ou cancelamento para alterar o carrinho.")


def _autorizar_carrinho(db, usuario, carrinho_id):
    carrinho = db.query(Carrinho).filter(Carrinho.carrinho_id == carrinho_id).first()
    if not carrinho:
        raise HTTPException(status_code=404, detail="Carrinho não encontrado")
    exigir_cliente_autenticado(usuario, carrinho.cliente_id)


def _autorizar_item(db, usuario, item_id):
    item = db.query(ItCarrinho).filter(ItCarrinho.itcarrinho_id == item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Item do carrinho não encontrado")
    _autorizar_carrinho(db, usuario, item.carrinho_id)


def _economia_roleta_legada(valor_final: float, percentual: float) -> float | None:
    """Reconstrói o preço anterior somente quando os centavos são inequívocos."""
    if not 0 < percentual < 100 or valor_final <= 0:
        return None
    fator = 1 - percentual / 100
    estimado = round(valor_final / fator * 100)
    candidatos = [centavos for centavos in range(max(0, estimado - 2), estimado + 3)
                  if round((centavos / 100) * fator, 2) == round(valor_final, 2)]
    if len(candidatos) != 1:
        return None
    return round(candidatos[0] / 100 - valor_final, 2)



@router.post("/adicionar", response_model=AddItemOut)
def adicionar_item(payload: AddItemIn, db: Session = Depends(get_db), usuario: dict = Depends(get_usuario_logado)):
    exigir_cliente_autenticado(usuario, payload.cliente_id)
    return _adicionar_item(payload, db)


def _adicionar_item(payload: AddItemIn, db: Session, *, premio_do_giro: BeneficioProdutoResgate | None = None,
                    preco_confirmado: Decimal | None = None):
    if payload.grupoitem_id is not None and (payload.campanha_id is not None or payload.beneficio_resgate_id is not None):
        raise HTTPException(422, 'Não é possível acumular campanhas.')
    if payload.idtipoproduto == "P" and not payload.produto_id:
        raise HTTPException(status_code=400, detail="produto_id obrigatório")

    if (payload.idtipoproduto or "P").upper() == "I" or payload.lote_id:
        raise HTTPException(
            status_code=409,
            detail="Ingressos devem ser comprados diretamente pela reserva do evento.",
        )

    # Mutações e reservas de pagamento adquirem os bloqueios na mesma ordem.
    carrinho_existente = db.query(Carrinho).filter(
        Carrinho.cliente_id == payload.cliente_id,
        Carrinho.usuario_id == payload.usuario_id,
        Carrinho.organizacao_id == payload.organizacao_id,
        Carrinho.loja_id == payload.loja_id,
        Carrinho.sitcarrinho == "ABERTO",
    ).with_for_update().first()
    if carrinho_existente:
        _verificar_carrinho_sem_pagamento_promocional(db, carrinho_existente.carrinho_id)

    # 1) define produto_id_final dependendo do tipo
    if payload.idtipoproduto == "P":
        produto = (
            db.query(Produto)
            .filter(
                Produto.produto_id == payload.produto_id,
                Produto.organizacao_id == payload.organizacao_id,
                Produto.sitproduto == "ATIVO",
            )
            .first()
        )
        if not produto:
            raise HTTPException(status_code=404, detail="Produto não encontrado ou inativo")
        produto_id_final = int(produto.produto_id)
        lote_id_final = None
        agora = datetime.now(FUSO_BRASIL).replace(tzinfo=None)
        consulta_item = (
            db.query(CardapioItem)
            .join(CardapioVersao, CardapioVersao.cardapioversao_id == CardapioItem.cardapioversao_id)
            .join(Cardapio, Cardapio.cardapio_id == CardapioVersao.cardapio_id)
            .outerjoin(Evento, Evento.evento_id == Cardapio.evento_id)
            .join(CardapioLoja, CardapioLoja.cardapio_id == Cardapio.cardapio_id)
            .filter(
                CardapioItem.produto_id == produto_id_final,
                CardapioItem.sititem == "ATIVO",
                CardapioLoja.loja_id == payload.loja_id,
                CardapioLoja.sitassociacao == "ATIVA",
                CardapioLoja.vendas_habilitadas.is_(True),
                Cardapio.sitcardapio == "ATIVO",
                (Cardapio.evento_id.is_(None)) | (
                    (Evento.loja_id == payload.loja_id) &
                    (Evento.statusevento == 'ATIVO') &
                    (Evento.dtfimevento > agora)
                ),
                CardapioVersao.statusversao.in_(["PUBLICADA", "PROGRAMADA"]),
                (CardapioVersao.dtiniciovigencia.is_(None))
                | (CardapioVersao.dtiniciovigencia <= agora),
                (CardapioVersao.dtfimvigencia.is_(None))
                | (CardapioVersao.dtfimvigencia >= agora),
            )
        )
        if payload.cardapioitem_id:
            consulta_item = consulta_item.filter(
                CardapioItem.cardapioitem_id == payload.cardapioitem_id
            )
        item_cardapio = consulta_item.order_by(
            CardapioVersao.nrversao.desc()
        ).first()
        if not item_cardapio:
            vendas_desabilitadas = db.query(CardapioLoja).join(
                Cardapio, Cardapio.cardapio_id == CardapioLoja.cardapio_id,
            ).filter(
                CardapioLoja.loja_id == payload.loja_id,
                CardapioLoja.sitassociacao == "ATIVA",
                Cardapio.sitcardapio == "ATIVO",
                CardapioLoja.vendas_habilitadas.is_(False),
            ).first()
            raise HTTPException(
                status_code=409,
                detail=(
                    "Este estabelecimento ainda está implantando o seu cardápio. "
                    "Logo estará disponível para vendas."
                    if vendas_desabilitadas
                    else "Este produto não está disponível em um cardápio publicado."
                ),
            )
        cardapioitem_id_final = int(item_cardapio.cardapioitem_id)
        preco_loja = preco_item_loja(db, item_cardapio, payload.loja_id)
        vrunitario_final, _ = calcular_preco_final(
            preco_loja,
            tipodesconto='NENHUM' if payload.preco_normal and payload.campanha_id is None and payload.beneficio_resgate_id is None else item_cardapio.tipodesconto,
            vrdesconto=item_cardapio.vrdesconto,
            dtinidesconto=item_cardapio.dtinidesconto,
            dtfimdesconto=item_cardapio.dtfimdesconto,
        )
        preco_antes_promocao = vrunitario_final
        beneficio_resgate_id_final = None
        campanha_id_final = None
        produto_brinde_id_final = None
        aplicacao_automatica = False
        if (payload.beneficio_resgate_id is None and payload.campanha_id is None and payload.grupoitem_id is None
                and not payload.ignorar_beneficio_automatico):
            resultado = (db.query(BeneficioProdutoResgate)
                .join(BeneficioProdutoCampanha, BeneficioProdutoCampanha.beneficioprodutocampanha_id == BeneficioProdutoResgate.campanha_id)
                .filter(BeneficioProdutoResgate.cliente_id == payload.cliente_id,
                        BeneficioProdutoResgate.produto_id == produto_id_final,
                        BeneficioProdutoResgate.situacao.in_(("SORTEADO", "DISPONIVEL")),
                        BeneficioProdutoCampanha.loja_id == payload.loja_id,
                        BeneficioProdutoCampanha.organizacao_id == payload.organizacao_id,
                        BeneficioProdutoCampanha.tipo == "ROLETA",
                        BeneficioProdutoCampanha.situacao == "ATIVA",
                        or_(BeneficioProdutoCampanha.cardapio_id.is_(None), BeneficioProdutoCampanha.cardapio_id == db.query(CardapioVersao.cardapio_id).filter(CardapioVersao.cardapioversao_id == item_cardapio.cardapioversao_id).scalar_subquery()),
                        BeneficioProdutoCampanha.dthrinicio <= agora,
                        or_(BeneficioProdutoCampanha.dthrfim.is_(None), BeneficioProdutoCampanha.dthrfim >= agora))
                .order_by(BeneficioProdutoResgate.beneficioprodutoresgate_id.desc())
                .with_for_update().first())
            if resultado:
                em_compra = (db.query(ItVenda.itvenda_id)
                    .join(Venda, Venda.venda_id == ItVenda.venda_id)
                    .filter(ItVenda.beneficioprodutoresgate_id == resultado.beneficioprodutoresgate_id,
                            ItVenda.sititvenda == "ATIVO", Venda.sitvenda == "PENDENTE").with_for_update().first())
                if em_compra:
                    raise HTTPException(409, "Este giro está vinculado a um pagamento pendente.")
                em_carrinho = (db.query(ItCarrinho.itcarrinho_id)
                    .join(Carrinho, Carrinho.carrinho_id == ItCarrinho.carrinho_id)
                    .filter(ItCarrinho.beneficioprodutoresgate_id == resultado.beneficioprodutoresgate_id,
                            Carrinho.sitcarrinho == "ABERTO").with_for_update().first())
                if not em_carrinho:
                    resultado.situacao = "DISPONIVEL"
                    resultado.carrinho_id = None
                    db.flush()
                    payload = payload.model_copy(update={"beneficio_resgate_id": int(resultado.beneficioprodutoresgate_id)})
                    premio_do_giro = resultado
                    aplicacao_automatica = True
        if payload.beneficio_resgate_id is not None:
            if int(payload.qt) != 1 and not aplicacao_automatica:
                raise HTTPException(422, "O benefício resgatado vale para uma unidade.")
            resgate = db.query(BeneficioProdutoResgate).filter(
                BeneficioProdutoResgate.beneficioprodutoresgate_id == payload.beneficio_resgate_id,
                BeneficioProdutoResgate.cliente_id == payload.cliente_id,
                BeneficioProdutoResgate.produto_id == produto_id_final,
                BeneficioProdutoResgate.situacao == "DISPONIVEL",
            ).with_for_update().first()
            campanha = db.query(BeneficioProdutoCampanha).filter(
                BeneficioProdutoCampanha.beneficioprodutocampanha_id == resgate.campanha_id).first() if resgate else None
            if not resgate or not campanha or campanha.loja_id != payload.loja_id or campanha.organizacao_id != payload.organizacao_id or (campanha.tipo != "ROLETA" and resgate.dtexpiracao and resgate.dtexpiracao < agora):
                raise HTTPException(409, "O benefício não está mais disponível.")
            validar_cardapio_da_campanha(db, campanha, cardapioitem_id_final)
            if resgate.carrinho_id is not None:
                raise HTTPException(409, "Este giro já foi aplicado.")
            existente = db.query(ItCarrinho.itcarrinho_id).join(Carrinho, Carrinho.carrinho_id == ItCarrinho.carrinho_id).filter(
                ItCarrinho.beneficioprodutoresgate_id == resgate.beneficioprodutoresgate_id,
                Carrinho.sitcarrinho == "ABERTO").first()
            if existente:
                raise HTTPException(409, "Este desconto já está no carrinho.")
            # A roleta usa o preço normal, sem acumular o desconto do cardápio.
            preco_base_roleta = Decimal(str(preco_loja))
            vrunitario_final = (preco_base_roleta * (1 - Decimal(str(resgate.percentual_desconto or 0)) / 100)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP)
            if preco_confirmado is not None and vrunitario_final != preco_confirmado:
                raise HTTPException(409, "O preço mudou. Atualize o cardápio antes de girar novamente.")
            if campanha.tipo == "ROLETA":
                resgate.dtexpiracao = None
            beneficio_resgate_id_final = int(resgate.beneficioprodutoresgate_id)
        if payload.campanha_id is not None:
            campanha_promocional = (
                db.query(BeneficioProdutoCampanha)
                .filter(
                    BeneficioProdutoCampanha.beneficioprodutocampanha_id
                    == payload.campanha_id,
                    BeneficioProdutoCampanha.tipo.in_(("PACOTE", "PERCENTUAL", "VALOR", "COMPRE_GANHE")),
                    BeneficioProdutoCampanha.produto_id == produto_id_final,
                    BeneficioProdutoCampanha.loja_id == payload.loja_id,
                    BeneficioProdutoCampanha.organizacao_id
                    == payload.organizacao_id,
                    BeneficioProdutoCampanha.situacao == "ATIVA",
                    BeneficioProdutoCampanha.dthrinicio <= agora,
                    or_(
                        BeneficioProdutoCampanha.dthrfim.is_(None),
                        BeneficioProdutoCampanha.dthrfim >= agora,
                    ),
                )
                .with_for_update()
                .first()
            )
            if not campanha_promocional:
                raise HTTPException(409, "Esta promoção não está mais disponível.")
            validar_cardapio_da_campanha(db, campanha_promocional, cardapioitem_id_final)
            if payload.beneficio_resgate_id is not None:
                raise HTTPException(422, "Não combine promoções com um benefício resgatado.")
            if campanha_promocional.tipo == "PACOTE":
                vrunitario_final = campanha_promocional.vrpacote
            elif campanha_promocional.tipo == "COMPRE_GANHE":
                if carrinho_existente:
                    pagamento_pendente = any(
                        db.query(modelo).filter(
                            modelo.carrinho_id == carrinho_existente.carrinho_id,
                            modelo.venda_id.is_(None),
                            modelo.status.in_(statuses),
                        ).with_for_update().first()
                        for modelo, statuses in (
                            (CheckoutAsaas, ['CREATING', 'CREATING_PIX', 'PENDING', 'ACTIVE']),
                            (CheckoutMercadoPago, ['CREATING', 'PENDING', 'IN_PROCESS', 'ACTIVE', 'APPROVED']),
                        )
                    )
                    if pagamento_pendente:
                        raise HTTPException(409, 'Há um pagamento pendente para este carrinho. Aguarde a confirmação ou o cancelamento antes de adicionar a promoção.')
                brinde = db.query(Produto).filter(
                    Produto.produto_id == campanha_promocional.produto_brinde_id,
                    Produto.organizacao_id == payload.organizacao_id,
                    Produto.sitproduto == "ATIVO",
                ).first()
                if not brinde or vrunitario_final <= 0:
                    raise HTTPException(409, "Esta promoção não está mais disponível.")
                produto_brinde_id_final = int(brinde.produto_id)
            elif campanha_promocional.tipo == "VALOR":
                desconto = Decimal(str(campanha_promocional.valor_desconto or 0))
                base = Decimal(str(preco_loja))
                if desconto <= 0 or desconto >= base:
                    raise HTTPException(409, "O valor desta promoção é inválido para este produto.")
                preco_antes_promocao = base
                vrunitario_final = (base - desconto).quantize(Decimal('0.01'))
            else:
                percentual = float(campanha_promocional.percentual_desconto or 0)
                if percentual <= 0 or percentual >= 100:
                    raise HTTPException(409, "O percentual desta promoção é inválido.")
                vrunitario_final = round(
                    vrunitario_final * (1 - percentual / 100), 2
                )
            campanha_id_final = int(
                campanha_promocional.beneficioprodutocampanha_id
            )
        if payload.grupoitem_id is not None:
            vrunitario_final = preco_grupo(db, payload.grupoitem_id, item_cardapio, payload.loja_id, payload.organizacao_id)
            preco_antes_promocao = Decimal(str(preco_loja))
        if vrunitario_final <= 0:
            if int(payload.qt) != 1:
                raise HTTPException(
                    422,
                    "Cortesia limitada a 1 unidade por transação.",
                )
            validar_cortesia_disponivel(
                db,
                cardapioitem_id=cardapioitem_id_final,
                quantidade=int(payload.qt),
            )

    # 2) carrinho aberto do cliente
    carr = (
        db.query(Carrinho)
        .filter(
            Carrinho.cliente_id == payload.cliente_id,
            Carrinho.usuario_id == payload.usuario_id,
            Carrinho.organizacao_id == payload.organizacao_id,
            Carrinho.loja_id == payload.loja_id,
            Carrinho.sitcarrinho == "ABERTO",
        )
        .first()
    )
    if not carr:
        carr = Carrinho(
            organizacao_id=payload.organizacao_id,
            loja_id=payload.loja_id,
            cliente_id=payload.cliente_id,
            usuario_id=payload.usuario_id,
        )
        db.add(carr)
        db.flush()

    _verificar_carrinho_sem_pagamento_promocional(db, carr.carrinho_id)

    if premio_do_giro is not None:
        premio_do_giro.carrinho_id = carr.carrinho_id

    if vrunitario_final <= 0:
        ja_adicionada = db.query(ItCarrinho.itcarrinho_id).filter(
            ItCarrinho.carrinho_id == carr.carrinho_id,
            ItCarrinho.cardapioitem_id == cardapioitem_id_final,
            ItCarrinho.vrunitario <= 0,
        ).first()
        if ja_adicionada:
            raise HTTPException(
                409,
                "Esta cortesia já está no carrinho. O limite é de 1 unidade por transação.",
            )

    # 3) cada unidade ocupa uma linha. A API de consulta agrupa visualmente
    # produtos iguais que possuem a mesma observação.
    itens = [
        ItCarrinho(
            carrinho_id=int(carr.carrinho_id),
            produto_id=produto_id_final,
            cardapioitem_id=cardapioitem_id_final,
            beneficioprodutoresgate_id=(beneficio_resgate_id_final if not aplicacao_automatica or indice == 0 else None),
            beneficioprodutocampanha_id=campanha_id_final,
            produto_brinde_id=produto_brinde_id_final,
            grupoitem_id=payload.grupoitem_id,
            preco_normal=(payload.preco_normal or payload.grupoitem_id is not None) and campanha_id_final is None and beneficio_resgate_id_final is None,
            vrunitario=(vrunitario_final if not aplicacao_automatica or indice == 0 else preco_antes_promocao),
            vrpreco_original=(preco_base_roleta if beneficio_resgate_id_final and (not aplicacao_automatica or indice == 0) else preco_antes_promocao * int(campanha_promocional.qtitenspacote or 1) if campanha_id_final and campanha_promocional.tipo == "PACOTE" else preco_antes_promocao if campanha_id_final or payload.grupoitem_id else None),
            qtitcarrinho=1,
            dsobsitcar=(payload.obs or "").strip() or None,
            lote_id=lote_id_final,
            nmparticipante=payload.nmparticipante,
            cpfparticipante=payload.cpfparticipante,
        )
        for indice in range(int(payload.qt))
    ]

    db.add_all(itens)
    db.commit()
    item = itens[-1]
    db.refresh(item)

    return AddItemOut(
        carrinho_id=int(carr.carrinho_id),
        itcarrinho_id=int(item.itcarrinho_id),
        produto_id=int(item.produto_id),
        qt=int(payload.qt),
        obs=item.dsobsitcar,
        nmparticipante=item.nmparticipante,
        cpfparticipante=item.cpfparticipante,

    )

@router.get("/qt")
def get_qt_carrinho_loja(cliente_id: int, loja_id: int, db: Session = Depends(get_db), usuario: dict = Depends(get_usuario_logado)):
    exigir_cliente_autenticado(usuario, cliente_id)
    # 1) encontra carrinho único
    carr = (
        db.query(Carrinho)
        .filter(
            Carrinho.cliente_id == cliente_id,
            Carrinho.loja_id == loja_id,
            Carrinho.sitcarrinho == "ABERTO",
        )
        .first()
    )

    if not carr:
        return {"carrinho_id": None, "qt": 0}

    removidos = limpar_itens_indisponiveis(
        db,
        int(carr.carrinho_id),
        int(carr.loja_id),
    )
    if removidos:
        db.commit()

    row = (
        db.query(
            func.coalesce(func.sum(ItCarrinho.qtitcarrinho), 0).label("qt"),
            func.coalesce(func.sum(ItCarrinho.qtitcarrinho * ItCarrinho.vrunitario), 0).label("total"),
        )
        .join(Produto, Produto.produto_id == ItCarrinho.produto_id)
        .filter(ItCarrinho.carrinho_id    == carr.carrinho_id)
        .first()
    )

    qt = int(row.qt or 0)
    total = float(row.total or 0.0)

    return {"carrinho_id": int(carr.carrinho_id), "qt": qt, "total": total}


@router.get("/qtde_itens_geral")
def get_qt_itens_geral(cliente_id: int, db: Session = Depends(get_db), usuario: dict = Depends(get_usuario_logado)):
    exigir_cliente_autenticado(usuario, cliente_id)
    limpar_carrinhos_abertos_cliente(db, cliente_id)
    # Soma a quantidade de itens em todos os carrinhos ABERTOS do cliente
    row = (
        db.query(
            func.coalesce(func.sum(ItCarrinho.qtitcarrinho), 0).label("qt")
        )
        .join(Carrinho, Carrinho.carrinho_id == ItCarrinho.carrinho_id)
        .filter(
            Carrinho.cliente_id == cliente_id,
            Carrinho.sitcarrinho == "ABERTO"
        )
        .first()
    )

    qt = int(row.qt or 0)

    return {"qt_total": qt}

from datetime import datetime

def calcular_preco_final(
    vrprecoprod,
    *,
    tipodesconto=None,
    vrdesconto=None,
    dtinidesconto=None,
    dtfimdesconto=None,
):
    agora = datetime.now(FUSO_BRASIL).replace(tzinfo=None)

    tipodesconto = (tipodesconto or "NENHUM").upper()
    vrdesconto = float(vrdesconto or 0)
    vrprecoprod = float(vrprecoprod or 0)

    dtini = dtinidesconto
    dtfim = dtfimdesconto

    desconto_ativo = False

    if tipodesconto != "NENHUM":
        dentro_periodo = True

        if dtini and agora < dtini:
            dentro_periodo = False

        if dtfim and agora > dtfim:
            dentro_periodo = False

        desconto_ativo = dentro_periodo

    if not desconto_ativo:
        return vrprecoprod, False

    if tipodesconto == "VALOR":
        vrprecofinal = max(0, vrprecoprod - vrdesconto)
    elif tipodesconto == "PERCENTUAL":
        vrprecofinal = max(0, vrprecoprod - (vrprecoprod * vrdesconto / 100))
    else:
        vrprecofinal = vrprecoprod

    return round(vrprecofinal, 2), True

# busca os itens do carrinho que pode ser produto ou ingresso
# falta colocar join para trazer a foto do evento quando o produto for ingresso.
@router.get("/itens")
def obter_itens_carrinho(
    request: Request,
    cliente_id: int,
    organizacao_id: int,
    loja_id: int,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    exigir_cliente_autenticado(usuario, cliente_id)
    carrinho = (
        db.query(Carrinho)
        .filter(
            Carrinho.cliente_id == cliente_id,
            Carrinho.organizacao_id == organizacao_id,
            Carrinho.loja_id == loja_id,
            Carrinho.sitcarrinho == "ABERTO",
        )
        .with_for_update().first()
    )

    if not carrinho:
        return {
            "carrinho_id": 0,
            "qt_total": 0,
            "total": 0,
            "itens": [],
        }

    alteracoes_preco = revalidar_precos_carrinho(db, carrinho)
    db.commit()

    itens_db = (
        db.query(
            ItCarrinho.itcarrinho_id,
            ItCarrinho.produto_id,
            ItCarrinho.cardapioitem_id,
            ItCarrinho.beneficioprodutocampanha_id,
            ItCarrinho.grupoitem_id,
            ItCarrinho.produto_brinde_id,
            ItCarrinho.beneficioprodutoresgate_id,
            ItCarrinho.vrpreco_original,
            Produto.nmproduto,
            Produto.dsproduto,
            ItCarrinho.vrunitario.label("vrprecoprod"),
            Produto.urlfotoproduto,
            ItCarrinho.qtitcarrinho,
            ItCarrinho.dsobsitcar,
            ItCarrinho.nmparticipante,
            ItCarrinho.cpfparticipante,
        )
        .join(Produto, Produto.produto_id == ItCarrinho.produto_id)
        .filter(ItCarrinho.carrinho_id == carrinho.carrinho_id)
        .all()
    )
    campanha_ids = {
        int(item.beneficioprodutocampanha_id)
        for item in itens_db
        if item.beneficioprodutocampanha_id is not None
    }
    campanhas = {
        int(campanha.beneficioprodutocampanha_id): campanha
        for campanha in db.query(BeneficioProdutoCampanha)
        .filter(
            BeneficioProdutoCampanha.beneficioprodutocampanha_id.in_(
                campanha_ids or {-1}
            )
        )
        .all()
    }

    brinde_ids = {int(i.produto_brinde_id) for i in itens_db if i.produto_brinde_id}
    brindes = {int(p.produto_id): p.nmproduto for p in db.query(Produto).filter(
        Produto.produto_id.in_(brinde_ids or {-1})
    ).all()}

    resgate_ids = {int(item.beneficioprodutoresgate_id) for item in itens_db
                   if item.beneficioprodutoresgate_id is not None and item.vrpreco_original is None}
    resgates = {int(item.beneficioprodutoresgate_id): item for item in db.query(BeneficioProdutoResgate)
                .filter(BeneficioProdutoResgate.beneficioprodutoresgate_id.in_(resgate_ids or {-1})).all()}
    itens = []
    total = 0.0
    qt_total = 0

    for i in itens_db:
        vrprecofinal = float(i.vrprecoprod or 0)
        descontoativo = False

        qt = int(i.qtitcarrinho or 0)
        subtotal = float(vrprecofinal) * qt

        total += subtotal
        qt_total += qt

        tipo_produto = "P"
        campanha_id = i.beneficioprodutocampanha_id
        campanha = campanhas.get(int(campanha_id)) if campanha_id else None
        economia = (round(max(0, float(i.vrpreco_original) - vrprecofinal) * qt, 2)
                    if i.vrpreco_original is not None else None)
        if economia is None and i.beneficioprodutoresgate_id is not None:
            resgate = resgates.get(int(i.beneficioprodutoresgate_id))
            if resgate:
                unitaria = _economia_roleta_legada(vrprecofinal, float(resgate.percentual_desconto or 0))
                economia = round(unitaria * qt, 2) if unitaria is not None else None

        itens.append(
            {
                "itcarrinho_id": i.itcarrinho_id,
                "produto_id": i.produto_id,
                "cardapioitem_id": i.cardapioitem_id,
                "campanha_id": campanha_id,
                "grupoitem_id": i.grupoitem_id,
                "produto_brinde_id": i.produto_brinde_id,
                "nmproduto_brinde": brindes.get(int(i.produto_brinde_id)) if i.produto_brinde_id else None,
                "beneficio_resgate_id": i.beneficioprodutoresgate_id,
                "valor_economia": economia,
                "qtitenspacote": int(campanha.qtitenspacote)
                if campanha and campanha.qtitenspacote
                else None,
                "vrpacote": float(campanha.vrpacote)
                if campanha and campanha.vrpacote is not None
                else None,
                "tipo_campanha": campanha.tipo if campanha else None,
                "nmproduto": i.nmproduto,
                "dsproduto": i.dsproduto,
                "idtipoproduto": tipo_produto,
                "vrprecoprod": float(i.vrprecoprod or 0),
                "vrprecofinal": float(vrprecofinal),
                "descontoativo": descontoativo,
                "tipodesconto": "NENHUM",
                "vrdesconto": 0,
                "urlfotoproduto": f"{i.urlfotoproduto}" if i.urlfotoproduto else "",
                "qt": qt,
                "observacao": i.dsobsitcar or "",
                "subtotal": round(subtotal, 2),
                "nmparticipante": i.nmparticipante,
                "cpfparticipante": i.cpfparticipante,
            }
        )

    return {
        "carrinho_id": carrinho.carrinho_id,
        "qt_total": qt_total,
        "total": round(total, 2),
        "itens": itens,
        "precos_atualizados": alteracoes_preco,
    }


@router.delete("/{carrinho_id}/produto/{produto_id}/um")
def remover_uma_unidade(
    carrinho_id: int,
    produto_id: int,
    observacao: str = Query(""),
    cardapioitem_id: int | None = Query(None),
    campanha_id: int | None = Query(None),
    grupoitem_id: int | None = Query(None),
    beneficio_resgate_id: int | None = Query(None),
    produto_brinde_id: int | None = Query(None),
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    _autorizar_carrinho(db, usuario, carrinho_id)
    _verificar_carrinho_sem_pagamento_promocional(db, carrinho_id)
    observacao = (observacao or "").strip()

    filtro_cardapio = ""
    if cardapioitem_id is not None:
        filtro_cardapio = "AND cardapioitem_id = :cardapioitem_id"
    filtro_campanha = (
        "AND beneficioprodutocampanha_id = :campanha_id"
        if campanha_id is not None
        else "AND beneficioprodutocampanha_id IS NULL"
    )

    filtro_beneficio = (
        "AND beneficioprodutoresgate_id = :beneficio_resgate_id"
        if beneficio_resgate_id is not None
        else "AND beneficioprodutoresgate_id IS NULL"
    )
    filtro_brinde = "AND produto_brinde_id = :produto_brinde_id" if produto_brinde_id is not None else ""
    filtro_grupo = 'AND grupoitem_id = :grupoitem_id' if grupoitem_id is not None else 'AND grupoitem_id IS NULL'
    res = db.execute(
        text(f"""
            DELETE FROM itcarrinho
            WHERE carrinho_id = :cid
              AND produto_id = :pid
              AND COALESCE(dsobsitcar, '') = :observacao
              {filtro_cardapio}
              {filtro_campanha}
              {filtro_beneficio}
              {filtro_brinde}
              {filtro_grupo}
            ORDER BY dtcriacao DESC, itcarrinho_id DESC
            LIMIT 1
        """),
        {
            "cid": carrinho_id,
            "pid": produto_id,
            "observacao": observacao,
            "cardapioitem_id": cardapioitem_id,
            "campanha_id": campanha_id,
            "grupoitem_id": grupoitem_id,
            "beneficio_resgate_id": beneficio_resgate_id,
            "produto_brinde_id": produto_brinde_id,
        },
    )
    db.commit()

    if res.rowcount == 0:
        raise HTTPException(status_code=404, detail="Produto não encontrado no carrinho")

    return {"ok": True, "msg": "Removida 1 unidade do produto do carrinho"}


@router.post("/itens/{itcarrinho_id}/adicionar-um")
def adicionar_um_item_carrinho(itcarrinho_id: int, db: Session = Depends(get_db), usuario: dict = Depends(get_usuario_logado)):
    _autorizar_item(db, usuario, itcarrinho_id)
    row = db.execute(
        text("""
            SELECT itcarrinho_id, vrunitario, beneficioprodutoresgate_id
            FROM itcarrinho
            WHERE itcarrinho_id = :itcarrinho_id
        """),
        {"itcarrinho_id": itcarrinho_id}
    ).first()

    if not row:
        raise HTTPException(status_code=404, detail="Item do carrinho não encontrado")
    if row.beneficioprodutoresgate_id is not None:
        raise HTTPException(status_code=422, detail="O prêmio da roleta vale para uma unidade.")
    if float(row.vrunitario or 0) <= 0:
        raise HTTPException(
            status_code=422,
            detail="Cortesia limitada a 1 unidade por transação.",
        )

    item_atual = db.query(ItCarrinho).filter(ItCarrinho.itcarrinho_id == itcarrinho_id).first()
    if not item_atual:
        raise HTTPException(404, "Item do carrinho não encontrado")
    _verificar_carrinho_sem_pagamento_promocional(db, item_atual.carrinho_id)

    db.execute(
        text("""
            INSERT INTO itcarrinho (
                carrinho_id,
                produto_id,
                cardapioitem_id,
                vrunitario,
                lote_id,
                beneficioprodutocampanha_id,
                grupoitem_id,
                produto_brinde_id,
                vrpreco_original,
                preco_normal,
                qtitcarrinho,
                dsobsitcar
            )
            SELECT
                carrinho_id,
                produto_id,
                cardapioitem_id,
                vrunitario,
                lote_id,
                beneficioprodutocampanha_id,
                grupoitem_id,
                produto_brinde_id,
                vrpreco_original,
                preco_normal,
                1,
                dsobsitcar
            FROM itcarrinho
            WHERE itcarrinho_id = :itcarrinho_id
        """),
        {"itcarrinho_id": itcarrinho_id}
    )

    db.commit()

    return {
        "ok": True,
        "mensagem": "Uma unidade adicionada ao carrinho"
    }



@router.get("/itens/agrupados", response_model=list[CarrinhoItemAgrupadoOut])
def get_itens_carrinho(
    cliente_id: int,
    organizacao_id: int,
    loja_id: int,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    exigir_cliente_autenticado(usuario, cliente_id)
    # (opcional) normaliza observação: NULL e "" viram ""
    # obs_norm = func.coalesce(func.nullif(ItCarrinho.dsobsitcar, ""), "")
    obs_norm = ItCarrinho.dsobsitcar

    q = (
        db.query(
            Carrinho.organizacao_id.label("organizacao_id"),
            Carrinho.loja_id.label("loja_id"),
            Carrinho.cliente_id.label("cliente_id"),
            Carrinho.carrinho_id.label("carrinho_id"),

            ItCarrinho.produto_id.label("produto_id"),
            obs_norm.label("dsobsitcar"),
            ItCarrinho.beneficioprodutocampanha_id.label("campanha_id"),
            func.sum(ItCarrinho.qtitcarrinho).label("qtitcarrinho"),

            Produto.nmproduto.label("nmproduto"),
            ItCarrinho.vrunitario.label("vrprecoprod"),
            Produto.img.label("img"),
        )
        .join(ItCarrinho, ItCarrinho.carrinho_id == Carrinho.carrinho_id)
        .join(
            Produto,
            (Produto.produto_id == ItCarrinho.produto_id)
            & (Produto.organizacao_id == Carrinho.organizacao_id),
        )
        .filter(Carrinho.cliente_id == int(cliente_id))
        .filter(Carrinho.organizacao_id == int(organizacao_id))
        .filter(Carrinho.loja_id == int(loja_id))
        .filter(Carrinho.sitcarrinho == 'ABERTO')
        .group_by(
            Carrinho.organizacao_id,
            Carrinho.loja_id,
            Carrinho.cliente_id,
            Carrinho.carrinho_id,

            ItCarrinho.produto_id,
            obs_norm,
            ItCarrinho.beneficioprodutocampanha_id,

            Produto.nmproduto,
            ItCarrinho.vrunitario,
            Produto.img,
        )
        .order_by(Produto.nmproduto.asc(), obs_norm.asc())
    )

    rows = q.all()

    return [
        {
            "organizacao_id": r.organizacao_id,
            "loja_id": r.loja_id,
            "cliente_id": r.cliente_id,
            "carrinho_id": r.carrinho_id,
            "produto_id": r.produto_id,
            "dsobsitcar": r.dsobsitcar,
            "campanha_id": r.campanha_id,
            "qtitcarrinho": int(r.qtitcarrinho or 0),
            "nmproduto": r.nmproduto,
            "vrprecoprod": float(r.vrprecoprod) if r.vrprecoprod is not None else None,
            "img": r.img,
        }
        for r in rows
    ]


@router.get("/lojas", response_model=list[LojaCarrinhoOut])
def get_lojas_com_carrinho(
    cliente_id: int,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    exigir_cliente_autenticado(usuario, cliente_id)
    limpar_carrinhos_abertos_cliente(db, cliente_id)
    rows = (
        db.query(
            Loja.loja_id.label("loja_id"),
            Loja.organizacao_id.label("organizacao_id"),
            Loja.nmloja.label("nmloja"),
            Loja.dsbairroloja.label("dsbairroloja"),
            Loja.urllogoloja.label("urllogoloja"),
            func.coalesce(func.sum(ItCarrinho.qtitcarrinho), 0).label("qt_itens"),
        )
        .join(Carrinho, Carrinho.loja_id == Loja.loja_id)
        .join(ItCarrinho, ItCarrinho.carrinho_id == Carrinho.carrinho_id)
        .filter(Carrinho.cliente_id == cliente_id)
        .filter(Carrinho.sitcarrinho == "ABERTO")
        .group_by(
            Loja.loja_id,
            Loja.organizacao_id,
            Loja.nmloja,
            Loja.dsbairroloja,
            Loja.urllogoloja,
        )
        .order_by(Loja.nmloja.asc())
        .all()
    )

    return [
        LojaCarrinhoOut(
            loja_id=row.loja_id,
            organizacao_id=row.organizacao_id,
            nmloja=row.nmloja,
            dsbairroloja=row.dsbairroloja,
            urllogoloja=row.urllogoloja,
            total_itens=int(row.qt_itens or 0),
        )
        for row in rows
    ]

@router.put("/itcarrinho/{itcarrinho_id}/participante")
def alterar_participante_itcarrinho(
    itcarrinho_id: int,
    payload: AlterarParticipanteIn,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    _autorizar_item(db, usuario, itcarrinho_id)
    nome = payload.nmparticipante.strip()
    cpf = "".join(ch for ch in payload.cpfparticipante if ch.isdigit())

    if not nome:
        raise HTTPException(status_code=400, detail="Nome do participante obrigatório")

    if len(cpf) != 11:
        raise HTTPException(status_code=400, detail="CPF do participante inválido")

    item = db.query(ItCarrinho).filter(ItCarrinho.itcarrinho_id == itcarrinho_id).first()

    if not item:
        raise HTTPException(status_code=404, detail="Item do carrinho não encontrado")

    item.nmparticipante = nome
    item.cpfparticipante = cpf

    db.commit()
    db.refresh(item)

    return {
        "ok": True,
        "tipo": "itcarrinho",
        "itcarrinho_id": item.itcarrinho_id,
        "nmparticipante": item.nmparticipante,
        "cpfparticipante": item.cpfparticipante,
    }
