from datetime import datetime
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

import main
from app.models.beneficio_produto import BeneficioProdutoCampanha, BeneficioProdutoResgate
from app.models.loja import Loja
from app.models.produto import Produto
from app.models.reserva_compre_ganhe import ReservaCompreGanhe
from app.models.venda import Venda
from app.models.itvenda import ItVenda
from app.models.cardapio import Cardapio, CardapioLoja, CardapioVersao, CardapioItem
from app.services.escopo_campanha import validar_cardapio_da_campanha
from app.routers import beneficios_produtos as router

@compiles(BigInteger, 'sqlite')
def _sqlite_bigint(_type, _compiler, **_kwargs):
    return 'INTEGER'

@pytest.fixture
def db():
    engine = create_engine('sqlite://')
    for model in (Loja, Produto, Cardapio, CardapioLoja, CardapioVersao, CardapioItem, BeneficioProdutoCampanha, BeneficioProdutoResgate, ReservaCompreGanhe):
        model.__table__.create(engine)
    with Session(engine) as session:
        session.add(Loja(loja_id=1, organizacao_id=1, nmloja='Loja', cpfcnpjloja='11222333000181'))
        session.add_all([
            Produto(produto_id=1, organizacao_id=1, nmproduto='Heineken', sitproduto='ATIVO'),
            Produto(produto_id=2, organizacao_id=1, nmproduto='Chaveiro', sitproduto='ATIVO'),
            Produto(produto_id=3, organizacao_id=2, nmproduto='Outra organização', sitproduto='ATIVO'),
            Produto(produto_id=4, organizacao_id=1, nmproduto='Inativo', sitproduto='INATIVO'),
        ])
        session.commit()
        yield session
    engine.dispose()

def dados(**mudancas):
    return dict(organizacao_id=1, loja_id=1, produto_id=1, tipo='COMPRE_GANHE',
                nmcampanha='Compre e ganhe', dthrinicio=datetime(2025,1,1),
                **mudancas)


def test_gerencial_separa_compras_concluidas_e_reservas(db):
    with patch.object(router, 'validar_mutacao_loja'):
        criada = router.criar_campanha(
            router.CampanhaIn(**dados(produto_brinde_id=1, qtlimite=5)), {}, db,
        )
        campanha_id = criada['campanha_id']
        db.add_all([
            ReservaCompreGanhe(campanha_id=campanha_id, carrinho_id=1, referencia='paga', quantidade=2, situacao='CONSUMIDA'),
            ReservaCompreGanhe(campanha_id=campanha_id, carrinho_id=2, referencia='pendente', quantidade=1, situacao='RESERVADA'),
            ReservaCompreGanhe(campanha_id=campanha_id, carrinho_id=3, referencia='liberada', quantidade=1, situacao='LIBERADA'),
        ])
        db.commit()
        campanha = router.listar_campanhas(1, 1, {}, db)[0]
        assert campanha['utilizacoes_confirmadas'] == 2
        assert campanha['utilizacoes_pendentes'] == 1
        assert campanha['restantes'] == 2


def test_gerencial_cortesia_separa_resgates_de_sorteio_pendente(db):
    campanha = BeneficioProdutoCampanha(
        organizacao_id=1, loja_id=1, produto_id=1, tipo='CORTESIA',
        nmcampanha='Cortesia', dthrinicio=datetime(2025, 1, 1), qtlimite=5,
        situacao='ATIVA',
    )
    db.add(campanha)
    db.flush()
    db.add_all([
        BeneficioProdutoResgate(campanha_id=campanha.beneficioprodutocampanha_id, cliente_id=1, produto_id=1, percentual_desconto=100, situacao='DISPONIVEL'),
        BeneficioProdutoResgate(campanha_id=campanha.beneficioprodutocampanha_id, cliente_id=2, produto_id=1, percentual_desconto=100, situacao='USADO'),
        BeneficioProdutoResgate(campanha_id=campanha.beneficioprodutocampanha_id, cliente_id=3, produto_id=1, percentual_desconto=100, situacao='SORTEADO'),
    ])
    db.commit()
    with patch.object(router, 'validar_mutacao_loja'):
        resultado = router.listar_campanhas(1, 1, {}, db)[0]
    assert resultado['utilizacoes_confirmadas'] == 2
    assert resultado['utilizacoes_pendentes'] == 1
    assert resultado['restantes'] == 2


