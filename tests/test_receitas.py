from decimal import Decimal

import pytest
from fastapi import HTTPException
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import BigInteger, Boolean, Numeric, create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.models.organizacao import Organizacao
from app.models.produto import Produto
from app.models.receita import Receita, ReceitaIngrediente
from app.models.unidade_medida import UnidadeMedida
from app.models.itcarrinho import ItCarrinho
from app.models.itvenda import ItVenda
from app.models.cardapio import CardapioItem
from app.routers.receitas import IngredienteIn, ReceitaIn, adicionar_ingrediente, alterar, alterar_ingrediente, excluir, ingredientes, listar, criar
from app.routers.cardapios import ProdutoOrganizacaoIn, criar_produto_organizacao, alterar_produto_organizacao
from app.routers import receitas
from app.routers import unidades_medida
from app.routers import produtos
from app.core.security import get_usuario_logado
from app.database import get_db


@pytest.fixture
def db():
    engine = create_engine('sqlite:///:memory:', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    with engine.begin() as conn:
        for model in (Organizacao, Produto, Receita, ReceitaIngrediente, UnidadeMedida, ItCarrinho, ItVenda, CardapioItem):
            colunas = []
            for col in model.__table__.columns:
                if col.primary_key and model is not UnidadeMedida:
                    colunas.append(f'{col.name} INTEGER PRIMARY KEY AUTOINCREMENT')
                elif col.primary_key:
                    colunas.append(f'{col.name} TEXT PRIMARY KEY')
                elif isinstance(col.type, (BigInteger, Boolean)):
                    colunas.append(f'{col.name} INTEGER')
                elif isinstance(col.type, Numeric):
                    colunas.append(f'{col.name} NUMERIC')
                else:
                    colunas.append(f'{col.name} TEXT')
            conn.execute(text(f'CREATE TABLE {model.__tablename__} ({", ".join(colunas)})'))
        conn.execute(text("INSERT INTO organizacao (organizacao_id, nmorganizacao) VALUES (1, 'Um'), (2, 'Dois')"))
        conn.execute(text("INSERT INTO produto (produto_id, organizacao_id, nmproduto, produto_venda) VALUES (1, 1, 'Farinha', 1), (2, 2, 'Outro', 1)"))
        conn.execute(text("INSERT INTO unidade_medida (codigo, nome, grandeza) VALUES ('kg', 'Quilograma', 'Massa'), ('un', 'Unidade', 'Contagem')"))
        conn.execute(text("INSERT INTO receita (receita_id, organizacao_id, pai_id, nome, tipo) VALUES (1, 1, NULL, 'Massas', 'GRUPO'), (2, 1, 1, 'Massa', 'RECEITA'), (3, 1, 1, 'Molho', 'RECEITA'), (4, 2, NULL, 'Privada', 'RECEITA')"))
    with Session(engine) as sessao:
        yield sessao
    engine.dispose()


AUTH = {'role': 'usuario', 'dscargo': 'SUPERADMIN', 'organizacao_id': 1}


def test_arvore_profunda_e_isolamento(db):
    grupo = criar(1, ReceitaIn(nome='Nível 2', tipo='GRUPO', pai_id=1), AUTH, db)
    receita = criar(1, ReceitaIn(nome='Nível 3', tipo='RECEITA', pai_id=grupo['receita_id']), AUTH, db)
    assert receita['pai_id'] == grupo['receita_id']
    assert all(item['nome'] != 'Privada' for item in listar(1, AUTH, db))
    with pytest.raises(HTTPException) as erro:
        criar(1, ReceitaIn(nome='Inválido', tipo='GRUPO', pai_id=4), AUTH, db)
    assert erro.value.status_code == 404
    with pytest.raises(HTTPException):
        alterar(1, 1, ReceitaIn(nome='Massas', tipo='GRUPO', pai_id=grupo['receita_id']), AUTH, db)


def test_ingredientes_produtos_subreceitas_e_ciclos(db):
    produto = IngredienteIn(produto_id=1, quantidade=Decimal('0.5'), unidade='kg')
    adicionar_ingrediente(1, 2, produto, AUTH, db)
    criado = adicionar_ingrediente(1, 2, IngredienteIn(subreceita_id=3, quantidade=1, unidade='porção'), AUTH, db)
    alterar_ingrediente(1, 2, criado['ingrediente_id'], IngredienteIn(subreceita_id=3, quantidade=Decimal('2.5'), unidade='kg'), AUTH, db)
    itens = ingredientes(1, 2, AUTH, db)
    assert any(i['nome'] == 'Molho' and Decimal(i['quantidade']) == Decimal('2.5') and i['unidade'] == 'kg' for i in itens)
    with pytest.raises(HTTPException):
        excluir(1, 3, AUTH, db)
    with pytest.raises(HTTPException, match='ciclos'):
        adicionar_ingrediente(1, 3, IngredienteIn(subreceita_id=2, quantidade=1, unidade='un'), AUTH, db)
    with pytest.raises(HTTPException):
        adicionar_ingrediente(1, 2, IngredienteIn(produto_id=2, quantidade=1, unidade='un'), AUTH, db)
    with pytest.raises(HTTPException):
        adicionar_ingrediente(1, 2, IngredienteIn(subreceita_id=4, quantidade=1, unidade='un'), AUTH, db)


def test_quantidade_unidade_e_tipo_sao_obrigatorios():
    for valores in [dict(produto_id=1, quantidade=0, unidade='g'), dict(produto_id=1, quantidade=1, unidade=' '), dict(produto_id=1, subreceita_id=2, quantidade=1, unidade='g')]:
        with pytest.raises(ValueError):
            IngredienteIn(**valores)
    with pytest.raises(ValueError):
        IngredienteIn(produto_id=1, quantidade=Decimal('0.0001'), unidade='kg')
    assert IngredienteIn(produto_id=1, quantidade=Decimal('0.2000'), unidade='kg').quantidade == Decimal('0.2')


def test_ingrediente_sem_venda_pode_ter_preco_zero():
    produto = ProdutoOrganizacaoIn(nmproduto='Farinha', vrprecopadrao=0, produto_venda=False)
    assert produto.produto_venda is False
    with pytest.raises(ValueError):
        ProdutoOrganizacaoIn(nmproduto='Bebida', vrprecopadrao=0, produto_venda=True)


def test_api_recusa_acesso_a_outra_organizacao(db):
    app = FastAPI()
    app.include_router(receitas.router)
    app.dependency_overrides[get_usuario_logado] = lambda: AUTH
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        assert client.get('/organizacoes/2/receitas').status_code == 403
        assert client.get('/organizacoes/1/receitas').status_code == 200


def test_detalhes_receita_sao_persistidos_e_preservados_ao_renomear(db):
    dados = receitas.DetalhesReceitaIn(modo_preparo='  Cozinhe e sirva.  ', fotos=['/uploads/produtos/produto_foto.jpg'])
    atualizado = receitas.alterar_detalhes(1, 2, dados, AUTH, db)
    assert atualizado['modo_preparo'] == 'Cozinhe e sirva.'
    assert atualizado['fotos'] == ['/uploads/produtos/produto_foto.jpg']
    renomeada = alterar(1, 2, ReceitaIn(nome='Massa nova', tipo='RECEITA', pai_id=1), AUTH, db)
    assert renomeada['fotos'] == atualizado['fotos']
    assert renomeada['modo_preparo'] == atualizado['modo_preparo']
    with pytest.raises(HTTPException):
        receitas.alterar_detalhes(1, 4, dados, AUTH, db)
    with pytest.raises(ValueError):
        receitas.DetalhesReceitaIn(fotos=['https://outro-site.com/foto.jpg'])


def test_materia_prima_e_unidade_preservada_por_edicao_antiga(db):
    produto = criar_produto_organizacao(1, ProdutoOrganizacaoIn(nmproduto='Cebola', vrprecopadrao='12.50', produto_venda=False, unidade_medida='kg'), AUTH, db)
    assert produto['produto_venda'] is False
    assert produto['unidade_medida'] == 'kg'
    atualizado = alterar_produto_organizacao(1, produto['produto_id'], ProdutoOrganizacaoIn(nmproduto='Cebola', vrprecopadrao='13', produto_venda=False), AUTH, db)
    assert atualizado['unidade_medida'] == 'kg'
    with pytest.raises(HTTPException):
        criar_produto_organizacao(1, ProdutoOrganizacaoIn(nmproduto='Alho', vrprecopadrao='1', produto_venda=False, unidade_medida='desconhecida'), AUTH, db)
    with pytest.raises(HTTPException):
        alterar_produto_organizacao(1, produto['produto_id'], ProdutoOrganizacaoIn(nmproduto='Cebola', vrprecopadrao='13', unidade_medida='desconhecida'), AUTH, db)


def test_unidade_antiga_desconhecida_pode_ser_preservada(db):
    db.execute(text("UPDATE produto SET produto_venda = 0, unidade_medida = 'medida antiga' WHERE produto_id = 1"))
    db.commit()
    atual = alterar_produto_organizacao(1, 1, ProdutoOrganizacaoIn(nmproduto='Farinha', vrprecopadrao=1, produto_venda=False, unidade_medida='medida antiga'), AUTH, db)
    assert atual['unidade_medida'] == 'medida antiga'


def test_catalogo_unidades_compartilhado_e_autenticado(db):
    app = FastAPI()
    app.include_router(unidades_medida.router)
    app.dependency_overrides[get_usuario_logado] = lambda: AUTH
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        resposta = client.get('/unidades-medida')
        assert resposta.status_code == 200
        assert {item['codigo'] for item in resposta.json()} == {'kg', 'un'}


def test_exclusao_de_materia_prima_respeita_receitas_e_organizacao(db):
    db.execute(text("UPDATE produto SET produto_venda = 0 WHERE produto_id = 1"))
    db.commit()
    assert produtos.receitas_da_materia_prima(1, 1, db, AUTH) == []
    adicionar_ingrediente(1, 2, IngredienteIn(produto_id=1, quantidade=1, unidade='kg'), AUTH, db)
    assert produtos.receitas_da_materia_prima(1, 1, db, AUTH) == [{'receita_id': 2, 'nome': 'Massa'}]
    with pytest.raises(HTTPException) as erro:
        produtos.excluir_produto(1, db, AUTH)
    assert erro.value.status_code == 409
    assert db.query(Produto).filter_by(produto_id=1).first() is not None
    with pytest.raises(HTTPException) as erro:
        produtos.receitas_da_materia_prima(2, 1, db, AUTH)
    assert erro.value.status_code == 403
    db.query(ReceitaIngrediente).filter_by(produto_id=1).delete()
    db.commit()
    produtos.excluir_produto(1, db, AUTH)
    assert db.query(Produto).filter_by(produto_id=1).first() is None
