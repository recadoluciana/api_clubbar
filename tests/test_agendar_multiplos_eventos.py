from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from app.models.loja import Loja
from app.routers import eventomodelos
from app.schemas.eventomodelo import AgendarEventoModeloIn


class Consulta:
    def __init__(self, resultado):
        self.resultado = resultado

    def filter(self, *args):
        return self

    def order_by(self, *args):
        return self

    def first(self):
        return self.resultado

    def all(self):
        return self.resultado


class Banco:
    def __init__(self):
        self.eventos = []
        self.loja = SimpleNamespace(loja_id=1, qtcpdloja=100)

    def query(self, model):
        return Consulta(self.loja if model is Loja else [])

    def add(self, obj):
        if isinstance(obj, SimpleNamespace):
            obj.evento_id = len(self.eventos) + 1
            self.eventos.append(obj)

    def flush(self):
        pass

    def commit(self):
        pass


def test_agenda_dois_eventos_da_mesma_loja_no_mesmo_dia():
    banco = Banco()
    modelo = SimpleNamespace(
        organizacao_id=1, eventomodelo_id=2, nmtituloevento='Aula',
        classificacaoetaria='livre', dsdescevento='', dspoliticacancelamento='',
        nmlocalevento=None, dsendlocevento=None, urlbannerevento=None,
        vrprecolote=0,
    )
    with (
        patch.object(eventomodelos, '_modelo', return_value=modelo),
        patch.object(eventomodelos, 'Evento', side_effect=lambda **kwargs: SimpleNamespace(**kwargs)),
        patch.object(eventomodelos, '_org', return_value=1),
        patch.object(eventomodelos, 'validar_mutacao_loja'),
        patch.object(eventomodelos, '_agora_brasilia', return_value=datetime(2026, 12, 9)),
        patch.object(eventomodelos, 'obter_ou_criar_agenda', return_value=SimpleNamespace(agendamensal_id=1)),
        patch.object(eventomodelos, 'criar_ingressos_pista_inteira_meia') as criar_ingressos,
    ):
        for hora in (20, 21):
            dados = AgendarEventoModeloIn(loja_id=1, dtinicio=datetime(2026, 12, 10, hora), capacidade=100)
            eventomodelos.agendar(2, dados, payload={}, db=banco)

    assert [evento.dtinicioevento.hour for evento in banco.eventos] == [20, 21]
    assert len({evento.evento_id for evento in banco.eventos}) == 2
    assert criar_ingressos.call_count == 2
