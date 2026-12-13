from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.models.beneficio_produto import BeneficioProdutoGrupo, BeneficioProdutoGrupoItem
from app.models.produto import Produto
from app.routers.beneficios_produtos import GrupoIn, criar_grupo, editar_grupo, grupos_ativos
from app.models.cardapio import Cardapio, CardapioLoja, CardapioVersao, CardapioVersaoCategoria, CardapioItem, CardapioPrecoLoja, CardapioVersaoPrecoLoja
from app.models.carrinho import Carrinho
from app.models.itcarrinho import ItCarrinho
from app.models.itvenda import ItVenda
from app.models.venda import Venda
from app.models.evento import Evento
from app.models.beneficio_produto import BeneficioProdutoCampanha, BeneficioProdutoResgate
from app.models.reserva_compre_ganhe import ReservaCompreGanhe
from app.models.checkout_asaas import CheckoutAsaas
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.routers.carrinho import _adicionar_item, revisar_precos, obter_itens_carrinho
from app.routers.pagamentos import _recalcular_itens_carrinho, _exigir_revisao_precos_campanha
from app.schemas.carrinho import AddItemIn
from app.schemas.revisao_precos import RevisarPrecosIn
from app.services.carrinho_service import revalidar_precos_carrinho
from app.services.venda_service import adicionar_itens_produto_venda
from app.utils.datetime_utils import FUSO_BRASIL
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from tests.test_preco_produto_por_loja import cenario


def test_revisao_de_preco_persiste_ate_confirmacao_e_rejeita_valor_antigo():
    engine = create_engine('sqlite://')
    for modelo in (Evento, Produto, Cardapio, CardapioLoja, CardapioVersao, CardapioVersaoCategoria,
                   CardapioItem, CardapioPrecoLoja, CardapioVersaoPrecoLoja, BeneficioProdutoGrupo,
                   BeneficioProdutoGrupoItem, Carrinho, ItCarrinho, Venda, ItVenda,
                   BeneficioProdutoCampanha, BeneficioProdutoResgate, ReservaCompreGanhe,
                   CheckoutAsaas, CheckoutMercadoPago):
        modelo.__table__.create(engine)
    agora = datetime.now(FUSO_BRASIL).replace(tzinfo=None)
    with Session(engine, autoflush=False) as db:
        db.add_all([
            Produto(produto_id=3, organizacao_id=1, nmproduto='Pastel'),
            Cardapio(cardapio_id=8, organizacao_id=1, nmcardapio='Bar'),
            CardapioLoja(cardapioloja_id=11, loja_id=2, cardapio_id=8),
            CardapioVersao(cardapioversao_id=9, cardapio_id=8, nrversao=1, statusversao='PUBLICADA'),
            CardapioVersaoCategoria(cardapioversaocategoria_id=7, cardapioversao_id=9, categoria_id=1),
            CardapioItem(cardapioitem_id=10, cardapioversao_id=9, cardapioversaocategoria_id=7, produto_id=3, vrpreco=33),
            BeneficioProdutoGrupo(grupo_id=5, organizacao_id=1, loja_id=2, cardapio_id=8, nome='Mini', inicio=agora-timedelta(hours=1)),
            BeneficioProdutoGrupoItem(grupoitem_id=6, grupo_id=5, produto_id=3),
        ])
        db.commit()
        result = _adicionar_item(AddItemIn(cliente_id=5, organizacao_id=1, loja_id=2,
            idtipoproduto='P', produto_id=3, cardapioitem_id=10, grupoitem_id=6), db)
        item = db.query(ItCarrinho).filter_by(carrinho_id=result.carrinho_id).one()
        db.get(CardapioItem, 10).vrpreco = 34
        db.flush()
        cart = db.get(Carrinho, result.carrinho_id)
        primeira = revalidar_precos_carrinho(db, cart)
        db.commit()  # consulta de fundo não consome o aviso
        usuario = {'role': 'cliente', 'sub': '5'}
        resposta = obter_itens_carrinho(None, 5, 1, 2, db, usuario)
        outra = resposta['precos_atualizados']
        assert primeira == outra
        assert resposta['total'] == 34
        assert outra[0]['preco_anterior'] == 33 and outra[0]['preco_atual'] == 34
        with pytest.raises(HTTPException) as nao_autorizado:
            revisar_precos(result.carrinho_id, RevisarPrecosIn(cliente_id=5,
                itens=[{'itcarrinho_id': item.itcarrinho_id, 'preco_atual': 34}]),
                db, {'role': 'cliente', 'sub': '6'})
        assert nao_autorizado.value.status_code == 403
        with pytest.raises(HTTPException) as pendente:
            _exigir_revisao_precos_campanha({'precos_atualizados': outra})
        assert pendente.value.status_code == 409
        # O valor apresentado fica obsoleto antes da confirmação.
        db.get(CardapioItem, 10).vrpreco = 35
        db.flush()
        with pytest.raises(HTTPException) as mudou:
            revisar_precos(result.carrinho_id, RevisarPrecosIn(cliente_id=5,
                itens=[{'itcarrinho_id': item.itcarrinho_id, 'preco_atual': 34}]), db, usuario)
        assert mudou.value.status_code == 409
        atual = revalidar_precos_carrinho(db, cart)
        assert atual[0]['preco_anterior'] == 33 and atual[0]['preco_atual'] == 35
        assert revisar_precos(result.carrinho_id, RevisarPrecosIn(cliente_id=5,
            itens=[{'itcarrinho_id': item.itcarrinho_id, 'preco_atual': 35}]), db, usuario) == {'revisado': True}
        assert revalidar_precos_carrinho(db, cart) == []
        _adicionar_item(AddItemIn(cliente_id=5, organizacao_id=1, loja_id=2,
            idtipoproduto='P', produto_id=3, cardapioitem_id=10, preco_normal=True), db)
        db.get(CardapioItem, 10).vrpreco = 36
        db.flush()
        alteracoes = revalidar_precos_carrinho(db, cart)
        assert {x['origem'] for x in alteracoes} == {'cardapio', 'campanha_grupo'}
        assert len(alteracoes) == 2
        with pytest.raises(HTTPException):
            _exigir_revisao_precos_campanha({'precos_atualizados': alteracoes})
    engine.dispose()


