import pytest

from app.services.mercado_pago_cartao_central_experimento import elegivel


@pytest.fixture
def configuracao(monkeypatch):
    for name, value in {
        'APP_ENV': 'development',
        'RAILWAY_ENVIRONMENT_NAME': 'desenvolvimento',
        'MERCADO_PAGO_CARTAO_CENTRAL_EXPERIMENTO': 'true',
        'MERCADO_PAGO_CARTOES_TESTE_LOJA_ID': '7',
        'MERCADO_PAGO_CARTOES_TESTE_CLIENTE_ID': '42',
    }.items():
        monkeypatch.setenv(name, value)


def test_experimento_restrito_ao_cliente_e_loja(configuracao):
    assert elegivel(7, 42)
    assert not elegivel(8, 42)
    assert not elegivel(7, 43)


@pytest.mark.parametrize('name,value', [
    ('APP_ENV', 'production'),
    ('RAILWAY_ENVIRONMENT_NAME', 'production'),
    ('MERCADO_PAGO_CARTAO_CENTRAL_EXPERIMENTO', 'false'),
])
def test_experimento_nao_ativa_em_producao_ou_sem_flag(configuracao, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    assert not elegivel(7, 42)
