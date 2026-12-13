from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models.beneficio_produto import BeneficioProdutoResgate
from app.models.beneficio_produto import BeneficioProdutoCampanha
from app.models.loja import Loja
from app.models.carrinho import Carrinho
from app.models.venda import Venda
from app.models.itvenda import ItVenda
from app.models.pagvenda import PagVenda
from app.routers import beneficios_produtos as router
import main  # Registra os modelos usados pelas chaves estrangeiras.


@compiles(BigInteger, 'sqlite')
def _bigint_sqlite(_type, _compiler, **_kwargs):
    return 'INTEGER'


def test_historico_limita_cliente_e_campanha_e_ignora_sorteio_sem_venda():
    engine = create_engine('sqlite://')
    BeneficioProdutoResgate.__table__.create(engine)
    with Session(engine) as db:
        db.add(BeneficioProdutoResgate(campanha_id=1, cliente_id=2, produto_id=3, percentual_desconto=100, situacao='USADO', venda_id=10))
        db.add(BeneficioProdutoResgate(campanha_id=2, cliente_id=2, produto_id=3, percentual_desconto=100, situacao='CANCELADO', venda_id=None))
        db.commit()
        assert router._cortesia_ja_resgatada(db, cliente_id=2, campanha_id=1, bloquear=True)
        assert not router._cortesia_ja_resgatada(db, cliente_id=2, campanha_id=2)
        assert not router._cortesia_ja_resgatada(db, cliente_id=3, campanha_id=1)
    engine.dispose()


def test_segundo_resgate_da_mesma_campanha_e_bloqueado_antes_de_criar_venda():
    db = MagicMock()
    campanha = SimpleNamespace(beneficioprodutocampanha_id=1, tipo='CORTESIA', situacao='ATIVA', dthrinicio=datetime.now()-timedelta(days=1), dthrfim=None)
    db.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = campanha
    with patch.object(router, 'exigir_cliente_autenticado'), patch.object(router, '_cortesia_ja_resgatada', return_value=True):
        with pytest.raises(HTTPException) as erro:
            router.resgatar_cortesia(1, router.GiroIn(cliente_id=2), {}, db)
    assert erro.value.status_code == 409
    db.add.assert_not_called()


def test_resgate_uma_vez_mesmo_apos_retirada_e_permite_outra_campanha():
    engine = create_engine('sqlite://')
    for model in (Loja, BeneficioProdutoCampanha, BeneficioProdutoResgate, Carrinho, Venda, ItVenda, PagVenda):
        model.__table__.create(engine)
    with Session(engine) as db:
        db.add(Loja(loja_id=1, organizacao_id=1, nmloja='Loja', cpfcnpjloja='11222333000181'))
        for campanha_id in (1, 2):
            db.add(BeneficioProdutoCampanha(beneficioprodutocampanha_id=campanha_id, organizacao_id=1, loja_id=1, produto_id=3, tipo='CORTESIA', nmcampanha='Promoção', dthrinicio=datetime(2025, 1, 1), situacao='ATIVA'))
        db.commit()
        with patch.object(router, 'exigir_cliente_autenticado'), patch.object(router, 'enviar_confirmacao_produtos_sem_bloquear') as enviar:
            primeiro = router.resgatar_cortesia(1, router.GiroIn(cliente_id=2), {}, db)
            item = db.query(ItVenda).filter_by(venda_id=primeiro['venda_id']).one()
            item.identregaitvenda = 'SIM'
            db.commit()
            with pytest.raises(HTTPException) as erro:
                router.resgatar_cortesia(1, router.GiroIn(cliente_id=2), {}, db)
            assert erro.value.status_code == 409
            outro = router.resgatar_cortesia(2, router.GiroIn(cliente_id=2), {}, db)
            terceiro = router.resgatar_cortesia(1, router.GiroIn(cliente_id=3), {}, db)
        assert [chamada.args[1] for chamada in enviar.call_args_list] == [primeiro['venda_id'], outro['venda_id'], terceiro['venda_id']]
        assert len({primeiro['venda_id'], outro['venda_id'], terceiro['venda_id']}) == 3
        assert db.query(ItVenda).count() == 3
    engine.dispose()


def test_resgate_repetido_somente_depois_da_retirada_quando_habilitado():
    engine = create_engine('sqlite://')
    for model in (Loja, BeneficioProdutoCampanha, BeneficioProdutoResgate, Carrinho, Venda, ItVenda, PagVenda):
        model.__table__.create(engine)
    with Session(engine) as db:
        db.add(Loja(loja_id=1, organizacao_id=1, nmloja='Loja', cpfcnpjloja='11222333000181'))
        db.add(BeneficioProdutoCampanha(beneficioprodutocampanha_id=1, organizacao_id=1, loja_id=1, produto_id=3, tipo='CORTESIA', nmcampanha='Cortesia', dthrinicio=datetime(2025, 1, 1), situacao='ATIVA', permitir_novo_apos_retirada=True))
        db.commit()
        with patch.object(router, 'exigir_cliente_autenticado'), patch.object(router, 'enviar_confirmacao_produtos_sem_bloquear'):
            primeiro = router.resgatar_cortesia(1, router.GiroIn(cliente_id=2), {}, db)
            item = db.query(ItVenda).filter_by(venda_id=primeiro['venda_id']).one()
            with pytest.raises(HTTPException) as erro:
                router.resgatar_cortesia(1, router.GiroIn(cliente_id=2), {}, db)
            assert erro.value.status_code == 409
            item.dtexpiraitvenda = datetime(2020, 1, 1).date()
            db.commit()
            with pytest.raises(HTTPException):
                router.resgatar_cortesia(1, router.GiroIn(cliente_id=2), {}, db)
            item.identregaitvenda = 'SIM'
            db.commit()
            segundo = router.resgatar_cortesia(1, router.GiroIn(cliente_id=2), {}, db)
            assert segundo['venda_id'] != primeiro['venda_id']
            with pytest.raises(HTTPException):
                router.resgatar_cortesia(1, router.GiroIn(cliente_id=2), {}, db)
    engine.dispose()
