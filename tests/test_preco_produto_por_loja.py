from decimal import Decimal
from datetime import datetime, timedelta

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
from app.models.evento import Evento
from app.models.beneficio_produto import BeneficioProdutoCampanha
from app.routers import beneficios_produtos
from app.routers.cardapios import ConteudoVersaoIn, DadosProdutoIn, VinculoEventoIn, _conteudo, _versao_possui_alteracoes, alterar_dados_produto, cardapio_publicado, listar_cardapios_do_produto, salvar_conteudo, nova_versao, vincular_evento_cardapio
from app.services.precos_cardapio import preco_item_loja
from app.routers.produtos import _itens_cardapio_em_exibicao


@compiles(BigInteger, 'sqlite')
def _bigint(_type, _compiler, **_kwargs):
    return 'INTEGER'


@pytest.fixture
def cenario():
    engine = create_engine('sqlite://')
    for modelo in (Evento, Produto, Loja, Cardapio, CardapioLoja, CardapioVersao, CardapioProgramacao, Categoria, CardapioVersaoCategoria, CardapioItem, CardapioPrecoLoja, CardapioVersaoPrecoLoja):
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


def test_cardapio_evento_separado_e_indisponivel_ao_terminar(cenario, monkeypatch):
    agora = datetime(2026, 12, 13, 13)
    monkeypatch.setattr('app.routers.cardapios._agora_brasilia', lambda: agora)
    evento = Evento(evento_id=9, organizacao_id=1, loja_id=1, agendamensal_id=1,
        eventomodelo_id=1, nmtituloevento='Niver', dtinicioevento=agora + timedelta(hours=1),
        dtfimevento=agora + timedelta(hours=4), statusevento='ATIVO')
    cenario.add_all([evento, Cardapio(cardapio_id=50, organizacao_id=1, evento_id=9, nmcardapio='Evento', tipocardapio='ESPECIAL'),
        CardapioLoja(cardapioloja_id=51, cardapio_id=50, loja_id=1),
        CardapioVersao(cardapioversao_id=52, cardapio_id=50, nrversao=1, statusversao='PUBLICADA'),
        CardapioVersaoCategoria(cardapioversaocategoria_id=53, cardapioversao_id=52, categoria_id=1),
        CardapioItem(cardapioitem_id=54, cardapioversao_id=52, cardapioversaocategoria_id=53, produto_id=3, vrpreco=5)])
    cenario.commit()
    assert cardapio_publicado(1, cenario)['cardapio_id'] == 10
    assert cardapio_publicado(1, cenario, evento_id=9)['cardapio_id'] == 50
    normal = cenario.query(CardapioLoja).filter_by(cardapioloja_id=11).one()
    normal.sitassociacao = 'INATIVA'
    cenario.flush()
    legado = cardapio_publicado(1, cenario)
    assert legado['cardapio_id'] == 50
    assert legado['evento_fim'] == agora + timedelta(hours=4)
    normal.sitassociacao = 'ATIVA'
    cenario.flush()
    assert _itens_cardapio_em_exibicao(cenario, 1, agora)[3].cardapioitem_id == 30
    assert _itens_cardapio_em_exibicao(cenario, 1, agora, evento_id=9)[3].cardapioitem_id == 54
    assert not _itens_cardapio_em_exibicao(cenario, 1, agora + timedelta(hours=4), evento_id=9)
    BeneficioProdutoCampanha.__table__.create(cenario.get_bind())
    cenario.add(BeneficioProdutoCampanha(beneficioprodutocampanha_id=99, organizacao_id=1,
        loja_id=1, produto_id=3, tipo='CORTESIA', nmcampanha='Cortesia',
        dthrinicio=agora - timedelta(days=1), situacao='ATIVA'))
    cenario.commit()
    monkeypatch.setattr(beneficios_produtos, '_agora', lambda: agora + timedelta(hours=4))
    monkeypatch.setattr(beneficios_produtos, 'exigir_cliente_autenticado', lambda *args: None)
    with pytest.raises(HTTPException) as resgate:
        beneficios_produtos.resgatar_cortesia(99, beneficios_produtos.GiroIn(cliente_id=2, cardapioitem_id=54), {}, cenario)
    assert resgate.value.status_code == 409
    monkeypatch.setattr('app.routers.cardapios._agora_brasilia', lambda: agora + timedelta(hours=4))
    with pytest.raises(HTTPException) as erro:
        cardapio_publicado(1, cenario, evento_id=9)
    assert erro.value.status_code == 404
    assert cardapio_publicado(1, cenario)['cardapio_id'] == 10


def test_vinculo_de_evento_respeita_loja_e_termino(cenario):
    agora = datetime(2026, 12, 12, 12)
    cenario.add(Evento(evento_id=9, organizacao_id=1, loja_id=1, agendamensal_id=1,
        eventomodelo_id=1, nmtituloevento='Niver', dtinicioevento=agora, dtfimevento=agora + timedelta(hours=1), statusevento='ATIVO'))
    cenario.commit()
    usuario = {'role': 'usuario', 'dscargo': 'SUPERADMIN', 'organizacao_id': 1}
    with pytest.raises(HTTPException) as erro:
        vincular_evento_cardapio(10, VinculoEventoIn(evento_id=9), usuario, cenario)
    assert erro.value.status_code == 409
    assert cenario.get(Cardapio, 10).evento_id is None


def test_cardapio_compartilhado_informa_validade_das_fichas_por_loja(cenario):
    cenario.get(Loja, 1).nrdiavalidade = 30
    cenario.get(Loja, 2).idvalidadeprod = 'N'
    cenario.commit()
    assert cardapio_publicado(1, cenario)['validade_padrao_fichas_dias'] == 30
    assert cardapio_publicado(2, cenario)['validade_padrao_fichas_dias'] == 0


