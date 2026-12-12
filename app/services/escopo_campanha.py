from fastapi import HTTPException

from app.models.cardapio import CardapioItem, CardapioVersao


def validar_cardapio_da_campanha(db, campanha, cardapioitem_id):
    """Não aplica uma campanha específica em produto de outro cardápio."""
    cardapio_id = getattr(campanha, 'cardapio_id', None)
    if cardapio_id is None:
        return
    if cardapioitem_id is None:
        raise HTTPException(409, 'Esta promoção exige o produto do cardápio correspondente.')
    item = db.query(CardapioItem).join(
        CardapioVersao, CardapioVersao.cardapioversao_id == CardapioItem.cardapioversao_id,
    ).filter(
        CardapioItem.cardapioitem_id == cardapioitem_id,
        CardapioItem.produto_id == campanha.produto_id,
        CardapioVersao.cardapio_id == cardapio_id,
    ).first()
    if not item:
        raise HTTPException(409, 'Esta promoção não é válida para este cardápio.')
