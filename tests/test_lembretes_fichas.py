from datetime import datetime, timedelta
from unittest.mock import patch

import main  # registra as tabelas referenciadas pelos modelos
import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models.cliente import Cliente
from app.models.dispositivo_promocao import DispositivoPromocao
from app.models.itvenda import ItVenda
from app.models.lembrete_ficha import LembreteFichaConfig, LembreteFichaTentativa
from app.models.loja import Loja
from app.models.pedidoentrega import PedidoEntrega
from app.models.venda import Venda
from app.routers import lembretes_fichas as lembretes


@compiles(BigInteger, 'sqlite')
def bigint_sqlite(_type, _compiler, **_kwargs):
    return 'INTEGER'


AGORA = datetime(2026, 12, 10, 12)


@pytest.fixture
def db():
    engine = create_engine('sqlite://')
    for model in (Loja, Cliente, Venda, ItVenda, PedidoEntrega, DispositivoPromocao,
                  LembreteFichaConfig, LembreteFichaTentativa):
        model.__table__.create(engine)
    with Session(engine) as session:
        session.add_all([
            Loja(loja_id=1, organizacao_id=1, nmloja='Copo a Copo', cpfcnpjloja='11222333000181'),
            Cliente(cliente_id=1, nmcliente='Cliente', emailcliente='cliente@example.com', senhahashcli='hash'),
            LembreteFichaConfig(loja_id=1, email=True, push=False, ativado_em=AGORA-timedelta(days=3)),
            Venda(venda_id=1, loja_id=1, organizacao_id=1, cliente_id=1, tipovenda='PRODUTO', sitvenda='PAGA'),
        ])
        session.commit()
        yield session
    engine.dispose()


def ficha(db, numero, valor=10, **kwargs):
    item = ItVenda(itvenda_id=numero, venda_id=1, tipoitem='PRODUTO', vrunititvenda=valor,
                   identregaitvenda='NAO', sititvenda='ATIVO', qrtokenitvenda=str(numero),
                   dtcriacao=AGORA-timedelta(days=5), **kwargs)
    db.add(item)
    db.commit()
    return item


def test_agrupa_compra_e_cortesia_e_aguarda_tres_dias(db):
    ficha(db, 1)
    ficha(db, 2, valor=0)
    with patch.object(lembretes, 'enviar_email_promocional') as email:
        lembretes.processar(db, AGORA)
        lembretes.processar(db, AGORA + timedelta(days=2))
        assert email.call_count == 1
        lembretes.processar(db, AGORA + timedelta(days=3))
        assert email.call_count == 2


def test_para_ao_usar_expirar_ou_cancelar_e_respeita_preferencia(db):
    item = ficha(db, 1)
    with patch.object(lembretes, 'enviar_email_promocional') as email:
        for campo, valor in [('identregaitvenda', 'SIM'), ('sititvenda', 'CANCELADO'),
                             ('dtexpiraitvenda', (AGORA-timedelta(days=1)).date())]:
            anterior = getattr(item, campo)
            setattr(item, campo, valor)
            db.commit()
            lembretes.processar(db, AGORA)
            setattr(item, campo, anterior)
            db.commit()
        cliente = db.get(Cliente, 1)
        cliente.recebe_email_promocoes = False
        db.commit()
        lembretes.processar(db, AGORA)
        email.assert_not_called()


def test_primeiro_envio_so_apos_tres_dias_e_nao_repete_falhas(db):
    ficha(db, 1)
    config = db.get(LembreteFichaConfig, 1)
    config.ativado_em = AGORA
    db.commit()
    with patch.object(lembretes, 'enviar_email_promocional', side_effect=RuntimeError()) as email:
        lembretes.processar(db, AGORA + timedelta(days=2))
        email.assert_not_called()
        lembretes.processar(db, AGORA + timedelta(days=3))
        lembretes.processar(db, AGORA + timedelta(days=3, minutes=20))
        assert email.call_count == 1
        assert db.get(LembreteFichaTentativa, (1, 1, 'email')).situacao == 'FALHA'


def test_notificacao_e_selecao_de_canais(db):
    ficha(db, 1, valor=0)
    config = db.get(LembreteFichaConfig, 1)
    config.email, config.push = False, True
    db.add(DispositivoPromocao(cliente_id=1, token_hash='abc', token='dispositivo', plataforma='android'))
    db.commit()
    with patch.object(lembretes, 'enviar_email_promocional') as email, \
         patch.object(lembretes, 'enviar_push_promocional') as push:
        lembretes.processar(db, AGORA)
        push.assert_called_once()
        email.assert_not_called()
        cliente = db.get(Cliente, 1)
        cliente.recebe_push_promocoes = False
        db.commit()
        lembretes.processar(db, AGORA + timedelta(days=3))
        push.assert_called_once()


def test_nao_envia_para_ficha_recente(db):
    item = ficha(db, 1)
    item.dtcriacao = AGORA - timedelta(days=2)
    db.commit()
    with patch.object(lembretes, 'enviar_email_promocional') as email:
        lembretes.processar(db, AGORA)
        email.assert_not_called()


def test_desativar_e_reativar_reinicia_prazo(db):
    ficha(db, 1)
    loja = db.get(Loja, 1)
    with patch.object(lembretes, '_loja_permitida', return_value=loja), \
         patch.object(lembretes, 'agora_brasil', return_value=AGORA), \
         patch.object(lembretes, 'enviar_email_promocional') as email:
        lembretes.configurar(1, lembretes.Configuracao(), {}, db)
        lembretes.processar(db, AGORA)
        email.assert_not_called()
        lembretes.configurar(1, lembretes.Configuracao(email=True), {}, db)
        lembretes.processar(db, AGORA + timedelta(days=2))
        email.assert_not_called()
        lembretes.processar(db, AGORA + timedelta(days=3))
        email.assert_called_once()