def test_disponibilidade_consulta_apenas_itens_ativos(cenario, monkeypatch):
    def nao_carregar_conteudo(*args, **kwargs):
        pytest.fail('A consulta rápida não deve carregar o cardápio completo')

    monkeypatch.setattr('app.routers.cardapios._conteudo', nao_carregar_conteudo)
    assert cardapio_publicado(1, cenario, somente_disponibilidade=True) == {'disponivel': True, 'vendas_habilitadas': True}
    cenario.get(CardapioLoja, 11).vendas_habilitadas = False
    cenario.flush()
    assert cardapio_publicado(1, cenario, somente_disponibilidade=True) == {'disponivel': True, 'vendas_habilitadas': False}
    produto = cenario.query(Produto).filter_by(produto_id=3).one()
    produto.sitproduto = 'INATIVO'
    cenario.commit()
    assert cardapio_publicado(1, cenario, somente_disponibilidade=True)['disponivel'] is False
    produto.sitproduto = 'ATIVO'
    cenario.query(CardapioItem).filter_by(cardapioitem_id=30).one().sititem = 'INATIVO'
    cenario.commit()
    assert cardapio_publicado(1, cenario, somente_disponibilidade=True)['disponivel'] is False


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

def test_vitrine_home_consulta_so_lojas_com_ofertas(cenario, monkeypatch):
    from fastapi import Response
    from sqlalchemy import event
    from app.models.beneficio_produto import BeneficioProdutoGrupo, BeneficioProdutoGrupoItem, BeneficioProdutoResgate

    bd = cenario.get_bind()
    for modelo in (BeneficioProdutoCampanha, BeneficioProdutoGrupo, BeneficioProdutoGrupoItem, BeneficioProdutoResgate):
        modelo.__table__.create(bd)
    agora = datetime(2026, 12, 23, 12)
    monkeypatch.setattr(beneficios_produtos, "_agora", lambda: agora)

    def campanha(id, loja, tipo, **dados):
        return BeneficioProdutoCampanha(
            beneficioprodutocampanha_id=id, organizacao_id=1, loja_id=loja,
            produto_id=3, tipo=tipo, nmcampanha=tipo,
            dthrinicio=agora - timedelta(days=1), **dados,
        )

    cenario.add_all([
        CardapioPrecoLoja(cardapioprecoloja_id=1, cardapioloja_id=11, produto_id=3, vrpreco=7),
        CardapioVersaoPrecoLoja(id=1, cardapioversao_id=20, cardapioloja_id=11, produto_id=3, vrpreco=9),
        campanha(101, 1, "VALOR", valor_desconto=8),
        campanha(102, 1, "CORTESIA", cardapio_id=10),
        campanha(103, 2, "PERCENTUAL", percentual_desconto=25, dthrfim=agora - timedelta(hours=1)),
        campanha(104, 2, "CORTESIA", qtlimite=0),
        BeneficioProdutoResgate(
            beneficioprodutoresgate_id=1, campanha_id=102, cliente_id=77, produto_id=3,
            venda_id=99, situacao="USADO",
        ),
        BeneficioProdutoGrupo(grupo_id=1, organizacao_id=1, loja_id=2, cardapio_id=10, nome="Grupo", inicio=agora),
        BeneficioProdutoGrupoItem(grupoitem_id=1, grupo_id=1, produto_id=3, preco_promocional=4),
    ])
    cenario.commit()

    def contar_consultas():
        consultas = []

        def registrar(_conn, _cursor, statement, _params, _context, _executemany):
            consultas.append(statement)

        event.listen(bd, "before_cursor_execute", registrar)
        try:
            resposta = Response()
            resultado = beneficios_produtos.ofertas_home(resposta, None, None, cenario)
            assert resposta.headers["cache-control"] == "private, no-store"
        finally:
            event.remove(bd, "before_cursor_execute", registrar)
        return resultado, len(consultas)

    resultado, consultas = contar_consultas()
    assert [oferta["selecao"] for oferta in resultado["ofertas"]] == [
        {"tipo": "campanha", "id": 101},
        {"tipo": "campanha", "id": 102},
        {"tipo": "grupo", "id": 1},
    ]
    assert resultado["lojas_com_cortesias"] == [1]
    assert resultado["ofertas"][0]["valor_desconto"] == 8

    cenario.add_all([
        Loja(loja_id=i, organizacao_id=1, nmloja=f"Sem oferta {i}", cpfcnpjloja=str(i))
        for i in range(10, 40)
    ])
    cenario.commit()
    assert contar_consultas() == (resultado, consultas)

    logado = beneficios_produtos.ofertas_home(
        Response(), 77, {"sub": "77", "role": "cliente"}, cenario,
    )
    assert logado["lojas_com_cortesias"] == []
    assert all(oferta["tipo"] != "CORTESIA" for oferta in logado["ofertas"])

    with pytest.raises(HTTPException) as erro:
        beneficios_produtos.ofertas_home(
            Response(), 77, {"sub": "78", "role": "cliente"}, cenario,
        )
    assert erro.value.status_code == 403

    cenario.query(BeneficioProdutoGrupo).update({"situacao": "INATIVA"})
    cenario.query(CardapioItem).update({"tipodesconto": "PERCENTUAL", "vrdesconto": 20})
    cenario.query(CardapioLoja).filter_by(loja_id=1).update({"vendas_habilitadas": False})
    cenario.commit()
    atualizado, _ = contar_consultas()
    assert atualizado["lojas_com_cortesias"] == []
    assert len(atualizado["ofertas"]) == 1
    assert atualizado["ofertas"][0]["selecao"] == {"tipo": "produto", "id": 3}
    assert atualizado["ofertas"][0]["preco"] == 4
