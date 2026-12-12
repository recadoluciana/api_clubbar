from fastapi import HTTPException
from datetime import datetime
from app.utils.datetime_utils import FUSO_BRASIL

from app.models.cardapio import CardapioItem, CardapioVersao


def campanha_disponivel_hoje(campanha, agora=None):
    if not getattr(campanha, 'exibir_apenas_dias_consumo', False):
        return True
    dias = {int(d) for d in (getattr(campanha, 'consumo_dias', None) or '').split(',') if d.isdigit()}
    return (agora or datetime.now(FUSO_BRASIL)).isoweekday() in dias


def validar_cardapio_da_campanha(db, campanha, cardapioitem_id):
    """Não aplica uma campanha específica em produto de outro cardápio."""
    if not campanha_disponivel_hoje(campanha):
        raise HTTPException(409, 'Esta promoção não está disponível para compra hoje.')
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
