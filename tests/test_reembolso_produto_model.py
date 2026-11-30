from decimal import Decimal

from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateTable
from sqlalchemy.exc import IntegrityError
import pytest

from main import app as _app  # Registra as tabelas referenciadas no metadata.
from app.models.reembolso_produto import ReembolsoProduto


@compiles(BigInteger, 'sqlite')
def _sqlite_bigint(_element, _compiler, **_kwargs):
    return 'INTEGER'


def test_reembolso_e_unico_por_item_e_preserva_valores():
    engine = create_engine('sqlite:///:memory:')
    with engine.begin() as conexao:
        conexao.execute(CreateTable(ReembolsoProduto.__table__, include_foreign_key_constraints=[]))
    with sessionmaker(bind=engine)() as db:
        db.add(ReembolsoProduto(itvenda_id=2, venda_id=4, pagamento_id='123',
                                valor_gateway=Decimal('2.40'), valor_cashback_usado=Decimal('0.60'),
                                valor_cashback_gerado=Decimal('0.12')))
        db.commit()
        salvo = db.get(ReembolsoProduto, 2)
        assert salvo.situacao == 'SOLICITADO'
        assert salvo.valor_gateway == Decimal('2.40')
        assert salvo.valor_cashback_usado == Decimal('0.60')
        assert salvo.valor_cashback_gerado == Decimal('0.12')
        db.add(ReembolsoProduto(itvenda_id=2, venda_id=4, pagamento_id='123',
                                valor_gateway=Decimal('2.40')))
        with pytest.raises(IntegrityError):
            db.commit()
