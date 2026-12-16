from datetime import datetime, time, timedelta
from unittest.mock import patch

import pytest
from pydantic import ValidationError
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

import main
from app.models.beneficio_produto import BeneficioProdutoCampanha, BeneficioProdutoResgate, BeneficioProdutoGrupo, BeneficioProdutoGrupoItem
from app.models.loja import Loja
from app.models.carrinho import Carrinho
from app.models.venda import Venda
from app.models.itvenda import ItVenda
from app.models.pagvenda import PagVenda
from app.routers import beneficios_produtos as router
from app.services.pagamento_status_service import set_venda_como_paga
from app.services.venda_service import adicionar_itens_produto_venda
from app.utils.datetime_utils import FUSO_BRASIL

@compiles(BigInteger, 'sqlite')
def _bigint_sqlite(_type, _compiler, **_kwargs):
    return 'INTEGER'

@pytest.fixture
def db():
    engine = create_engine('sqlite://')
    for model in (Loja, BeneficioProdutoCampanha, BeneficioProdutoResgate, BeneficioProdutoGrupo, BeneficioProdutoGrupoItem, Carrinho, Venda, ItVenda, PagVenda):
        model.__table__.create(engine)
    with Session(engine, autoflush=False) as session:
        yield session
    engine.dispose()

def campanha(tipo='CORTESIA', dias=7):
    return BeneficioProdutoCampanha(beneficioprodutocampanha_id=1, organizacao_id=1,
        loja_id=1, produto_id=3, tipo=tipo, nmcampanha='Teste',
        dthrinicio=datetime(2025,1,1), situacao='ATIVA', validade_ticket_dias=dias)


def test_pagamento_preserva_limite_de_evento_ao_definir_validade_da_loja(db, monkeypatch):
    fim = datetime(2026, 12, 13, 23)
    db.add(Loja(loja_id=1, organizacao_id=1, nmloja='Loja', cpfcnpjloja='1', idvalidadeprod='S', nrdiavalidade=90))
    db.add(Venda(venda_id=7, organizacao_id=1, loja_id=1, cliente_id=2, tipovenda='PRODUTO', sitvenda='PENDENTE'))
    db.add(ItVenda(venda_id=7, tipoitem='PRODUTO', produto_id=3, vrunititvenda=10, qrtokenitvenda='evento', evento_produto_id=1, dtexpiraevento=fim))
    db.add(PagVenda(venda_id=7, dsmetodopag='PIX', vrpagvenda=10, sitpagvenda='PENDENTE'))
    db.commit()
    monkeypatch.setattr('app.services.pagamento_status_service.validar_cortesias_da_venda', lambda *args: None)
    set_venda_como_paga(db, venda_id=7, gateway='MERCADO_PAGO', finalizar_carrinho=False)
    db.flush()
    assert db.query(ItVenda).filter_by(venda_id=7).one().dtexpiraevento == fim

@pytest.mark.parametrize('dias,controle,esperado', [(7,'S',7),(7,'N',7),(None,'S',90),(None,'N',None)])
def test_validade_cortesia(db, dias, controle, esperado):
    db.add(Loja(loja_id=1, organizacao_id=1, nmloja='Loja', cpfcnpjloja='11222333000181', idvalidadeprod=controle, nrdiavalidade=90))
    db.add(campanha(dias=dias)); db.commit()
    with patch.object(router, 'exigir_cliente_autenticado'), patch.object(router, 'enviar_confirmacao_produtos_sem_bloquear'):
        venda = router.resgatar_cortesia(1, router.GiroIn(cliente_id=2), {}, db)
    data = db.query(ItVenda).filter_by(venda_id=venda['venda_id']).one().dtexpiraitvenda
    assert data == (datetime.now(FUSO_BRASIL).date() + timedelta(days=esperado) if esperado else None)

@pytest.mark.parametrize('tipo', ['PACOTE','PERCENTUAL','ROLETA'])
def test_validade_produtos_pagos_e_produto_normal(db, monkeypatch, tipo):
    db.add(Loja(loja_id=1, organizacao_id=1, nmloja='Loja', cpfcnpjloja='11222333000181', idvalidadeprod='S', nrdiavalidade=90))
    db.add(campanha(tipo)); db.add(Venda(venda_id=7, organizacao_id=1, loja_id=1, cliente_id=2, tipovenda='PRODUTO', sitvenda='PENDENTE'))
    db.add(PagVenda(venda_id=7, dsmetodopag='PIX', vrpagvenda=10, sitpagvenda='PENDENTE'))
    if tipo == 'ROLETA':
        db.add(BeneficioProdutoResgate(beneficioprodutoresgate_id=11, campanha_id=1, cliente_id=2, produto_id=3, percentual_desconto=0, situacao='DISPONIVEL'))
    for n in range(3):
        db.add(ItVenda(venda_id=7, tipoitem='PRODUTO', produto_id=3, vrunititvenda=3, qrtokenitvenda=str(n),
            beneficioprodutocampanha_id=1 if n < 2 and tipo != 'ROLETA' else None,
            beneficioprodutoresgate_id=11 if n == 0 and tipo == 'ROLETA' else None))
    db.commit()
    monkeypatch.setattr('app.services.pagamento_status_service.validar_cortesias_da_venda', lambda *args: None)
    set_venda_como_paga(db, venda_id=7, finalizar_carrinho=False)
    db.commit(); db.expire_all()
    itens = db.query(ItVenda).order_by(ItVenda.itvenda_id).all()
    hoje = datetime.now(FUSO_BRASIL).date()
    assert itens[0].dtexpiraitvenda == hoje + timedelta(days=7)
    assert itens[1].dtexpiraitvenda == hoje + timedelta(days=7 if tipo != 'ROLETA' else 90)
    assert itens[2].dtexpiraitvenda == hoje + timedelta(days=90)
    db.get(BeneficioProdutoCampanha, 1).validade_ticket_dias = 3; db.commit()
    set_venda_como_paga(db, venda_id=7, finalizar_carrinho=False)
    assert itens[0].dtexpiraitvenda == hoje + timedelta(days=7)

