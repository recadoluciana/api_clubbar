from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.routers.eventosetores import _validar_e_ajustar_reserva_interna


def banco_com_outros_setores(total):
    db = MagicMock()
    query = db.query.return_value.filter.return_value
    query.filter.return_value = query
    query.scalar.return_value = total
    return db


def test_aumento_do_setor_aumenta_total_sem_reserva_temporaria():
    evento = SimpleNamespace(evento_id=1, qtcapacidadeevento=50, qtreservainterna=0)
    _validar_e_ajustar_reserva_interna(
        banco_com_outros_setores(0), evento, 100, 'ATIVO', 1,
        preservar_reserva=True,
    )
    assert (evento.qtcapacidadeevento, evento.qtreservainterna) == (100, 0)


def test_aumento_preserva_reservas_internas_e_outros_setores():
    evento = SimpleNamespace(evento_id=1, qtcapacidadeevento=100, qtreservainterna=20)
    _validar_e_ajustar_reserva_interna(
        banco_com_outros_setores(30), evento, 100, 'ATIVO', 1,
        preservar_reserva=True,
    )
    assert (evento.qtcapacidadeevento, evento.qtreservainterna) == (150, 20)


def test_sem_opcao_explicita_continua_protegendo_capacidade_total():
    evento = SimpleNamespace(evento_id=1, qtcapacidadeevento=50, qtreservainterna=0)
    with pytest.raises(HTTPException) as erro:
        _validar_e_ajustar_reserva_interna(
            banco_com_outros_setores(0), evento, 100, 'ATIVO', 1,
        )
    assert erro.value.status_code == 422
    assert evento.qtcapacidadeevento == 50
