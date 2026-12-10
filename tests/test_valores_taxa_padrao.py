from decimal import Decimal

from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models.taxapadrao import TaxaPadrao
from app.routers.taxapadrao import TaxaPadraoIn, alterar, criar


@compiles(BigInteger, 'sqlite')
def bigint_sqlite(_type, _compiler, **_kwargs):
    return 'INTEGER'


def test_valores_aceitam_isencao_e_edicao_antiga_nao_os_apaga():
    engine = create_engine('sqlite://')
    TaxaPadrao.__table__.create(engine)
    with Session(engine) as db:
        dados = TaxaPadraoIn(pctaxaproduto=0, pctaxaingresso=8,
                             vrtaxaminimaingresso=0, vranuidade=120,
                             vrmensalidade=0)
        item = criar(dados, {}, db)
        assert item['vranuidade'] == 120
        assert item['vrmensalidade'] == 0
        # Uma versão antiga da interface não envia os novos campos.
        anterior = TaxaPadraoIn(pctaxaproduto=2, pctaxaingresso=8, vrtaxaminimaingresso=0)
        alterado = alterar(item['taxapadrao_id'], anterior, {}, db)
        assert alterado['vranuidade'] == 120
        assert alterado['vrmensalidade'] == 0
        assert db.get(TaxaPadrao, item['taxapadrao_id']).vranuidade == Decimal('120.00')
    engine.dispose()
