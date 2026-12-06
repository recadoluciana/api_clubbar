import pytest
import main  # Registra os relacionamentos do aplicativo antes de instanciar modelos.
from sqlalchemy import Column, BigInteger, create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.cliente_mercadopago import ClienteMercadoPago
from app.services.cliente_mercadopago_service import buscar_vinculo, registrar_vinculo


def test_vinculos_separam_clientes_e_vendedores():
    engine = create_engine('sqlite://')
    for name in ('cliente', 'lojamercadopago'):
        if name not in Base.metadata.tables:
            from sqlalchemy import Table
            key = 'cliente_id' if name == 'cliente' else 'lojamercadopago_id'
            Table(name, Base.metadata, Column(key, BigInteger, primary_key=True))
    Base.metadata.tables['cliente'].create(engine)
    Base.metadata.tables['lojamercadopago'].create(engine)
    ClienteMercadoPago.__table__.create(engine)
    db = sessionmaker(bind=engine)()
    registrar_vinculo(db, 1, 10, 'customer-a')
    registrar_vinculo(db, 1, 11, 'customer-b')
    registrar_vinculo(db, 2, 10, 'customer-c')
    db.commit()
    assert buscar_vinculo(db, 1, 10).customer_id == 'customer-a'
    assert buscar_vinculo(db, 1, 11).customer_id == 'customer-b'
    assert buscar_vinculo(db, 2, 10).customer_id == 'customer-c'
    assert buscar_vinculo(db, 2, 11) is None
    with pytest.raises(IntegrityError):
        registrar_vinculo(db, 3, 10, 'customer-a')
    db.close()
