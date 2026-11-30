from datetime import datetime
from unittest.mock import patch
from unittest.mock import MagicMock
from types import SimpleNamespace

from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

import main  # Registra os modelos e suas relações.
from app.models.cliente import Cliente
from app.models.evento import Evento
from app.models.eventolote import EventoLote
from app.models.eventoloteglobal import EventoLoteGlobal
from app.models.eventolotepreco import EventoLotePreco
from app.models.itvenda import ItVenda
from app.models.loja import Loja
from app.models.venda import Venda
from app.services import notificacao_ingressos_service as service
from app.routers import pagamentos


@compiles(BigInteger, 'sqlite')
def bigint_sqlite(_type, _compiler, **_kwargs):
    return 'INTEGER'


def test_ingresso_confirmado_usa_evento_correto_e_envia_qr():
    engine = create_engine('sqlite://')
    for model in (Cliente, Loja, Evento, EventoLoteGlobal, EventoLote, EventoLotePreco, Venda, ItVenda):
        model.__table__.create(engine)
    with Session(engine) as db:
        db.add(Cliente(cliente_id=1, nmcliente='Ana', emailcliente='ana@example.com', senhahashcli='x'))
        db.add(Loja(loja_id=1, organizacao_id=1, nmloja='Casa', cpfcnpjloja='123'))
        for evento_id, nome in [(1, 'Evento certo'), (2, 'Outro evento')]:
            db.add(Evento(evento_id=evento_id, organizacao_id=1, loja_id=1, agendamensal_id=1,
                          eventomodelo_id=1, nmtituloevento=nome, dtinicioevento=datetime(2026, 12, 1, 20)))
        db.add(EventoLoteGlobal(loteglobal_id=1, organizacao_id=1, loja_id=1, evento_id=1, nrlote=1, nmlote='Lote'))
        db.add(EventoLote(lote_id=1, loteglobal_id=1, eventosetor_id=1, qtlimite=10))
        db.add(EventoLotePreco(lotepreco_id=1, lote_id=1, modalidade_id=1, nmpreco='Cortesia', tipopreco='CORTESIA', vrpreco=0, nrminutosaposinicio=30))
        db.add(Venda(venda_id=1, organizacao_id=1, loja_id=1, cliente_id=1, tipovenda='INGRESSO', sitvenda='PAGA', totalvenda=0))
        db.add(ItVenda(venda_id=1, tipoitem='INGRESSO', lote_id=1, lotepreco_id=1, qtitvenda=1, vrunititvenda=0, qrtokenitvenda='token', nmparticipante='Ana'))
        db.commit()
        with patch.object(service, 'enviar_ingressos_confirmados') as enviar, patch.object(service, 'url_api_publica', return_value='https://api.example.com'):
            assert service.enviar_ingressos_confirmados_da_venda(db, 1)
        dados = enviar.call_args.kwargs
        assert dados['destinatario'] == 'ana@example.com'
        assert len(dados['ingressos']) == 1
        assert dados['ingressos'][0]['evento'] == 'Evento certo'
        assert dados['ingressos'][0]['dados_qr'] == 'CLUBBAR-INGRESSO:token'
        assert dados['ingressos'][0]['aviso_entrada'] == 'Válido para entrada até as 20:30 horas.'
    engine.dispose()


def test_mercado_pago_encaminha_ingresso_ao_servico_correto_e_nao_reenvia():
    db = MagicMock()
    checkout = SimpleNamespace(venda_id=42, reserva_ingresso_id=7, dtemailconfirmacao=None)
    with patch.object(pagamentos, 'enviar_ingressos_confirmados_da_venda', return_value=True) as ingressos, patch.object(pagamentos, 'enviar_produtos_confirmados_da_venda') as produtos:
        assert pagamentos._notificar_confirmacao_mercado_pago(db, checkout)
        assert not pagamentos._notificar_confirmacao_mercado_pago(db, checkout)
    ingressos.assert_called_once_with(db, 42)
    produtos.assert_not_called()
    db.commit.assert_called_once()


def test_mercado_pago_mantem_envio_de_produtos():
    db = MagicMock()
    checkout = SimpleNamespace(venda_id=43, reserva_ingresso_id=None, dtemailconfirmacao=None)
    with patch.object(pagamentos, 'enviar_ingressos_confirmados_da_venda') as ingressos, patch.object(pagamentos, 'enviar_produtos_confirmados_da_venda', return_value=True) as produtos:
        assert pagamentos._notificar_confirmacao_mercado_pago(db, checkout)
    produtos.assert_called_once_with(db, 43)
    ingressos.assert_not_called()
