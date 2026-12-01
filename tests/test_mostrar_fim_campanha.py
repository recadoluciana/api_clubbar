from datetime import datetime
from unittest.mock import patch

from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

import main
from app.models.beneficio_produto import BeneficioProdutoCampanha
from app.routers import beneficios_produtos as router

@compiles(BigInteger, 'sqlite')
def _sqlite_bigint(_type, _compiler, **_kwargs):
    return 'INTEGER'

def test_criacao_edicao_e_opcao_padrao():
    engine = create_engine('sqlite://')
    BeneficioProdutoCampanha.__table__.create(engine)
    dados = dict(organizacao_id=1, loja_id=1, produto_id=2, tipo='CORTESIA',
                 nmcampanha='Cortesia', dthrinicio=datetime(2026, 1, 1),
                 dthrfim=datetime(2027, 1, 1))
    with Session(engine) as db, patch.object(router, '_validar_escopo'), patch.object(router, '_validar_nao_sobrepoe_campanha'):
        criado = router.criar_campanha(router.CampanhaIn(**dados), {}, db)
        assert criado['mostrar_fim_cardapio'] is True
        campanha_id = criado['campanha_id']
        atualizado = router.editar_campanha(campanha_id, router.CampanhaIn(**dados, mostrar_fim_cardapio=True), {}, db)
        assert atualizado['mostrar_fim_cardapio'] is True
        legado = router.editar_campanha(campanha_id, router.CampanhaIn(**dados), {}, db)
        assert legado['mostrar_fim_cardapio'] is True
        ocultado = router.editar_campanha(campanha_id, router.CampanhaIn(**dados, mostrar_fim_cardapio=False), {}, db)
        assert ocultado['mostrar_fim_cardapio'] is False
    engine.dispose()
