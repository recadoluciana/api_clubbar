from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

import main  # Registra todos os modelos relacionados.
from app.models.evento import Evento
from app.models.eventoatracao import EventoAtracao
from app.models.loja import Loja
from app.routers import eventos as router


@compiles(BigInteger, 'sqlite')
def bigint_sqlite(_type, _compiler, **_kwargs):
    return 'INTEGER'


def test_eventos_futuros_e_em_andamento_respeitam_loja_e_situacao(monkeypatch):
    engine = create_engine('sqlite://')
    for model in (Loja, Evento, EventoAtracao):
        model.__table__.create(engine)
    agora = datetime.now(ZoneInfo('America/Sao_Paulo')).replace(tzinfo=None)
    with Session(engine) as db:
        db.add_all([Loja(loja_id=1, organizacao_id=1, nmloja='Casa', cpfcnpjloja='123'),
                    Loja(loja_id=2, organizacao_id=1, nmloja='Outra', cpfcnpjloja='456')])
        for id_, loja, inicio, fim, estado in [
            (1, 1, agora - timedelta(days=1), agora - timedelta(hours=1), 'ATIVO'),
            (2, 1, agora - timedelta(hours=2), agora + timedelta(days=1), 'ATIVO'),
            (3, 1, agora + timedelta(hours=2), None, 'ATIVO'),
            (4, 1, agora + timedelta(days=30), None, 'ATIVO'),
            (5, 2, agora + timedelta(days=1), None, 'ATIVO'),
            (6, 1, agora + timedelta(days=2), None, 'CANCELADO'),
            (7, 1, agora - timedelta(hours=1), None, 'ATIVO'),
        ]:
            db.add(Evento(evento_id=id_, organizacao_id=1, loja_id=loja, agendamensal_id=1,
                          eventomodelo_id=1, nmtituloevento=f'Evento {id_}',
                          dtinicioevento=inicio, dtfimevento=fim, statusevento=estado))
        db.commit()
        monkeypatch.setattr(router, '_ticketman_logado', lambda *_: SimpleNamespace(loja_id=1))
        monkeypatch.setattr(router, '_resumo_leitor_ingressos', lambda _db, evento, _loja: evento.evento_id)
        assert router.listar_proximos_eventos_para_ticketman({}, db) == [2, 7, 3, 4]
    engine.dispose()