def test_validacao_dias():
    dados = dict(organizacao_id=1, loja_id=1, produto_id=1, tipo='CORTESIA', nmcampanha='Teste', dthrinicio=datetime(2026,1,1))
    assert router.CampanhaIn(**dados).validade_ticket_dias is None
    with pytest.raises(ValidationError):
        router.CampanhaIn(**dados, validade_ticket_dias=0)


@pytest.mark.parametrize('dias,controle,esperado', [(14, 'S', 14), (14, 'N', 14), (None, 'S', 90), (None, 'N', None)])
def test_validade_grupo_nao_altera_regra_da_loja(db, monkeypatch, dias, controle, esperado):
    db.add(Loja(loja_id=1, organizacao_id=1, nmloja='Loja', cpfcnpjloja='1', idvalidadeprod=controle, nrdiavalidade=90))
    db.add(BeneficioProdutoGrupo(grupo_id=1, organizacao_id=1, loja_id=1, nome='Grupo', inicio=datetime(2025, 1, 1), validade_ticket_dias=dias))
    db.add(BeneficioProdutoGrupoItem(grupoitem_id=1, grupo_id=1, produto_id=3))
    db.add(Venda(venda_id=7, organizacao_id=1, loja_id=1, cliente_id=2, tipovenda='PRODUTO', sitvenda='PENDENTE'))
    db.add(PagVenda(venda_id=7, dsmetodopag='PIX', vrpagvenda=20, sitpagvenda='PENDENTE'))
    for numero, grupo in enumerate((1, None)):
        db.add(ItVenda(venda_id=7, tipoitem='PRODUTO', produto_id=3, vrunititvenda=10, qrtokenitvenda=str(numero), grupoitem_id=grupo))
    db.commit()
    monkeypatch.setattr('app.services.pagamento_status_service.validar_cortesias_da_venda', lambda *args: None)
    set_venda_como_paga(db, venda_id=7, finalizar_carrinho=False)
    db.commit()
    itens = db.query(ItVenda).order_by(ItVenda.itvenda_id).all()
    hoje = datetime.now(FUSO_BRASIL).date()
    assert itens[0].dtexpiraitvenda == (hoje + timedelta(days=esperado) if esperado else None)
    assert itens[1].dtexpiraitvenda == (hoje + timedelta(days=90) if controle == 'S' else None)
    assert db.get(Loja, 1).nrdiavalidade == 90


def test_ficha_guarda_horario_da_promocao_no_momento_da_compra(db):
    promocao = campanha('PERCENTUAL')
    promocao.percentual_desconto = 10
    promocao.consumo_inicio = time(17)
    promocao.consumo_fim = time(20)
    promocao.consumo_dias = '4'
    db.add(promocao)
    db.add(Venda(venda_id=7, organizacao_id=1, loja_id=1, cliente_id=2,
                 tipovenda='PRODUTO', sitvenda='PENDENTE'))
    db.commit()
    adicionar_itens_produto_venda(db, venda_id=7, itens=[{
        'produto_id': 3, 'campanha_id': 1, 'qt': 1, 'vrunitario': 19.90,
    }])
    db.commit()
    ficha = db.query(ItVenda).one()
    promocao.consumo_inicio = time(18)
    promocao.consumo_dias = '5'
    db.commit()
    assert ficha.consumo_inicio == time(17)
    assert ficha.consumo_fim == time(20)
    assert ficha.consumo_dias == '4'


def test_cortesia_guarda_horario_da_campanha(db):
    db.add(Loja(loja_id=1, organizacao_id=1, nmloja='Loja', cpfcnpjloja='11222333000181'))
    promocao = campanha()
    promocao.consumo_inicio = time(17)
    promocao.consumo_fim = time(20)
    promocao.consumo_dias = '4'
    db.add(promocao)
    db.commit()
    with patch.object(router, 'exigir_cliente_autenticado'), patch.object(router, 'enviar_confirmacao_produtos_sem_bloquear'):
        resultado = router.resgatar_cortesia(1, router.GiroIn(cliente_id=2), {}, db)
    ficha = db.query(ItVenda).filter_by(venda_id=resultado['venda_id']).one()
    assert (ficha.consumo_inicio, ficha.consumo_fim) == (time(17), time(20))
    assert ficha.consumo_dias == '4'
