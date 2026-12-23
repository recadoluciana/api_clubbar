from collections.abc import Callable
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.models.beneficio_produto import (
    BeneficioProdutoCampanha as Campanha,
    BeneficioProdutoGrupo as Grupo,
    BeneficioProdutoGrupoItem as GrupoItem,
)
from app.models.cardapio import (
    Cardapio,
    CardapioItem,
    CardapioLoja,
    CardapioPrecoLoja,
    CardapioVersao,
    CardapioVersaoCategoria,
    CardapioVersaoPrecoLoja,
)
from app.models.categoria import Categoria
from app.models.loja import Loja
from app.models.produto import Produto
from app.routers.cardapios import _preco_final_item, selecionar_cardapio_publicado
from app.services.escopo_campanha import campanha_disponivel_hoje


def _campanha_vigente(agora):
    return and_(
        Campanha.situacao == "ATIVA",
        Campanha.tipo.in_(("CORTESIA", "PERCENTUAL", "VALOR", "PACOTE", "COMPRE_GANHE")),
        Campanha.dthrinicio <= agora,
        or_(Campanha.dthrfim.is_(None), Campanha.dthrfim >= agora),
    )


def _grupo_vigente(agora):
    return and_(
        Grupo.situacao == "ATIVA",
        Grupo.inicio <= agora,
        or_(Grupo.fim.is_(None), Grupo.fim >= agora),
        GrupoItem.ativo.is_(True),
        GrupoItem.preco_promocional > 0,
    )


def _desconto_vigente(agora):
    return and_(
        CardapioItem.tipodesconto.in_(("PERCENTUAL", "VALOR")),
        CardapioItem.vrdesconto > 0,
        or_(CardapioItem.dtinidesconto.is_(None), CardapioItem.dtinidesconto <= agora),
        or_(CardapioItem.dtfimdesconto.is_(None), CardapioItem.dtfimdesconto >= agora),
    )


def _lojas_candidatas(db: Session, agora: datetime):
    campanhas = db.query(Campanha.loja_id.label("loja_id")).filter(_campanha_vigente(agora))
    grupos = (
        db.query(Grupo.loja_id.label("loja_id"))
        .join(GrupoItem, GrupoItem.grupo_id == Grupo.grupo_id)
        .filter(_grupo_vigente(agora))
    )
    legados = (
        db.query(CardapioLoja.loja_id.label("loja_id"))
        .join(Cardapio, Cardapio.cardapio_id == CardapioLoja.cardapio_id)
        .join(CardapioVersao, CardapioVersao.cardapio_id == Cardapio.cardapio_id)
        .join(CardapioItem, CardapioItem.cardapioversao_id == CardapioVersao.cardapioversao_id)
        .filter(
            Cardapio.sitcardapio == "ATIVO",
            CardapioLoja.sitassociacao == "ATIVA",
            CardapioLoja.vendas_habilitadas.is_(True),
            CardapioVersao.statusversao.in_(("PUBLICADA", "PROGRAMADA")),
            func.coalesce(CardapioVersao.dtiniciovigencia, agora) <= agora,
            or_(CardapioVersao.dtfimvigencia.is_(None), CardapioVersao.dtfimvigencia >= agora),
            CardapioItem.sititem == "ATIVO",
            _desconto_vigente(agora),
        )
    )
    candidatas = campanhas.union(grupos, legados).subquery()
    return (
        db.query(Loja.loja_id, Loja.organizacao_id)
        .filter(Loja.sitloja == "ATIVA", Loja.loja_id.in_(select(candidatas.c.loja_id)))
        .order_by(Loja.nmloja, Loja.loja_id)
        .all()
    )


def _produtos_com_oferta(db, associacao, cardapio, versao, produtos_alvo, agora):
    consulta = (
        db.query(
            CardapioItem,
            Produto,
            func.coalesce(CardapioVersaoPrecoLoja.vrpreco, CardapioPrecoLoja.vrpreco, CardapioItem.vrpreco),
        )
        .join(Produto, Produto.produto_id == CardapioItem.produto_id)
        .join(CardapioVersaoCategoria, CardapioVersaoCategoria.cardapioversaocategoria_id == CardapioItem.cardapioversaocategoria_id)
        .join(Categoria, Categoria.categoria_id == CardapioVersaoCategoria.categoria_id)
        .outerjoin(
            CardapioVersaoPrecoLoja,
            and_(
                CardapioVersaoPrecoLoja.cardapioversao_id == versao.cardapioversao_id,
                CardapioVersaoPrecoLoja.cardapioloja_id == associacao.cardapioloja_id,
                CardapioVersaoPrecoLoja.produto_id == Produto.produto_id,
            ),
        )
        .outerjoin(
            CardapioPrecoLoja,
            and_(
                CardapioPrecoLoja.cardapioloja_id == associacao.cardapioloja_id,
                CardapioPrecoLoja.produto_id == Produto.produto_id,
            ),
        )
        .filter(
            CardapioItem.cardapioversao_id == versao.cardapioversao_id,
            CardapioVersaoCategoria.cardapioversao_id == versao.cardapioversao_id,
            CardapioItem.sititem == "ATIVO",
            Produto.sitproduto == "ATIVO",
            Produto.organizacao_id == cardapio.organizacao_id,
            Categoria.organizacao_id == cardapio.organizacao_id,
            or_(Produto.produto_id.in_(produtos_alvo), _desconto_vigente(agora)),
        )
        .order_by(CardapioVersaoCategoria.idordcategoria, CardapioItem.idorditem, CardapioItem.cardapioitem_id)
    )
    return {produto.produto_id: (item, produto, preco) for item, produto, preco in consulta}


