from app.models.cardapio import Cardapio, CardapioItem, CardapioVersao
from app.models.evento import Evento
from datetime import datetime
from fastapi import HTTPException
from app.utils.datetime_utils import FUSO_BRASIL


def evento_do_item(db, cardapioitem_id):
    """Registra na ficha o término que foi informado ao cliente na compra."""
    if cardapioitem_id is None:
        return (None, None)
    resultado = (db.query(Evento.evento_id, Evento.dtfimevento)
        .join(Cardapio, Cardapio.evento_id == Evento.evento_id)
        .join(CardapioVersao, CardapioVersao.cardapio_id == Cardapio.cardapio_id)
        .join(CardapioItem, CardapioItem.cardapioversao_id == CardapioVersao.cardapioversao_id)
        .filter(CardapioItem.cardapioitem_id == cardapioitem_id).first())
    return (resultado[0], resultado[1]) if resultado else (None, None)


def validar_itens_evento_para_compra(db, itens):
    agora = datetime.now(FUSO_BRASIL).replace(tzinfo=None)
    for item in itens:
        evento_id, fim = evento_do_item(db, item.get('cardapioitem_id'))
        if evento_id is not None and (fim is None or fim <= agora):
            raise HTTPException(409, 'O evento terminou. Remova seus produtos da compra antes de continuar.')