def test_grupo_cria_edita_e_filtra_periodo_e_cardapio(cenario, monkeypatch):
    db = cenario
    BeneficioProdutoGrupo.__table__.create(db.get_bind())
    BeneficioProdutoGrupoItem.__table__.create(db.get_bind())
    db.add(Produto(produto_id=4, organizacao_id=1, nmproduto='Suco', vrprecopadrao=7))
    db.commit()
    usuario = {'role': 'usuario', 'dscargo': 'SUPERADMIN', 'organizacao_id': 1}
    agora = datetime(2026, 12, 15, 12)
    monkeypatch.setattr('app.routers.beneficios_produtos._agora', lambda: agora)
    imagem = '/uploads/campanhas/1/' + 'a' * 32 + '.jpg'
    entrada = GrupoIn(organizacao_id=1, loja_id=1, cardapio_id=10, nome='Mini porções', inicio=agora, urlimagem=imagem,
        fim=agora + timedelta(hours=4), itens=[{'produto_id': 3}, {'produto_id': 4, 'preco_promocional': '6.00'}])
    resultado = criar_grupo(entrada, usuario, db)
    assert len(resultado['itens']) == 2
    assert resultado['urlimagem'] == imagem
    assert grupos_ativos(1, 10, db)[0]['nome'] == 'Mini porções'
    assert grupos_ativos(1, 20, db) == []
    entrada.itens = [entrada.itens[1]]
    atualizado = editar_grupo(resultado['grupo_id'], entrada, usuario, db)
    assert [i['produto_id'] for i in atualizado['itens']] == [4]
    assert Decimal(str(atualizado['itens'][0]['preco_promocional'])) == Decimal('6.00')
    monkeypatch.setattr('app.routers.beneficios_produtos._agora', lambda: agora + timedelta(hours=5))
    assert grupos_ativos(1, 10, db) == []


