from datetime import datetime
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.beneficio_produto import BeneficioProdutoGrupo, BeneficioProdutoGrupoItem
from sqlalchemy import or_
from app.models.cardapio import Cardapio, CardapioItem, CardapioLoja, CardapioVersao
from app.models.evento import Evento
from app.services.precos_cardapio import preco_item_loja
from app.utils.datetime_utils import FUSO_BRASIL


def preco_grupo(db: Session, grupoitem_id: int, item_cardapio, loja_id: int, organizacao_id: int) -> Decimal:
    """Consulta o preço na origem; o valor enviado pelo cliente nunca é usado."""
    resultado = db.query(BeneficioProdutoGrupoItem, BeneficioProdutoGrupo).join(
        BeneficioProdutoGrupo, BeneficioProdutoGrupo.grupo_id == BeneficioProdutoGrupoItem.grupo_id
    ).filter(BeneficioProdutoGrupoItem.grupoitem_id == grupoitem_id).first()
    agora = datetime.now(FUSO_BRASIL).replace(tzinfo=None)
    if not resultado:
        raise HTTPException(409, 'Esta promoção não está mais disponível.')
    item, grupo = resultado
    cardapio_id = db.query(CardapioVersao.cardapio_id).join(Cardapio, Cardapio.cardapio_id == CardapioVersao.cardapio_id).join(
        CardapioLoja, CardapioLoja.cardapio_id == Cardapio.cardapio_id).outerjoin(Evento, Evento.evento_id == Cardapio.evento_id).filter(
        CardapioVersao.cardapioversao_id == item_cardapio.cardapioversao_id,
        CardapioVersao.statusversao.in_(['PUBLICADA', 'PROGRAMADA']),
        or_(CardapioVersao.dtiniciovigencia.is_(None), CardapioVersao.dtiniciovigencia <= agora),
        or_(CardapioVersao.dtfimvigencia.is_(None), CardapioVersao.dtfimvigencia >= agora),
        Cardapio.sitcardapio == 'ATIVO', CardapioLoja.loja_id == loja_id,
        CardapioLoja.sitassociacao == 'ATIVA', CardapioLoja.vendas_habilitadas.is_(True),
        item_cardapio.sititem == 'ATIVO',
        or_(Cardapio.evento_id.is_(None), (Evento.loja_id == loja_id) & (Evento.statusevento == 'ATIVO') & (Evento.dtfimevento > agora)),
    ).scalar()
    if (cardapio_id is None or not item.ativo or item.produto_id != item_cardapio.produto_id or grupo.loja_id != loja_id
        or grupo.organizacao_id != organizacao_id or grupo.situacao != 'ATIVA'
        or grupo.inicio > agora or (grupo.fim is not None and grupo.fim < agora)
        or (grupo.cardapio_id is not None and grupo.cardapio_id != cardapio_id)):
        raise HTTPException(409, 'Esta promoção não está mais disponível.')
    normal = Decimal(str(preco_item_loja(db, item_cardapio, loja_id))).quantize(Decimal('0.01'))
    preco = Decimal(str(item.preco_promocional)).quantize(Decimal('0.01')) if item.preco_promocional is not None else normal
    if preco <= 0 or preco > normal:
        raise HTTPException(409, 'O preço desta promoção não está disponível para este cardápio.')
    return preco