def _dados_oferta(loja_id, produto, tipo_selecao, selecao_id, tipo, **detalhes):
    return {
        "loja_id": loja_id,
        "produto": {
            "produto_id": produto.produto_id,
            "nmproduto": produto.nmproduto,
            "urlfotoproduto": produto.urlfotoproduto,
        },
        "selecao": {"tipo": tipo_selecao, "id": selecao_id},
        "tipo": tipo,
        **detalhes,
    }


def _detalhes_campanha(campanha, preco):
    if campanha.tipo == "CORTESIA":
        return {}
    if preco <= 0:
        return None
    if campanha.tipo == "PERCENTUAL" and 0 < (campanha.percentual_desconto or 0) < 100:
        return {"percentual_desconto": float(campanha.percentual_desconto)}
    if campanha.tipo == "VALOR" and 0 < (campanha.valor_desconto or 0) < preco:
        return {"valor_desconto": float(campanha.valor_desconto)}
    if campanha.tipo == "PACOTE" and (campanha.qtitenspacote or 0) >= 2 and (campanha.vrpacote or 0) > 0:
        return {"qtitenspacote": campanha.qtitenspacote, "vrpacote": float(campanha.vrpacote)}
    if campanha.tipo == "COMPRE_GANHE":
        return {}
    return None


def listar_ofertas_home(
    db: Session, agora: datetime, campanha_elegivel: Callable[[Campanha], bool],
) -> dict:
    limite = 10
    promocoes = []
    cortesias = []
    lojas_com_cortesias = []
    brinde = aliased(Produto)
    for loja_id, organizacao_id in _lojas_candidatas(db, agora):
        try:
            (associacao, cardapio, versao), _ = selecionar_cardapio_publicado(db, loja_id, agora)
        except HTTPException as erro:
            if erro.status_code != 404:
                raise
            continue
        if not associacao.vendas_habilitadas:
            continue

        campanhas = (
            db.query(Campanha)
            .outerjoin(brinde, brinde.produto_id == Campanha.produto_brinde_id)
            .filter(
                Campanha.loja_id == loja_id,
                Campanha.organizacao_id == organizacao_id,
                _campanha_vigente(agora),
                or_(Campanha.cardapio_id.is_(None), Campanha.cardapio_id == cardapio.cardapio_id),
                or_(Campanha.tipo != "COMPRE_GANHE", and_(
                    brinde.organizacao_id == organizacao_id, brinde.sitproduto == "ATIVO",
                )),
            )
            .order_by(Campanha.beneficioprodutocampanha_id)
            .all()
        )
        grupos = (
            db.query(GrupoItem, Grupo.grupo_id)
            .join(Grupo, GrupoItem.grupo_id == Grupo.grupo_id)
            .filter(
                Grupo.loja_id == loja_id,
                Grupo.organizacao_id == organizacao_id,
                _grupo_vigente(agora),
                or_(Grupo.cardapio_id.is_(None), Grupo.cardapio_id == cardapio.cardapio_id),
            )
            .order_by(Grupo.grupo_id, GrupoItem.grupoitem_id)
            .all()
        ) if len(promocoes) < limite else []
        ids = {campanha.produto_id for campanha in campanhas}
        ids.update(item.produto_id for item, _ in grupos)
        produtos = _produtos_com_oferta(db, associacao, cardapio, versao, ids, agora)
        vistos = set()
        loja_tem_cortesia = False

        for campanha in campanhas:
            chave = (campanha.tipo == "CORTESIA", campanha.produto_id)
            if chave in vistos or campanha.produto_id not in produtos:
                continue
            eh_cortesia = chave[0]
            if eh_cortesia and loja_tem_cortesia and len(cortesias) >= limite:
                continue
            if not eh_cortesia and len(promocoes) >= limite:
                continue
            _, produto, preco = produtos[campanha.produto_id]
            detalhes = _detalhes_campanha(campanha, preco)
            if detalhes is None or not campanha_disponivel_hoje(campanha, agora) or not campanha_elegivel(campanha):
                continue
            vistos.add(chave)
            destino = cortesias if eh_cortesia else promocoes
            if eh_cortesia:
                loja_tem_cortesia = True
            if len(destino) < limite:
                destino.append(_dados_oferta(
                    loja_id, produto, "campanha", campanha.beneficioprodutocampanha_id, campanha.tipo, **detalhes,
                ))

        if loja_tem_cortesia:
            lojas_com_cortesias.append(loja_id)

        for item, grupo_id in grupos:
            if len(promocoes) >= limite:
                break
            chave = (False, item.produto_id)
            if chave in vistos or item.produto_id not in produtos:
                continue
            _, produto, preco = produtos[item.produto_id]
            if item.preco_promocional < preco:
                vistos.add(chave)
                promocoes.append(_dados_oferta(
                    loja_id, produto, "grupo", grupo_id, "PRECO", preco=float(item.preco_promocional),
                ))

        for item, produto, preco in produtos.values():
            if len(promocoes) >= limite:
                break
            if (False, produto.produto_id) in vistos:
                continue
            final, ativo = _preco_final_item(item, agora, preco)
            if ativo and 0 < final < preco:
                promocoes.append(_dados_oferta(
                    loja_id, produto, "produto", produto.produto_id, "PRECO", preco=float(final),
                ))

    ofertas = [
        lista[indice]
        for indice in range(max(len(promocoes), len(cortesias)))
        for lista in (promocoes, cortesias)
        if indice < len(lista)
    ]
    return {"ofertas": ofertas[:limite], "lojas_com_cortesias": lojas_com_cortesias}