def test_grupo_nao_aceita_produto_de_outra_empresa(cenario):
    db = cenario
    BeneficioProdutoGrupo.__table__.create(db.get_bind())
    BeneficioProdutoGrupoItem.__table__.create(db.get_bind())
    db.add(Produto(produto_id=4, organizacao_id=2, nmproduto='Outra empresa', vrprecopadrao=7))
    db.commit()
    dados = GrupoIn(organizacao_id=1, loja_id=1, nome='Promoção', inicio=datetime(2026, 1, 1), itens=[{'produto_id': 4}])
    with pytest.raises(HTTPException) as erro:
        criar_grupo(dados, {'role': 'usuario', 'dscargo': 'SUPERADMIN', 'organizacao_id': 1}, db)
    assert erro.value.status_code == 422


def test_preco_de_grupo_no_carrinho_pagamento_e_expiracao():
    engine = create_engine('sqlite://')
    for modelo in (Evento, Produto, Cardapio, CardapioLoja, CardapioVersao, CardapioVersaoCategoria, CardapioItem,
                   CardapioPrecoLoja, CardapioVersaoPrecoLoja, BeneficioProdutoGrupo, BeneficioProdutoGrupoItem,
                   Carrinho, ItCarrinho, Venda, ItVenda, BeneficioProdutoCampanha, BeneficioProdutoResgate, ReservaCompreGanhe, CheckoutAsaas, CheckoutMercadoPago):
        modelo.__table__.create(engine)
    agora = datetime.now(FUSO_BRASIL).replace(tzinfo=None)
    with Session(engine, autoflush=False) as db:
        db.add_all([Produto(produto_id=3, organizacao_id=1, nmproduto='Pastel'),
            Produto(produto_id=4, organizacao_id=1, nmproduto='Coxinha'),
            Cardapio(cardapio_id=8, organizacao_id=1, nmcardapio='Bar'),
            CardapioLoja(cardapioloja_id=11, loja_id=2, cardapio_id=8),
            CardapioVersao(cardapioversao_id=9, cardapio_id=8, nrversao=1, statusversao='PUBLICADA'),
            CardapioVersaoCategoria(cardapioversaocategoria_id=7, cardapioversao_id=9, categoria_id=1),
            CardapioItem(cardapioitem_id=10, cardapioversao_id=9, cardapioversaocategoria_id=7, produto_id=3, vrpreco=33),
            CardapioItem(cardapioitem_id=11, cardapioversao_id=9, cardapioversaocategoria_id=7, produto_id=4, vrpreco=22),
            BeneficioProdutoGrupo(grupo_id=5, organizacao_id=1, loja_id=2, cardapio_id=8, nome='Mini', inicio=agora-timedelta(hours=1), fim=agora+timedelta(hours=1)),
            BeneficioProdutoGrupoItem(grupoitem_id=6, grupo_id=5, produto_id=3, preco_promocional=25),
            BeneficioProdutoGrupoItem(grupoitem_id=7, grupo_id=5, produto_id=4)])
        db.commit()
        base = dict(cliente_id=5, organizacao_id=1, loja_id=2, idtipoproduto='P')
        campanha_valor = BeneficioProdutoCampanha(beneficioprodutocampanha_id=12,
            organizacao_id=1, loja_id=2, produto_id=3, cardapio_id=8, tipo='VALOR',
            nmcampanha='Cinco reais de desconto', valor_desconto=5,
            dthrinicio=agora-timedelta(hours=1), situacao='ATIVA')
        db.add(campanha_valor)
        item_original = db.get(CardapioItem, 10)
        item_original.tipodesconto = 'VALOR'
        item_original.vrdesconto = 3
        db.flush()
        _adicionar_item(AddItemIn(**base, produto_id=3, cardapioitem_id=10, campanha_id=12), db)
        promocao = db.query(ItCarrinho).filter_by(beneficioprodutocampanha_id=12).one()
        assert promocao.vrunitario == Decimal('28.00')
        assert promocao.vrpreco_original == Decimal('33.00')
        db.delete(promocao)
        item_original.tipodesconto = 'NENHUM'
        item_original.vrdesconto = 0
        db.flush()
        resp = _adicionar_item(AddItemIn(**base, produto_id=3, cardapioitem_id=10, grupoitem_id=6), db)
        _adicionar_item(AddItemIn(**base, produto_id=4, cardapioitem_id=11, grupoitem_id=7), db)
        normal = _adicionar_item(AddItemIn(**base, produto_id=3, cardapioitem_id=10, preco_normal=True), db)
        linhas = db.query(ItCarrinho).filter_by(carrinho_id=resp.carrinho_id).order_by(ItCarrinho.itcarrinho_id).all()
        assert [float(x.vrunitario) for x in linhas] == [25, 22, 33]
        with pytest.raises(HTTPException):
            _adicionar_item(AddItemIn(**base, produto_id=3, cardapioitem_id=10, grupoitem_id=7), db)
        itens, total = _recalcular_itens_carrinho(db, [dict(produto_id=3, cardapioitem_id=10, grupoitem_id=6, vrprecoprod=25, qtitcarrinho=1)], 2, 1)
        assert total == 25 and itens[0]['grupoitem_id'] == 6
        with pytest.raises(HTTPException):
            _recalcular_itens_carrinho(db, [dict(produto_id=3, cardapioitem_id=10, grupoitem_id=6, vrprecoprod=1, qtitcarrinho=1)], 2, 1)
        db.add(Venda(venda_id=20, organizacao_id=1, loja_id=2, cliente_id=5, tipovenda='PRODUTO', sitvenda='PENDENTE'))
        db.flush()
        adicionar_itens_produto_venda(db, venda_id=20, itens=itens)
        db.flush()
        assert db.query(ItVenda).filter_by(venda_id=20).one().grupoitem_id == 6
        checkout = CheckoutMercadoPago(carrinho_id=normal.carrinho_id, cliente_id=5, loja_id=2,
            preference_id='pref', external_reference='ref', status='PENDING', valor=80)
        db.add(checkout)
        db.get(BeneficioProdutoGrupo, 5).situacao = 'INATIVA'
        db.flush()
        assert revalidar_precos_carrinho(db, db.get(Carrinho, normal.carrinho_id)) == []
        assert linhas[0].vrunitario == Decimal('25.00') and linhas[0].grupoitem_id == 6
        with pytest.raises(HTTPException):
            _adicionar_item(AddItemIn(**base, produto_id=3, cardapioitem_id=10), db)
        congelados, _ = _recalcular_itens_carrinho(db, [dict(produto_id=3, cardapioitem_id=10,
            grupoitem_id=6, vrprecoprod=25, qtitcarrinho=1)], 2, 1, validar_grupo=False)
        assert congelados[0]['vrunitario'] == 25
        checkout.status = 'CANCELLED'
        db.flush()
        alteracoes = revalidar_precos_carrinho(db, db.get(Carrinho, normal.carrinho_id))
        assert linhas[0].vrunitario == Decimal('33.00') and linhas[0].grupoitem_id is None
        assert linhas[1].vrunitario == Decimal('22.00') and linhas[1].grupoitem_id is None
        assert any(x['preco_atual'] == 33 for x in alteracoes)
        with pytest.raises(HTTPException):
            _exigir_revisao_precos_campanha({'precos_atualizados': alteracoes})
    engine.dispose()
