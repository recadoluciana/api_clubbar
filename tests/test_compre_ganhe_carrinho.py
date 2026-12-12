from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

import main
from app.models.beneficio_produto import BeneficioProdutoCampanha, BeneficioProdutoResgate
from app.models.cardapio import Cardapio, CardapioItem, CardapioLoja, CardapioPrecoLoja, CardapioVersao, CardapioVersaoPrecoLoja, CardapioVersaoCategoria
from app.models.carrinho import Carrinho
from app.models.itcarrinho import ItCarrinho
from app.models.itvenda import ItVenda
from app.models.produto import Produto
from app.models.reserva_compre_ganhe import ReservaCompreGanhe
from app.models.venda import Venda
from app.models.evento import Evento
from app.routers.carrinho import _adicionar_item
from app.schemas.carrinho import AddItemIn
from app.services.venda_service import adicionar_itens_produto_venda
from app.services.carrinho_service import revalidar_precos_carrinho
from app.utils.datetime_utils import FUSO_BRASIL

@compiles(BigInteger, 'sqlite')
def _bigint(_type, _compiler, **_kwargs):
    return 'INTEGER'

@pytest.mark.parametrize('brinde', [3, 4])
@pytest.mark.parametrize('preco_especifico', [None, 12])
def test_carrinho_agrupa_promocao_e_venda_gera_fichas_pareadas(brinde, preco_especifico):
    engine = create_engine('sqlite://')
    for modelo in (Evento, Produto, Cardapio, CardapioLoja, CardapioVersao, CardapioItem, CardapioPrecoLoja, CardapioVersaoPrecoLoja,
                   Carrinho, ItCarrinho, Venda, ItVenda, BeneficioProdutoCampanha, BeneficioProdutoResgate, ReservaCompreGanhe):
        modelo.__table__.create(engine)
    with Session(engine, autoflush=False) as db:
        db.add_all([
            Produto(produto_id=3, organizacao_id=1, nmproduto='Cerveja'),
            Produto(produto_id=4, organizacao_id=1, nmproduto='Chaveiro'),
            Cardapio(cardapio_id=8, organizacao_id=1, nmcardapio='Bar'),
            CardapioLoja(cardapioloja_id=11, loja_id=2, cardapio_id=8),
            CardapioVersao(cardapioversao_id=9, cardapio_id=8, nrversao=1, statusversao='PUBLICADA'),
            CardapioItem(cardapioitem_id=10, cardapioversao_id=9, cardapioversaocategoria_id=7, produto_id=3, vrpreco=10),
            BeneficioProdutoCampanha(beneficioprodutocampanha_id=1, organizacao_id=1, loja_id=2,
                produto_id=3, produto_brinde_id=brinde, nmcampanha='Promoção', tipo='COMPRE_GANHE', dthrinicio=datetime(2020, 1, 1)),
        ])
        if preco_especifico is not None:
            db.add(CardapioPrecoLoja(cardapioloja_id=11, produto_id=3, vrpreco=preco_especifico))
        db.commit()
        resultado = _adicionar_item(AddItemIn(cliente_id=5, organizacao_id=1, loja_id=2,
            produto_id=3, cardapioitem_id=10, campanha_id=1, qt=2, idtipoproduto="P"), db)
        linhas = db.query(ItCarrinho).filter_by(carrinho_id=resultado.carrinho_id).all()
        assert len(linhas) == 2
        assert all(l.produto_brinde_id == brinde and l.vrunitario == (preco_especifico or 10) for l in linhas)
        db.add(Venda(venda_id=7, organizacao_id=1, loja_id=2, cliente_id=5, tipovenda='PRODUTO', sitvenda='PENDENTE'))
        db.flush()
        adicionar_itens_produto_venda(db, venda_id=7, itens=[{
            'produto_id': 3, 'cardapioitem_id': 10, 'campanha_id': 1,
            'produto_brinde_id': brinde, 'qtitcarrinho': 2, 'vrunitario': preco_especifico or 10,
        }])
        db.flush()
        fichas = db.query(ItVenda).filter_by(venda_id=7).all()
        assert len(fichas) == 4
        grupos = {i.grupo_compre_ganhe for i in fichas}
        assert len(grupos) == 2 and None not in grupos
        for grupo in grupos:
            par = [i for i in fichas if i.grupo_compre_ganhe == grupo]
            assert sorted(float(i.vrunititvenda) for i in par) == [0, preco_especifico or 10]
            assert sorted(i.produto_id for i in par) == sorted([3, brinde])
    engine.dispose()


