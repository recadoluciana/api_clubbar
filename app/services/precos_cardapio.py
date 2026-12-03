from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.cardapio import Cardapio, CardapioItem, CardapioLoja, CardapioPrecoLoja, CardapioVersao, CardapioVersaoPrecoLoja


def preco_item_loja(db: Session, item: CardapioItem, loja_id: int) -> Decimal:
    """Resolve o preço específico da loja, preservando o preço compartilhado."""
    preco_versao = (
        db.query(CardapioVersaoPrecoLoja.vrpreco)
        .join(CardapioLoja, CardapioLoja.cardapioloja_id == CardapioVersaoPrecoLoja.cardapioloja_id)
        .filter(CardapioVersaoPrecoLoja.cardapioversao_id == item.cardapioversao_id,
                CardapioVersaoPrecoLoja.produto_id == item.produto_id,
                CardapioLoja.loja_id == loja_id,
                CardapioLoja.sitassociacao == "ATIVA")
        .scalar()
    )
    if preco_versao is not None:
        return Decimal(str(preco_versao))
    preco = (
        db.query(CardapioPrecoLoja.vrpreco)
        .join(CardapioLoja, CardapioLoja.cardapioloja_id == CardapioPrecoLoja.cardapioloja_id)
        .join(CardapioVersao, CardapioVersao.cardapio_id == CardapioLoja.cardapio_id)
        .filter(
            CardapioVersao.cardapioversao_id == item.cardapioversao_id,
            CardapioLoja.loja_id == loja_id,
            CardapioLoja.sitassociacao == "ATIVA",
            CardapioPrecoLoja.produto_id == item.produto_id,
        )
        .scalar()
    )
    return Decimal(str(preco if preco is not None else item.vrpreco))


def atualizar_preco_nas_lojas(
    db: Session, organizacao_id: int, produto_id: int, novo_preco: Decimal
) -> int:
    """Atualiza itens das lojas da mesma organização após confirmação explícita."""
    versoes = (
        db.query(CardapioVersao.cardapioversao_id)
        .join(Cardapio, Cardapio.cardapio_id == CardapioVersao.cardapio_id)
        .filter(
            Cardapio.organizacao_id == organizacao_id,
            CardapioVersao.statusversao.in_(["RASCUNHO", "PROGRAMADA", "PUBLICADA"]),
        )
    )
    return (
        db.query(CardapioItem)
        .filter(
            CardapioItem.produto_id == produto_id,
            CardapioItem.cardapioversao_id.in_(versoes),
        )
        .update({CardapioItem.vrpreco: novo_preco}, synchronize_session=False)
    )
