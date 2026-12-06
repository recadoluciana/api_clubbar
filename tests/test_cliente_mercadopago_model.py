from app.models.cliente_mercadopago import ClienteMercadoPago


def test_vinculo_e_unico_por_cliente_e_vendedor():
    table = ClienteMercadoPago.__table__
    assert {c.name for c in table.primary_key.columns} == {'cliente_id', 'lojamercadopago_id'}
    assert any({c.name for c in constraint.columns} == {'lojamercadopago_id', 'customer_id'}
               for constraint in table.constraints if hasattr(constraint, 'columns'))
    assert set(table.columns.keys()) == {'cliente_id', 'lojamercadopago_id', 'customer_id', 'dtcriacao'}