@pytest.mark.parametrize('tipo,unidades', [('PERCENTUAL', 1), ('PACOTE', 2)])
def test_gerencial_conta_vendas_pagas_separadas_de_pendentes(db, tipo, unidades):
    Venda.__table__.create(db.get_bind())
    ItVenda.__table__.create(db.get_bind())
    campanha = BeneficioProdutoCampanha(
        organizacao_id=1, loja_id=1, produto_id=1, tipo=tipo, nmcampanha='Promoção',
        dthrinicio=datetime(2025, 1, 1), qtlimite=5, qtitenspacote=unidades,
        situacao='ATIVA',
    )
    db.add(campanha)
    db.flush()
    for numero, situacao in enumerate(('PAGA', 'PENDENTE', 'CANCELADA'), start=1):
        venda = Venda(organizacao_id=1, loja_id=1, tipovenda='PRODUTO', sitvenda=situacao)
        db.add(venda)
        db.flush()
        for unidade in range(unidades):
            db.add(ItVenda(venda_id=venda.venda_id, tipoitem='PRODUTO', produto_id=1,
                           beneficioprodutocampanha_id=campanha.beneficioprodutocampanha_id,
                           vrunititvenda=10, sititvenda='ATIVO', qrtokenitvenda=f'{numero}-{unidade}'))
    db.commit()
    with patch.object(router, 'validar_mutacao_loja'):
        resultado = router.listar_campanhas(1, 1, {}, db)[0]
    assert resultado['utilizacoes_confirmadas'] == 1
    assert resultado['utilizacoes_pendentes'] == 1
    assert resultado['restantes'] == 3

@pytest.mark.parametrize('brinde_id', [1, 2])
def test_criar_listar_editar_e_exibir_oferta(db, brinde_id):
    with patch.object(router, 'validar_mutacao_loja'):
        criada = router.criar_campanha(router.CampanhaIn(**dados(produto_brinde_id=brinde_id)), {}, db)
        assert criada['produto_brinde_id'] == brinde_id
        campanha_id = criada['campanha_id']
        listado = router.listar_campanhas(1, 1, {}, db)
        assert listado[0]['nmproduto_brinde'] == ('Heineken' if brinde_id == 1 else 'Chaveiro')
        ofertas = router.ofertas_ativas(1, None, None, db)
        assert ofertas[0]["produto_brinde_id"] == brinde_id
        assert ofertas[0]["nmproduto_brinde"] == ("Heineken" if brinde_id == 1 else "Chaveiro")
        atualizada = router.editar_campanha(campanha_id, router.CampanhaIn(**dados(produto_brinde_id=2)), {}, db)
        assert atualizada['produto_brinde_id'] == 2


def test_dias_persistem_na_campanha_e_na_oferta(db):
    with patch.object(router, 'validar_mutacao_loja'):
        criada = router.criar_campanha(router.CampanhaIn(**dados(produto_brinde_id=1, consumo_dias=[4])), {}, db)
        campanha_id = criada['campanha_id']
        assert criada['consumo_dias'] == [4]
        assert router.ofertas_ativas(1, None, None, db)[0]['consumo_dias'] == [4]
        antiga = router.editar_campanha(campanha_id, router.CampanhaIn(**dados(produto_brinde_id=1)), {}, db)
        assert antiga['consumo_dias'] == [4]
        alterada = router.editar_campanha(campanha_id, router.CampanhaIn(**dados(produto_brinde_id=1, consumo_dias=None)), {}, db)
        assert alterada['consumo_dias'] is None


