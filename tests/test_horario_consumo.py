from datetime import datetime, time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.routers.beneficios_produtos import CampanhaIn
from app.routers.entregas import _validar_horario_consumo, atualizar_controle_bar, AtualizarControleBarIn


@pytest.mark.parametrize('inicio,fim,hora,permitido', [
    (time(17), time(20), time(16, 59), False),
    (time(17), time(20), time(17), True),
    (time(17), time(20), time(19, 59), True),
    (time(17), time(20), time(20), False),
    (time(22), time(2), time(23), True),
    (time(22), time(2), time(1, 59), True),
    (time(22), time(2), time(2), False),
    (None, None, time(12), True),
])
def test_horario_consumo(inicio, fim, hora, permitido):
    item = SimpleNamespace(consumo_inicio=inicio, consumo_fim=fim)
    agora = datetime.combine(datetime(2026, 12, 11), hora)
    if permitido:
        _validar_horario_consumo(item, agora)
    else:
        with pytest.raises(HTTPException) as erro:
            _validar_horario_consumo(item, agora)
        assert erro.value.status_code == 409


def test_campanha_exige_intervalo_completo_e_diferente():
    dados = dict(organizacao_id=1, loja_id=1, produto_id=1, tipo='CORTESIA',
                 nmcampanha='Teste', dthrinicio=datetime(2026, 1, 1))
    assert CampanhaIn(**dados, consumo_inicio='22:00', consumo_fim='02:00').consumo_inicio == time(22)
    with pytest.raises(ValidationError):
        CampanhaIn(**dados, consumo_inicio='17:00')
    with pytest.raises(ValidationError):
        CampanhaIn(**dados, consumo_inicio='17:00', consumo_fim='17:00')


def test_controle_bar_nao_baixa_ficha_fora_do_horario():
    db = MagicMock()
    item = SimpleNamespace(idcontrolebar='PENDENTE', consumo_inicio=time(17),
                           consumo_fim=time(20), identregaitvenda='NAO')
    db.query.return_value.join.return_value.outerjoin.return_value.join.return_value.filter.return_value.first.return_value = (
        item, None, SimpleNamespace(loja_id=1), None,
    )
    with patch('app.routers.entregas._usuario_barman_waiter', return_value=SimpleNamespace(loja_id=1)), \
         patch('app.routers.entregas._agora_brasil', return_value=datetime(2026, 12, 11, 16, 59)):
        with pytest.raises(HTTPException) as erro:
            atualizar_controle_bar(1, AtualizarControleBarIn(situacao='ENTREGUE'), 1, {}, db)
    assert erro.value.status_code == 409
    assert item.identregaitvenda == 'NAO'
    db.commit.assert_not_called()


@pytest.mark.parametrize('dia,hora,inicio,fim,permitido', [
    (10, time(17), time(17), time(20), True),  # quinta-feira
    (10, time(20), time(17), time(20), False),
    (11, time(17), time(17), time(20), False),
    (10, time(12), None, None, True),
    (11, time(12), None, None, False),
    (10, time(23), time(22), time(2), True),
    (11, time(1, 59), time(22), time(2), True),
    (11, time(2), time(22), time(2), False),
    (11, time(23), time(22), time(2), False),
])
def test_dia_e_horario_incluindo_madrugada(dia, hora, inicio, fim, permitido):
    item = SimpleNamespace(consumo_inicio=inicio, consumo_fim=fim, consumo_dias='4')
    instante = datetime.combine(datetime(2026, 12, dia), hora)
    if permitido:
        _validar_horario_consumo(item, instante)
    else:
        with pytest.raises(HTTPException):
            _validar_horario_consumo(item, instante)


def test_valida_dias_da_campanha():
    dados = dict(organizacao_id=1, loja_id=1, produto_id=1, tipo='CORTESIA',
                 nmcampanha='Teste', dthrinicio=datetime(2026, 1, 1))
    assert CampanhaIn(**dados, consumo_dias=[4, 1, 4]).consumo_dias == [1, 4]
    for dias in ([], [0], [8]):
        with pytest.raises(ValidationError):
            CampanhaIn(**dados, consumo_dias=dias)


@pytest.mark.parametrize('instante', [
    datetime(2026, 12, 10, 16, 59),
    datetime(2026, 12, 10, 20, 0),
    datetime(2026, 12, 11, 18, 0),
    datetime(2026, 12, 11, 22, 0),
])
def test_bloqueio_informa_dia_e_horario_sempre(instante):
    item = SimpleNamespace(consumo_inicio=time(17), consumo_fim=time(20), consumo_dias='4')
    with pytest.raises(HTTPException) as erro:
        _validar_horario_consumo(item, instante)
    assert erro.value.detail == (
        'Este produto pode ser retirado ou consumido somente às quintas-feiras, '
        'das 17:00 às 20:00 (horário de Brasília).'
    )


def test_mensagem_indica_fim_no_dia_seguinte():
    item = SimpleNamespace(consumo_inicio=time(22), consumo_fim=time(2), consumo_dias='4')
    with pytest.raises(HTTPException) as erro:
        _validar_horario_consumo(item, datetime(2026, 12, 11, 22, 0))
    assert 'às quintas-feiras, das 22:00 às 02:00 do dia seguinte' in erro.value.detail


def test_mensagem_sem_restricao_de_horario():
    item = SimpleNamespace(consumo_inicio=None, consumo_fim=None, consumo_dias='6')
    with pytest.raises(HTTPException) as erro:
        _validar_horario_consumo(item, datetime(2026, 12, 11, 18, 0))
    assert 'somente aos sábados' in erro.value.detail
