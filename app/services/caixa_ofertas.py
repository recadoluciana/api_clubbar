from datetime import datetime
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.beneficio_produto import BeneficioProdutoCampanha
from app.models.produto import Produto
from app.routers.beneficios_produtos import grupos_ativos, ofertas_ativas
from app.services.escopo_campanha import campanha_disponivel_hoje
from app.utils.datetime_utils import FUSO_BRASIL


TIPOS_VENDIDOS = ("PACOTE", "PERCENTUAL", "VALOR", "COMPRE_GANHE")


def _preco_oferta(item: dict, tipo: str, *, pacote=None, percentual=None, desconto=None) -> float:
    preco_base = Decimal(str(item["vrpreco"]))
    preco_final = float(item["vrprecofinal"])
    if tipo == "PACOTE":
        return float(pacote or 0)
    if tipo == "VALOR":
        desconto = Decimal(str(desconto or 0))
        return float((preco_base - desconto).quantize(Decimal("0.01"))) if 0 < desconto < preco_base else 0
    if tipo == "PERCENTUAL":
        percentual = float(percentual or 0)
        return round(preco_final * (1 - percentual / 100), 2) if 0 < percentual < 100 else 0
    return preco_final


def ofertas_do_cardapio(db: Session, loja_id: int, cardapio: dict) -> list[dict]:
    cardapio_id = cardapio.get("cardapio_id")
    if cardapio_id is None:
        return []
    itens = [
        item for categoria in cardapio["categorias"] for item in categoria["itens"]
        if item["sitproduto"] == "ATIVO" and item["vrprecofinal"] > 0
    ]
    por_produto = {}
    for item in itens:
        por_produto.setdefault(item["produto_id"], []).append(item)

    ofertas = []
    for grupo in grupos_ativos(loja_id, cardapio_id=cardapio_id, db=db):
        produtos = []
        for entrada in grupo["itens"]:
            for item in por_produto.get(entrada["produto_id"], ()):
                preco = entrada["preco_promocional"]
                if preco is None:
                    preco = item["vrpreco"]
                if 0 < preco <= item["vrpreco"]:
                    produtos.append({
                        "cardapioitem_id": item["cardapioitem_id"], "preco": preco,
                        "grupoitem_id": entrada["grupoitem_id"],
                    })
        if produtos:
            ofertas.append({**grupo, "chave": f"grupo-{grupo['grupo_id']}", "tipo": "GRUPO", "itens": produtos})

    for campanha in ofertas_ativas(loja_id, usuario=None, cardapio_id=cardapio_id, db=db):
        tipo = campanha["tipo"]
        if tipo not in TIPOS_VENDIDOS:
            continue
        produtos = []
        for item in por_produto.get(campanha["produto_id"], ()):
            preco = _preco_oferta(
                item, tipo, pacote=campanha["vrpacote"],
                percentual=campanha["percentual_desconto"], desconto=campanha["valor_desconto"],
            )
            unidades = (campanha["qtitenspacote"] or 1) if tipo == "PACOTE" else 1
            if tipo == "PACOTE" and (unidades < 2 or round(preco * 100) < unidades):
                continue
            if preco > 0:
                produtos.append({
                    "cardapioitem_id": item["cardapioitem_id"], "preco": preco,
                    "campanha_id": campanha["campanha_id"], "unidades": unidades,
                    "produto_brinde_id": campanha["produto_brinde_id"],
                })
        if produtos:
            ofertas.append({**campanha, "chave": f"campanha-{campanha['campanha_id']}", "itens": produtos})

    for item in itens:
        preco = item["vrprecofinal"]
        if item.get("descontoativo") and 0 < preco < item["vrpreco"]:
            ofertas.append({
                "chave": f"desconto-{item['cardapioitem_id']}", "tipo": "DESCONTO",
                "nome": item["nmproduto"], "urlimagem": item.get("urlfotoproduto"),
                "itens": [{"cardapioitem_id": item["cardapioitem_id"], "preco": preco}],
            })
    return ofertas


def cotar_campanha(db: Session, loja, cardapio_id: int, item: dict, campanha_id: int) -> dict:
    agora = datetime.now(FUSO_BRASIL).replace(tzinfo=None)
    campanha = db.query(BeneficioProdutoCampanha).filter(
        BeneficioProdutoCampanha.beneficioprodutocampanha_id == campanha_id,
        BeneficioProdutoCampanha.loja_id == loja.loja_id,
        BeneficioProdutoCampanha.organizacao_id == loja.organizacao_id,
        BeneficioProdutoCampanha.produto_id == item["produto_id"],
        BeneficioProdutoCampanha.tipo.in_(TIPOS_VENDIDOS),
        BeneficioProdutoCampanha.situacao == "ATIVA",
        or_(BeneficioProdutoCampanha.cardapio_id.is_(None), BeneficioProdutoCampanha.cardapio_id == cardapio_id),
        BeneficioProdutoCampanha.dthrinicio <= agora,
        or_(BeneficioProdutoCampanha.dthrfim.is_(None), BeneficioProdutoCampanha.dthrfim >= agora),
    ).with_for_update().populate_existing().first()
    if not campanha or not campanha_disponivel_hoje(campanha, agora):
        raise HTTPException(409, "Esta promoção não está mais disponível.")
    preco = _preco_oferta(
        item, campanha.tipo, pacote=campanha.vrpacote,
        percentual=campanha.percentual_desconto, desconto=campanha.valor_desconto,
    )
    dados = {"campanha_id": campanha_id, "vrprecoprod": preco}
    if campanha.tipo == "PACOTE":
        unidades = int(campanha.qtitenspacote or 0)
        if unidades < 2 or round(preco * 100) < unidades:
            raise HTTPException(409, "O preço deste pacote não é válido.")
        dados.update(qtitenspacote=unidades, vrpacote=preco)
    if campanha.tipo == "COMPRE_GANHE":
        brinde = db.query(Produto).filter_by(
            produto_id=campanha.produto_brinde_id, organizacao_id=loja.organizacao_id, sitproduto="ATIVO",
        ).first()
        if not brinde:
            raise HTTPException(409, "O brinde desta promoção não está mais disponível.")
        dados.update(produto_brinde_id=brinde.produto_id, nome_brinde=brinde.nmproduto)
    return dados