def test_campanha_limitada_a_um_cardapio_e_validada_no_carrinho(db):
    for menu in (10, 11):
        db.add(Cardapio(cardapio_id=menu, organizacao_id=1, nmcardapio=f'Menu {menu}'))
        db.add(CardapioLoja(cardapioloja_id=menu, cardapio_id=menu, loja_id=1, sitassociacao='ATIVA'))
        db.add(CardapioVersao(cardapioversao_id=menu, cardapio_id=menu, nrversao=1, statusversao='PUBLICADA'))
        db.add(CardapioItem(cardapioitem_id=menu, cardapioversao_id=menu,
                            cardapioversaocategoria_id=menu, produto_id=1, vrpreco=28, sititem='ATIVO'))
    db.commit()
    with patch.object(router, 'validar_mutacao_loja'):
        criada = router.criar_campanha(router.CampanhaIn(**dados(produto_brinde_id=1, cardapio_id=10)), {}, db)
        assert criada['cardapio_id'] == 10
        assert len(router.ofertas_ativas(1, None, None, db, 10)) == 1
        assert router.ofertas_ativas(1, None, None, db, 11) == []
        assert router.ofertas_ativas(1, None, None, db) == []
        campanha = db.get(BeneficioProdutoCampanha, criada['campanha_id'])
        validar_cardapio_da_campanha(db, campanha, 10)
        with pytest.raises(HTTPException):
            validar_cardapio_da_campanha(db, campanha, 11)
        com_outro = router.criar_campanha(router.CampanhaIn(**dados(produto_brinde_id=1, cardapio_id=11)), {}, db)
        assert com_outro['cardapio_id'] == 11
        with pytest.raises(HTTPException):
            router.criar_campanha(router.CampanhaIn(**dados(produto_brinde_id=1)), {}, db)

@pytest.mark.parametrize('brinde_id', [3, 4, 999])
def test_brinde_de_outra_organizacao_inativo_ou_inexistente(db, brinde_id):
    with patch.object(router, 'validar_mutacao_loja'):
        with pytest.raises(HTTPException) as erro:
            router.criar_campanha(router.CampanhaIn(**dados(produto_brinde_id=brinde_id)), {}, db)
    assert erro.value.status_code == 404

def test_brinde_obrigatorio_e_nao_aplica_a_outros_tipos():
    with pytest.raises(ValidationError):
        router.CampanhaIn(**dados())
    outros = dict(organizacao_id=1, loja_id=1, produto_id=1, tipo='CORTESIA',
                  nmcampanha='Cortesia', dthrinicio=datetime(2025,1,1), produto_brinde_id=2)
    assert router.CampanhaIn(**outros).produto_brinde_id is None

def test_nao_edita_campanha_em_outra_loja(db):
    with patch.object(router, 'validar_mutacao_loja'):
        criada = router.criar_campanha(router.CampanhaIn(**dados(produto_brinde_id=1)), {}, db)
        outra = dict(organizacao_id=2, loja_id=2, produto_id=1, tipo='COMPRE_GANHE',
                     nmcampanha='Teste', dthrinicio=datetime(2025,1,1), produto_brinde_id=1)
        with pytest.raises(HTTPException) as erro:
            router.editar_campanha(criada['campanha_id'], router.CampanhaIn(**outra), {}, db)
        assert erro.value.status_code == 404


def test_ativacao_manual_preserva_datas_e_controla_cardapio(db):
    with patch.object(router, 'validar_mutacao_loja'):
        criada = router.criar_campanha(router.CampanhaIn(**dados(produto_brinde_id=2)), {}, db)
        campanha_id = criada['campanha_id']
        antes = db.get(BeneficioProdutoCampanha, campanha_id)
        datas = (antes.dthrinicio, antes.dthrfim)
        assert len(router.ofertas_ativas(1, None, None, db)) == 1
        router.alterar_situacao_campanha(campanha_id, router.SituacaoCampanhaIn(situacao='INATIVA'), {}, db)
        assert router.ofertas_ativas(1, None, None, db) == []
        assert router.listar_campanhas(1, 1, {}, db) == []
        assert router.listar_campanhas(1, 1, {}, db, True)[0]['situacao'] == 'INATIVA'
        router.alterar_situacao_campanha(campanha_id, router.SituacaoCampanhaIn(situacao='ATIVA'), {}, db)
        assert len(router.ofertas_ativas(1, None, None, db)) == 1
        assert (antes.dthrinicio, antes.dthrfim) == datas


def test_reativacao_respeita_conflitos_de_campanha(db):
    with patch.object(router, 'validar_mutacao_loja'):
        primeira = router.criar_campanha(router.CampanhaIn(**dados(produto_brinde_id=2)), {}, db)
        router.alterar_situacao_campanha(primeira['campanha_id'], router.SituacaoCampanhaIn(situacao='INATIVA'), {}, db)
        router.criar_campanha(router.CampanhaIn(**dados(produto_brinde_id=2)), {}, db)
        with pytest.raises(HTTPException):
            router.alterar_situacao_campanha(primeira['campanha_id'], router.SituacaoCampanhaIn(situacao='ATIVA'), {}, db)
        assert db.get(BeneficioProdutoCampanha, primeira['campanha_id']).situacao == 'INATIVA'
