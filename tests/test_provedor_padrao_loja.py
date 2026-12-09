from app.models.loja import Loja


def test_novas_lojas_usam_mercado_pago_por_padrao():
    coluna = Loja.__table__.c.provedor_pagamento
    assert coluna.default.arg == 'MERCADO_PAGO'
    assert coluna.server_default.arg == 'MERCADO_PAGO'


def test_escolha_explicita_do_estabelecimento_e_preservada():
    loja = Loja(provedor_pagamento='ASAAS')
    assert loja.provedor_pagamento == 'ASAAS'
