from fastapi import HTTPException
from sqlalchemy.orm import Session
from datetime import datetime

from app.models.carrinho import Carrinho
from app.models.itcarrinho import ItCarrinho
from app.models.produto import Produto
from app.models.loja import Loja
from app.models.cardapio import (
    Cardapio,
    CardapioItem,
    CardapioLoja,
    CardapioVersao,
    CardapioVersaoCategoria,
)
from app.models.beneficio_produto import BeneficioProdutoCampanha
from app.models.reserva_compre_ganhe import ReservaCompreGanhe
from app.models.checkout_asaas import CheckoutAsaas
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.services.taxa_service import calcular_taxa_ingresso_unitaria
from app.services.precos_cardapio import preco_item_loja
from app.services.campanhas_grupo import preco_grupo
from decimal import Decimal
from app.utils.datetime_utils import FUSO_BRASIL

def _preco_final(base, tipo, desconto, inicio, fim, agora):
    valor = Decimal(str(base or 0))
    tipo = (tipo or "NENHUM").upper()
    desconto = Decimal(str(desconto or 0))
    ativo = tipo != "NENHUM" and (not inicio or inicio <= agora) and (not fim or fim >= agora)
    if not ativo:
        return valor.quantize(Decimal("0.01"))
    if tipo == "VALOR":
        valor = max(Decimal("0"), valor - desconto)
    elif tipo == "PERCENTUAL":
        valor = max(Decimal("0"), valor - valor * desconto / Decimal("100"))
    return valor.quantize(Decimal("0.01"))


def pagamento_pendente_com_grupo(db: Session, carrinho_id: int) -> bool:
    if not db.query(ItCarrinho.itcarrinho_id).filter(ItCarrinho.carrinho_id == carrinho_id, ItCarrinho.grupoitem_id.isnot(None)).first():
        return False
    for modelo, estados in ((CheckoutAsaas, ('CREATING', 'CREATING_PIX', 'PENDING', 'ACTIVE', 'APPROVED')),
                            (CheckoutMercadoPago, ('CREATING', 'PENDING', 'IN_PROCESS', 'ACTIVE', 'APPROVED'))):
        if db.query(modelo).filter(modelo.carrinho_id == carrinho_id, modelo.venda_id.is_(None), modelo.status.in_(estados)).first():
            return True
    return False


def precos_pendentes_revisao(db: Session, carrinho_id: int) -> list[dict]:
    itens = (db.query(ItCarrinho, Produto.nmproduto)
             .join(Produto, Produto.produto_id == ItCarrinho.produto_id)
             .filter(ItCarrinho.carrinho_id == carrinho_id,
                     ItCarrinho.vrpreco_antes_revisao.isnot(None)).all())
    return [{
        'itcarrinho_id': int(item.itcarrinho_id),
        'produto_id': int(item.produto_id),
        'nmproduto': nome,
        'preco_anterior': float(item.vrpreco_antes_revisao),
        'preco_atual': float(item.vrunitario),
        'origem': 'campanha_grupo' if item.grupoitem_id else 'cardapio',
    } for item, nome in itens]


