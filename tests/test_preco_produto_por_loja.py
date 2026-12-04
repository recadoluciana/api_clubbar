from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import BigInteger, create_engine, text
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

import main  # Registra os modelos relacionados às chaves estrangeiras.
from app.models.cardapio import Cardapio, CardapioItem, CardapioLoja, CardapioPrecoLoja, CardapioProgramacao, CardapioVersao, CardapioVersaoCategoria, CardapioVersaoPrecoLoja
from app.models.categoria import Categoria
from app.models.loja import Loja
from app.models.produto import Produto
from app.routers.cardapios import ConteudoVersaoIn, DadosProdutoIn, _conteudo, _versao_possui_alteracoes, alterar_dados_produto, cardapio_publicado, listar_cardapios_do_produto, salvar_conteudo, nova_versao
from app.services.precos_cardapio import preco_item_loja


@compiles(BigInteger, 'sqlite')
def _bigint(_type, _compiler, **_kwargs):
    return 'INTEGER'


@pytest.fixture
def cenario():
    engine = create_engine('sqlite://')
    for modelo in (Produto, Loja, Cardapio, CardapioLoja, CardapioVersao, CardapioProgramacao, Categoria, CardapioVersaoCategoria, CardapioItem, CardapioPrecoLoja, CardapioVersaoPrecoLoja):
        modelo.__table__.create(engine)
    with Session(engine, autoflush=False) as db:
        db.add_all([
            Produto(produto_id=3, organizacao_id=1, nmproduto='Água', vrprecopadrao=5),
            Loja(loja_id=1, organizacao_id=1, nmloja='Loja A', cpfcnpjloja='1'),
            Loja(loja_id=2, organizacao_id=1, nmloja='Loja B', cpfcnpjloja='2'),
            Cardapio(cardapio_id=10, organizacao_id=1, nmcardapio='Compartilhado'),
            CardapioLoja(cardapioloja_id=11, cardapio_id=10, loja_id=1),
            CardapioLoja(cardapioloja_id=12, cardapio_id=10, loja_id=2),
            CardapioVersao(cardapioversao_id=20, cardapio_id=10, nrversao=1, statusversao='PUBLICADA'),
            Categoria(categoria_id=1, organizacao_id=1, nmcategoria='Bebidas'),
            CardapioVersaoCategoria(cardapioversaocategoria_id=1, cardapioversao_id=20, categoria_id=1),
            CardapioItem(cardapioitem_id=30, cardapioversao_id=20, cardapioversaocategoria_id=1, produto_id=3, vrpreco=5),
        ])
        db.commit()
        yield db
    engine.dispose()


def _dados(ids):
    return DadosProdutoIn(nmproduto='Água', vrprecopadrao=7, sitproduto='ATIVO', cardapioloja_ids=ids)


def test_disponibilidade_consulta_apenas_itens_ativos(cenario, monkeypatch):
    def nao_carregar_conteudo(*args, **kwargs):
        pytest.fail('A consulta rápida não deve carregar o cardápio completo')

    monkeypatch.setattr('app.routers.cardapios._conteudo', nao_carregar_conteudo)
    assert cardapio_publicado(1, cenario, somente_disponibilidade=True) == {'disponivel': True}
    produto = cenario.query(Produto).filter_by(produto_id=3).one()
    produto.sitproduto = 'INATIVO'
    cenario.commit()
    assert cardapio_publicado(1, cenario, somente_disponibilidade=True) == {'disponivel': False}
    produto.sitproduto = 'ATIVO'
    cenario.query(CardapioItem).filter_by(cardapioitem_id=30).one().sititem = 'INATIVO'
    cenario.commit()
    assert cardapio_publicado(1, cenario, somente_disponibilidade=True) == {'disponivel': False}


def test_selecao_de_uma_loja_nao_altera_o_cardapio_compartilhado(cenario):
    db = cenario
    usuario = {'role': 'usuario', 'dscargo': 'SUPERADMIN', 'organizacao_id': 1}
    opcoes = listar_cardapios_do_produto(1, 3, usuario, db)
    assert {x['cardapioloja_id'] for x in opcoes} == {11, 12}
    alterar_dados_produto(1, 3, _dados([11]), usuario, db)
    item = db.query(CardapioItem).filter_by(cardapioitem_id=30).one()
    assert item.vrpreco == Decimal('5.00')
    assert preco_item_loja(db, item, 1) == Decimal('7.00')
    assert preco_item_loja(db, item, 2) == Decimal('5.00')
    versao = db.query(CardapioVersao).filter_by(cardapioversao_id=20).one()
    cardapio = db.query(Cardapio).filter_by(cardapio_id=10).one()
    assert _conteudo(db, versao, cardapio, loja_id=1)['categorias'][0]['itens'][0]['vrprecofinal'] == 7.0
    assert _conteudo(db, versao, cardapio, loja_id=2)['categorias'][0]['itens'][0]['vrprecofinal'] == 5.0
    assert db.query(Produto).filter_by(produto_id=3).one().vrprecopadrao == Decimal('7.00')


def test_loja_fora_do_escopo_nao_salva_nem_altera_preco(cenario):
    db = cenario
    usuario = {'role': 'usuario', 'dscargo': 'MANAGER', 'organizacao_id': 1, 'loja_id': 1}
    with pytest.raises(HTTPException) as erro:
        alterar_dados_produto(1, 3, _dados([12]), usuario, db)
    assert erro.value.status_code == 403
    db.rollback()
    assert db.query(Produto).filter_by(produto_id=3).one().vrprecopadrao == Decimal('5.00')
    assert db.query(CardapioPrecoLoja).count() == 0


