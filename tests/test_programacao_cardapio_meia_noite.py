from datetime import date, datetime, time, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.routers.cardapios import ProgramacaoIn, _programacao_valida, _validar_sem_sobreposicao
from app.routers.produtos import _programacao_vigente


def programacao(**alteracoes):
    valores = dict(sitprogramacao='ATIVA', diasemana=None,
                   dtinicio=date(2026, 12, 8), hrinicio=time(23),
                   dtfim=date(2026, 12, 9), hrfim=time(2))
    valores.update(alteracoes)
    return SimpleNamespace(**valores)


@pytest.mark.parametrize(('momento', 'esperado'), [
    (datetime(2026, 12, 8, 22, 59), False),
    (datetime(2026, 12, 8, 23, 0), True),
    (datetime(2026, 12, 8, 23, 59), True),
    (datetime(2026, 12, 9, 0, 0), True),
    (datetime(2026, 12, 9, 1, 30), True),
    (datetime(2026, 12, 9, 2, 0), True),
    (datetime(2026, 12, 9, 2, 0, 1), False),
])
def test_cardapio_e_produtos_respeitam_intervalo_que_atravessa_meia_noite(momento, esperado):
    item = programacao()
    assert _programacao_valida(item, momento) is esperado
    assert _programacao_vigente(item, momento) is esperado


def test_intervalo_de_varios_dias_e_continuo():
    item = programacao(dtfim=date(2026, 12, 10))
    assert _programacao_valida(item, datetime(2026, 12, 9, 12))


def test_dia_da_semana_se_refere_ao_inicio_da_noite():
    item = programacao(diasemana=2)  # terça-feira, 8 de dezembro
    assert _programacao_valida(item, datetime(2026, 12, 9, 1))
    assert not _programacao_valida(programacao(diasemana=3), datetime(2026, 12, 9, 1))


def test_horarios_mysql_e_programacao_inativa():
    item = programacao(hrinicio=timedelta(hours=23), hrfim=timedelta(hours=2))
    assert _programacao_valida(item, datetime(2026, 12, 9, 1))
    assert not _programacao_valida(programacao(sitprogramacao='INATIVA'), datetime(2026, 12, 9, 1))


def test_sobreposicao_apos_meia_noite_e_bloqueada():
    db = MagicMock()
    db.query.return_value.join.return_value.join.return_value.filter.return_value.all.return_value = [(programacao(), None, None)]
    dados = ProgramacaoIn(dtinicio=date(2026, 12, 9), hrinicio=time(1), dtfim=date(2026, 12, 9), hrfim=time(3))
    with pytest.raises(HTTPException) as erro:
        _validar_sem_sobreposicao(db, 1, 2, dados)
    assert erro.value.status_code == 409


def test_fim_no_mesmo_dia_nao_pode_preceder_inicio():
    with pytest.raises(ValueError):
        ProgramacaoIn(dtinicio=date(2026, 12, 8), hrinicio=time(23), dtfim=date(2026, 12, 8), hrfim=time(2))
