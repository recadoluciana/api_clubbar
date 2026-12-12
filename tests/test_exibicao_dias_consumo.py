from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.services.escopo_campanha import campanha_disponivel_hoje, validar_cardapio_da_campanha
from app.routers.beneficios_produtos import CampanhaIn
from app.routers import beneficios_produtos as router
from app.models.beneficio_produto import BeneficioProdutoCampanha
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session


@compiles(BigInteger, 'sqlite')
def _sqlite_bigint(_type, _compiler, **_kwargs):
    return 'INTEGER'


@pytest.mark.parametrize('momento,esperado', [
    (datetime(2026, 12, 9, 23, 59), False),
    (datetime(2026, 12, 10, 0, 0), True),
    (datetime(2026, 12, 10, 12, 0), True),
    (datetime(2026, 12, 10, 23, 59), True),
    (datetime(2026, 12, 11, 0, 0), False),
])
def test_exibicao_por_dia_inteiro(momento, esperado):
    campanha = SimpleNamespace(exibir_apenas_dias_consumo=True, consumo_dias='4')
    assert campanha_disponivel_hoje(campanha, momento) is esperado


def test_campanha_sem_restricao_preserva_comportamento():
    campanha = SimpleNamespace(exibir_apenas_dias_consumo=False, consumo_dias='4')
    assert campanha_disponivel_hoje(campanha, datetime(2026, 12, 11))


def test_carrinho_bloqueia_outros_dias(monkeypatch):
    monkeypatch.setattr('app.services.escopo_campanha.campanha_disponivel_hoje', lambda _: False)
    with pytest.raises(HTTPException, match='não está disponível para compra hoje'):
        validar_cardapio_da_campanha(None, SimpleNamespace(), None)


def test_restricao_exige_dias():
    with pytest.raises(ValueError, match='Selecione os dias'):
        CampanhaIn(organizacao_id=1, loja_id=1, produto_id=1, tipo='CORTESIA',
                   nmcampanha='Teste', dthrinicio=datetime(2026, 1, 1),
                   exibir_apenas_dias_consumo=True)


def test_api_esconde_so_campanha_configurada_fora_do_dia():
    engine = create_engine('sqlite://')
    BeneficioProdutoCampanha.__table__.create(engine)
    with Session(engine) as db:
        comum = dict(organizacao_id=1, loja_id=1, produto_id=2, tipo='PERCENTUAL',
                     nmcampanha='Teste', dthrinicio=datetime(2026, 1, 1),
                     percentual_desconto=10, consumo_dias='4')
        db.add_all([BeneficioProdutoCampanha(**comum, exibir_apenas_dias_consumo=True),
                    BeneficioProdutoCampanha(**comum, exibir_apenas_dias_consumo=False)])
        db.commit()
        with patch.object(router, '_total_unidades_promocionais', return_value=0):
            with patch.object(router, '_agora', return_value=datetime(2026, 12, 11, 12)):
                ofertas = router.ofertas_ativas(1, cliente_id=None, usuario=None, db=db, cardapio_id=None)
                assert len(ofertas) == 1 and not ofertas[0]['exibir_apenas_dias_consumo']
            with patch.object(router, '_agora', return_value=datetime(2026, 12, 10, 9)):
                ofertas = router.ofertas_ativas(1, cliente_id=None, usuario=None, db=db, cardapio_id=None)
                assert len(ofertas) == 2
    engine.dispose()