def revalidar_precos_carrinho(db: Session, carrinho: Carrinho) -> list[dict]:
    """Atualiza snapshots vencidos sem retirar itens quando o cardápio muda."""
    if db.query(ReservaCompreGanhe).filter_by(carrinho_id=carrinho.carrinho_id, situacao="RESERVADA").first():
        return precos_pendentes_revisao(db, carrinho.carrinho_id)
    if pagamento_pendente_com_grupo(db, carrinho.carrinho_id):
        return precos_pendentes_revisao(db, carrinho.carrinho_id)
    agora = datetime.now(FUSO_BRASIL).replace(tzinfo=None)
    itens = db.query(ItCarrinho).filter(ItCarrinho.carrinho_id == carrinho.carrinho_id).all()
    alteracoes_caixa = []
    for item in itens:
        # O prêmio já foi sorteado e permanece no carrinho. Não o
        # substituímos por regras posteriores do cardápio durante a compra.
        if (
            getattr(item, "beneficioprodutoresgate_id", None)
            or getattr(item, "beneficioprodutocampanha_id", None)
        ):
            continue
        produto = db.query(Produto).filter(Produto.produto_id == item.produto_id).first()
        if not produto or (produto.sitproduto or "").upper() != "ATIVO":
            continue
        # O mesmo produto pode existir mais de uma vez no cardápio, em
        # categorias diferentes e com preços distintos. A oferta escolhida
        # precisa acompanhar o item do carrinho, não apenas o produto-base.
        item_anterior = None
        if item.cardapioitem_id:
            item_anterior = (
                db.query(
                    CardapioItem.cardapioversao_id,
                    CardapioVersao.cardapio_id,
                    CardapioVersaoCategoria.categoria_id,
                )
                .join(
                    CardapioVersao,
                    CardapioVersao.cardapioversao_id
                    == CardapioItem.cardapioversao_id,
                )
                .join(
                    CardapioVersaoCategoria,
                    CardapioVersaoCategoria.cardapioversaocategoria_id
                    == CardapioItem.cardapioversaocategoria_id,
                )
                .filter(CardapioItem.cardapioitem_id == item.cardapioitem_id)
                .first()
            )

        consulta_atual = (
            db.query(CardapioItem)
            .join(
                CardapioVersao,
                CardapioVersao.cardapioversao_id == CardapioItem.cardapioversao_id,
            )
            .join(Cardapio, Cardapio.cardapio_id == CardapioVersao.cardapio_id)
            .join(CardapioLoja, CardapioLoja.cardapio_id == Cardapio.cardapio_id)
            .join(
                CardapioVersaoCategoria,
                CardapioVersaoCategoria.cardapioversaocategoria_id
                == CardapioItem.cardapioversaocategoria_id,
            )
            .filter(
                CardapioItem.produto_id == item.produto_id,
                CardapioItem.sititem == "ATIVO",
                CardapioLoja.loja_id == carrinho.loja_id,
                CardapioLoja.sitassociacao == "ATIVA",
                Cardapio.sitcardapio == "ATIVO",
                CardapioVersao.statusversao.in_(["PUBLICADA", "PROGRAMADA"]),
                (CardapioVersao.dtiniciovigencia.is_(None))
                | (CardapioVersao.dtiniciovigencia <= agora),
                (CardapioVersao.dtfimvigencia.is_(None))
                | (CardapioVersao.dtfimvigencia >= agora),
            )
        )

        if item_anterior:
            consulta_atual = consulta_atual.filter(
                CardapioVersao.cardapio_id == item_anterior.cardapio_id,
                CardapioVersaoCategoria.categoria_id == item_anterior.categoria_id,
            )

        item_atual = consulta_atual.order_by(CardapioVersao.nrversao.desc()).first()
        if item_atual is None:
            # Produtos não possuem preço fora de um cardápio publicado.
            # Preservamos o snapshot do carrinho até o usuário removê-lo.
            continue
        novo = _preco_final(
            preco_item_loja(db, item_atual, carrinho.loja_id),
            'NENHUM' if getattr(item, 'preco_normal', False) else item_atual.tipodesconto,
            item_atual.vrdesconto,
            item_atual.dtinidesconto,
            item_atual.dtfimdesconto,
            agora,
        )
        era_grupo = bool(getattr(item, 'grupoitem_id', None))
        if era_grupo:
            try:
                novo = preco_grupo(db, item.grupoitem_id, item_atual, carrinho.loja_id, carrinho.organizacao_id)
            except HTTPException:
                # Oferta encerrada ou retirada: volta ao preço do cardápio e
                # informa a mudança ao cliente antes de prosseguir ao pagamento.
                item.grupoitem_id = None
                item.vrpreco_original = None
        anterior = Decimal(str(item.vrunitario or 0)).quantize(Decimal("0.01"))
        if anterior != novo and carrinho.usuario_id is None and item.vrpreco_antes_revisao is None:
            item.vrpreco_antes_revisao = anterior
        if anterior != novo and carrinho.usuario_id is not None and era_grupo:
            alteracoes_caixa.append({'produto_id': int(item.produto_id), 'nmproduto': produto.nmproduto,
                'preco_anterior': float(anterior), 'preco_atual': float(novo), 'origem': 'campanha_grupo'})
        item.vrunitario = novo
        if item_atual:
            item.cardapioitem_id = item_atual.cardapioitem_id
    if itens:
        db.flush()
    return (alteracoes_caixa if carrinho.usuario_id is not None
            else precos_pendentes_revisao(db, carrinho.carrinho_id))