def test_nao_adiciona_produto_de_evento_apos_termino():
    engine = create_engine('sqlite://')
    for modelo in (Evento, Produto, Cardapio, CardapioLoja, CardapioVersao, CardapioItem, CardapioPrecoLoja, CardapioVersaoPrecoLoja,
                   Carrinho, ItCarrinho, Venda, ItVenda, BeneficioProdutoCampanha, BeneficioProdutoResgate, ReservaCompreGanhe):
        modelo.__table__.create(engine)
    with Session(engine, autoflush=False) as db:
        agora = datetime.now(FUSO_BRASIL).replace(tzinfo=None)
        evento = Evento(evento_id=20, organizacao_id=1, loja_id=2, agendamensal_id=1, eventomodelo_id=1,
            nmtituloevento='Evento', dtinicioevento=agora - timedelta(hours=1), dtfimevento=agora + timedelta(hours=1), statusevento='ATIVO')
        db.add_all([evento, Produto(produto_id=3, organizacao_id=1, nmproduto='Bebida'),
            Cardapio(cardapio_id=8, organizacao_id=1, nmcardapio='Evento', evento_id=20),
            CardapioLoja(loja_id=2, cardapio_id=8),
            CardapioVersao(cardapioversao_id=9, cardapio_id=8, nrversao=1, statusversao='PUBLICADA'),
            CardapioItem(cardapioitem_id=10, cardapioversao_id=9, cardapioversaocategoria_id=7, produto_id=3, vrpreco=10)])
        db.commit()
        pedido = AddItemIn(cliente_id=5, organizacao_id=1, loja_id=2, produto_id=3, cardapioitem_id=10, qt=1, idtipoproduto='P')
        _adicionar_item(pedido, db)
        evento.dtfimevento = agora - timedelta(seconds=1)
        db.commit()
        with pytest.raises(HTTPException) as erro:
            _adicionar_item(pedido, db)
        assert erro.value.status_code == 409
    engine.dispose()


def test_preco_normal_e_promocional_permanecem_distintos_ao_revalidar():
    engine = create_engine('sqlite://')
    for modelo in (Evento, Produto, Cardapio, CardapioLoja, CardapioVersao, CardapioVersaoCategoria,
                   CardapioItem, CardapioPrecoLoja, CardapioVersaoPrecoLoja, Carrinho, ItCarrinho,
                   Venda, ItVenda, BeneficioProdutoCampanha, BeneficioProdutoResgate, ReservaCompreGanhe):
        modelo.__table__.create(engine)
    with Session(engine, autoflush=False) as db:
        db.add_all([
            Produto(produto_id=3, organizacao_id=1, nmproduto='Xeque Mate'),
            Cardapio(cardapio_id=8, organizacao_id=1, nmcardapio='Bar'),
            CardapioLoja(cardapioloja_id=11, loja_id=2, cardapio_id=8),
            CardapioVersao(cardapioversao_id=9, cardapio_id=8, nrversao=1, statusversao='PUBLICADA'),
            CardapioVersaoCategoria(cardapioversaocategoria_id=7, cardapioversao_id=9, categoria_id=1),
            CardapioItem(cardapioitem_id=10, cardapioversao_id=9, cardapioversaocategoria_id=7,
                         produto_id=3, vrpreco=25, tipodesconto='VALOR', vrdesconto=5),
            BeneficioProdutoCampanha(beneficioprodutocampanha_id=1, organizacao_id=1, loja_id=2,
                produto_id=3, nmcampanha='Balde', tipo='PACOTE', qtitenspacote=5, vrpacote=99.50,
                dthrinicio=datetime(2020, 1, 1)),
        ])
        db.commit()
        base = dict(cliente_id=5, organizacao_id=1, loja_id=2, produto_id=3,
                    cardapioitem_id=10, qt=1, idtipoproduto='P')
        normal = _adicionar_item(AddItemIn(**base, preco_normal=True, ignorar_beneficio_automatico=True), db)
        _adicionar_item(AddItemIn(**base), db)
        _adicionar_item(AddItemIn(**base, campanha_id=1), db)
        carrinho = db.query(Carrinho).filter_by(carrinho_id=normal.carrinho_id).one()
        revalidar_precos_carrinho(db, carrinho)
        linhas = db.query(ItCarrinho).filter_by(carrinho_id=normal.carrinho_id).order_by(ItCarrinho.itcarrinho_id).all()
        assert [float(i.vrunitario) for i in linhas] == [25, 20, 99.50]
        assert [bool(i.preco_normal) for i in linhas] == [True, False, False]
        assert [i.beneficioprodutocampanha_id for i in linhas] == [None, None, 1]
    engine.dispose()