def test_somente_preco_padrao_preserva_as_lojas(cenario):
    db = cenario
    usuario = {'role': 'usuario', 'dscargo': 'SUPERADMIN', 'organizacao_id': 1}
    alterar_dados_produto(1, 3, _dados([]), usuario, db)
    item = db.query(CardapioItem).filter_by(cardapioitem_id=30).one()
    assert db.query(Produto).filter_by(produto_id=3).one().vrprecopadrao == Decimal('7.00')
    assert preco_item_loja(db, item, 1) == Decimal('5.00')
    assert preco_item_loja(db, item, 2) == Decimal('5.00')


def test_preco_novo_incompativel_com_desconto_nao_salva(cenario):
    db = cenario
    usuario = {'role': 'usuario', 'dscargo': 'SUPERADMIN', 'organizacao_id': 1}
    item = db.query(CardapioItem).filter_by(cardapioitem_id=30).one()
    item.tipodesconto = 'VALOR'
    item.vrdesconto = 8
    db.commit()
    with pytest.raises(HTTPException, match='desconto fixo'):
        alterar_dados_produto(1, 3, _dados([11]), usuario, db)
    db.rollback()
    assert db.query(Produto).filter_by(produto_id=3).one().vrprecopadrao == Decimal('5.00')
    assert db.query(CardapioPrecoLoja).count() == 0


def test_desconto_fixo_nao_pode_superar_preco_especifico_da_loja(cenario):
    db = cenario
    usuario = {'role': 'usuario', 'dscargo': 'SUPERADMIN', 'organizacao_id': 1}
    db.add(CardapioPrecoLoja(cardapioloja_id=11, produto_id=3, vrpreco=4))
    versao = db.query(CardapioVersao).filter_by(cardapioversao_id=20).one()
    versao.statusversao = 'RASCUNHO'
    db.commit()
    dados = ConteudoVersaoIn(categorias=[{'categoria_id': 1, 'itens': [
        {'produto_id': 3, 'vrpreco': 10, 'tipodesconto': 'VALOR', 'vrdesconto': 5},
    ]}])
    with pytest.raises(HTTPException, match='desconto fixo'):
        salvar_conteudo(20, dados, usuario, db)
    assert db.query(CardapioItem).filter_by(cardapioitem_id=30).one().vrpreco == Decimal('5.00')


def test_alterar_preco_em_duas_categorias_preserva_publicado_e_outra_loja(cenario):
    db = cenario
    usuario = {'role': 'usuario', 'dscargo': 'SUPERADMIN', 'organizacao_id': 1}
    db.add_all([
        CardapioPrecoLoja(cardapioloja_id=11, produto_id=3, vrpreco=7),
        Categoria(categoria_id=2, organizacao_id=1, nmcategoria='Outros'),
        CardapioVersaoCategoria(cardapioversaocategoria_id=2, cardapioversao_id=20, categoria_id=2, idordcategoria=2),
        CardapioItem(cardapioitem_id=31, cardapioversao_id=20, cardapioversaocategoria_id=2, produto_id=3, vrpreco=5),
    ])
    db.commit()
    db.execute(text('PRAGMA foreign_keys=ON'))
    rascunho = nova_versao(10, usuario, db)
    versao = rascunho['cardapioversao_id']
    dados = ConteudoVersaoIn(loja_id=1, precos_loja={3: Decimal('9')}, categorias=[
        {'categoria_id': 1, 'idordcategoria': 1, 'itens': [{'produto_id': 3, 'vrpreco': 5}]},
        {'categoria_id': 2, 'idordcategoria': 2, 'itens': [{'produto_id': 3, 'vrpreco': 5}]},
    ])
    salvar_conteudo(versao, dados, usuario, db)
    itens = db.query(CardapioItem).filter_by(cardapioversao_id=versao).all()
    assert [preco_item_loja(db, item, 1) for item in itens] == [Decimal('9.00')] * 2
    assert [preco_item_loja(db, item, 2) for item in itens] == [Decimal('5.00')] * 2
    assert preco_item_loja(db, db.query(CardapioItem).filter_by(cardapioitem_id=30).one(), 1) == Decimal('7.00')
    assert _versao_possui_alteracoes(db, db.query(CardapioVersao).filter_by(cardapioversao_id=versao).one())
    proxima = nova_versao(10, usuario, db)
    novo_item = db.query(CardapioItem).filter_by(cardapioversao_id=proxima['cardapioversao_id']).first()
    assert preco_item_loja(db, novo_item, 1) == Decimal('9.00')
    alterar_dados_produto(1, 3, _dados([11]), usuario, db)
    assert preco_item_loja(db, novo_item, 1) == Decimal('7.00')
    assert preco_item_loja(db, novo_item, 2) == Decimal('5.00')


def test_preco_da_loja_rejeita_desconto_maior(cenario):
    db = cenario
    usuario = {'role': 'usuario', 'dscargo': 'SUPERADMIN', 'organizacao_id': 1}
    db.query(CardapioVersao).filter_by(cardapioversao_id=20).one().statusversao = 'RASCUNHO'
    db.commit()
    dados = ConteudoVersaoIn(loja_id=1, precos_loja={3: Decimal('3')}, categorias=[
        {'categoria_id': 1, 'itens': [{'produto_id': 3, 'vrpreco': 10, 'tipodesconto': 'VALOR', 'vrdesconto': 4}]},
    ])
    with pytest.raises(HTTPException, match='desconto fixo'):
        salvar_conteudo(20, dados, usuario, db)
    assert db.query(CardapioVersaoPrecoLoja).count() == 0