def limpar_itens_indisponiveis(
    db: Session,
    carrinho_id: int,
    loja_id: int,
) -> int:
    """Mantido por compatibilidade; mudanças de cardápio não apagam o carrinho."""
    return 0


def limpar_carrinhos_abertos_cliente(db: Session, cliente_id: int) -> int:
    carrinhos = (
        db.query(Carrinho)
        .filter(
            Carrinho.cliente_id == cliente_id,
            Carrinho.sitcarrinho == "ABERTO",
        )
        .all()
    )
    total_removidos = sum(
        limpar_itens_indisponiveis(
            db,
            int(carrinho.carrinho_id),
            int(carrinho.loja_id),
        )
        for carrinho in carrinhos
    )
    if total_removidos:
        db.commit()
    return total_removidos

def get_carrinho(
    db: Session,
    cliente_id: int,
    loja_id: int,
    usuario_id: int | None = None,
    *,
    commit_revisao: bool = True,
) -> dict:
    # 1) acha carrinho ABERTO do cliente (trava o registro)
    carrinho_selec = (
        db.query(Carrinho)
        .filter(
            Carrinho.loja_id == loja_id,
            Carrinho.cliente_id == cliente_id,
            Carrinho.usuario_id == usuario_id,
            Carrinho.sitcarrinho == "ABERTO",
        )
        .with_for_update()
        .first()
    )
    if not carrinho_selec:
        raise HTTPException(status_code=404, detail="Carrinho não encontrado (ABERTO)")

    alteracoes_preco = revalidar_precos_carrinho(db, carrinho_selec)
    if commit_revisao:
        db.commit()
    else:
        db.flush()

    # 2) busca itens do carrinho
    itens_car = (
        db.query(ItCarrinho)
        .filter(
            ItCarrinho.carrinho_id == carrinho_selec.carrinho_id,
            ItCarrinho.carrinho_id == Carrinho.carrinho_id
        )
        .all()
    )
    if not itens_car:
        raise HTTPException(status_code=400, detail="Carrinho sem itens")

    # 3) buscar na loja a taxa de ingresso e taxa de produto para armazenar como histórico
    loja_car = (
        db.query(Loja)
        .filter(
            Loja.loja_id == loja_id
        )
        .first()
    )
    if not loja_car:
        raise HTTPException(status_code=400, detail="Loja não encontrada")

    # 4) pega todos os produtos de uma vez (evita N+1 queries)
    produto_ids = list({it.produto_id for it in itens_car if it.produto_id is not None})
    produtos = (
        db.query(Produto)
        .filter(Produto.produto_id.in_(produto_ids))
        .all()
    )
    map_prod = {p.produto_id: p for p in produtos}
    campanha_ids = list({
        int(it.beneficioprodutocampanha_id)
        for it in itens_car
        if getattr(it, "beneficioprodutocampanha_id", None)
    })
    campanhas = {
        int(campanha.beneficioprodutocampanha_id): campanha
        for campanha in db.query(BeneficioProdutoCampanha).filter(
            BeneficioProdutoCampanha.beneficioprodutocampanha_id.in_(
                campanha_ids or [-1]
            )
        ).all()
    }

    itens_agrupados = {}
    qt_total = 0
    total = 0.0
    percentual_taxa = 0.0
    valor_taxa = 0.0

    for it in itens_car:
        qt_aux = int(getattr(it, "qtitcarrinho", 1) or 1)

        prod = map_prod.get(it.produto_id)
        if not prod:
            raise HTTPException(
                status_code=400,
                detail=f"Produto {it.produto_id} não encontrado para item do carrinho",
            )

        nmproduto     = getattr(prod, "nmproduto", "Produto")
        vrprecoprod   = float(it.vrunitario or 0)
        idtipoproduto = (getattr(prod, "idtipoproduto", "P") or "P").upper()

        subtotal = round(vrprecoprod * qt_aux, 2)
        qt_total += qt_aux
        total    += subtotal

        if idtipoproduto == "I":
            percentual_taxa = round(float(getattr(loja_car, "vrtaxaing", 0) or 0), 2)
            taxa_unitaria = calcular_taxa_ingresso_unitaria(
                Decimal(str(vrprecoprod)), Decimal(str(percentual_taxa)),
                Decimal(str(getattr(loja_car, "vrtaxaminimaingresso", 0) or 0)),
            )
            valor_taxa = float(taxa_unitaria * qt_aux)
        else:
            percentual_taxa = round(float(getattr(loja_car, "vrtaxaprod", 0) or 0), 2)
            valor_taxa = round(subtotal * (percentual_taxa / 100), 2)

        observacao = (getattr(it, "dsobsitcar", None) or "").strip()
        cardapioitem_id = getattr(it, "cardapioitem_id", None)
        beneficio_resgate_id = getattr(it, "beneficioprodutoresgate_id", None)
        campanha_id = getattr(it, "beneficioprodutocampanha_id", None)
        grupoitem_id = getattr(it, 'grupoitem_id', None)
        produto_brinde_id = getattr(it, "produto_brinde_id", None)
        campanha = campanhas.get(int(campanha_id)) if campanha_id else None
        chave = (
            int(it.produto_id), cardapioitem_id, observacao, vrprecoprod,
            beneficio_resgate_id, campanha_id, produto_brinde_id, grupoitem_id,
        )
        if chave not in itens_agrupados:
            itens_agrupados[chave] = {
                "itcarrinho_id": it.itcarrinho_id,
                "produto_id": it.produto_id,
                "cardapioitem_id": cardapioitem_id,
                "beneficio_resgate_id": beneficio_resgate_id,
                "campanha_id": campanha_id,
                "grupoitem_id": grupoitem_id,
                "produto_brinde_id": produto_brinde_id,
                "qtitenspacote": int(campanha.qtitenspacote)
                if campanha and campanha.qtitenspacote is not None else None,
                "vrpacote": float(campanha.vrpacote) if campanha and campanha.vrpacote is not None else None,
                "tipo_campanha": campanha.tipo if campanha else None,
                "nmproduto": nmproduto,
                "vrprecoprod": vrprecoprod,
                "qtitcarrinho": qt_aux,
                "dsobsitcar": observacao or None,
                "nmparticipante": it.nmparticipante,
                "cpfparticipante": it.cpfparticipante,
                "subtotal": subtotal,
                "idtipoproduto": idtipoproduto,
                "lote_id": getattr(it, "lote_id", None),
                "pctaxaitvenda": percentual_taxa,
                "vrtaxaitvenda": valor_taxa,
            }
        else:
            agrupado = itens_agrupados[chave]
            agrupado["qtitcarrinho"] += qt_aux
            agrupado["subtotal"] = round(agrupado["subtotal"] + subtotal, 2)
            agrupado["vrtaxaitvenda"] = round(
                agrupado["vrtaxaitvenda"] + valor_taxa, 2
            )

    itens_out = list(itens_agrupados.values())

    return {
        "carrinho_id": carrinho_selec.carrinho_id,
        "organizacao_id": carrinho_selec.organizacao_id,
        "usuario_id": carrinho_selec.usuario_id,
        "qt_total": qt_total,
        "total": total,
        "precos_atualizados": alteracoes_preco,
        "itens": itens_out,
    }
