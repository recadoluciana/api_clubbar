from datetime import datetime, timezone
from types import SimpleNamespace
import asyncio
import base64
import io
import json
import wave

import pytest
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from app.services import narracao_evento
from app.services.narracao_evento import texto_narracao_evento


def test_texto_inclui_informacoes_e_horario_de_brasilia():
    evento = SimpleNamespace(nmtituloevento='Niver Tia Lu',
                            dtinicioevento=datetime(2026, 12, 13, 16, 30, tzinfo=timezone.utc),
                            nmlocalevento=None)
    texto = texto_narracao_evento(evento, 'Produtora Binatto')
    assert 'Niver Tia Lu' in texto
    assert 'domingo, 13 de dezembro, às 13 horas e 30 minutos' in texto
    assert 'Produtora Binatto' in texto
    assert 'Clubbar' in texto


def test_local_do_evento_tem_prioridade():
    evento = SimpleNamespace(nmtituloevento='Festa', dtinicioevento=None, nmlocalevento='Teatro')
    texto = texto_narracao_evento(evento, 'Organizador')
    assert 'Teatro' in texto
    assert 'Organizador' not in texto


def test_audio_antigo_nao_e_exibido_quando_dados_mudam():
    evento = SimpleNamespace(nmtituloevento='Festa', dtinicioevento=datetime(2026, 12, 13, 20),
                            nmlocalevento='Teatro', urlnarracaoevento='/uploads/festa.wav')
    evento.hashnarracaoevento = narracao_evento.hash_narracao(texto_narracao_evento(evento))
    assert narracao_evento.url_narracao_atual(evento) == '/uploads/festa.wav'
    evento.dtinicioevento = datetime(2026, 12, 13, 21)
    assert narracao_evento.url_narracao_atual(evento) is None


def test_audio_realtime_e_convertido_para_wav(monkeypatch):
    class Conexao:
        mensagens = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def send(self, mensagem):
            self.mensagens.append(json.loads(mensagem))

        async def recv(self):
            return json.dumps({'type': 'session.updated'})

        def __aiter__(self):
            async def eventos():
                yield json.dumps({'type': 'response.output_audio.delta', 'delta': base64.b64encode(b'\x00\x01').decode()})
                yield json.dumps({'type': 'response.done', 'response': {'status': 'completed'}})
            return eventos()

    conexao = Conexao()
    monkeypatch.setattr(narracao_evento, 'OPENAI_API_KEY', 'chave-teste')
    monkeypatch.setattr(narracao_evento.websockets, 'connect', lambda *args, **kwargs: conexao)
    dados = asyncio.run(narracao_evento.gerar_audio_narracao('Festa no sábado.'))
    with wave.open(io.BytesIO(dados), 'rb') as audio:
        assert audio.getframerate() == 24000
        assert audio.getnchannels() == 1
        assert audio.readframes(1) == b'\x00\x01'
    assert 'Festa no sábado.' in conexao.mensagens[1]['response']['instructions']


def test_narracao_requer_chave(monkeypatch):
    monkeypatch.setattr(narracao_evento, 'OPENAI_API_KEY', '')
    with pytest.raises(RuntimeError, match='não está configurada'):
        asyncio.run(narracao_evento.gerar_audio_narracao('Festa'))


def test_previa_exige_acesso_e_retorna_audio():
    from app.routers.eventos import previa_narracao_evento

    evento = SimpleNamespace(loja_id=2, organizacao_id=3, nmtituloevento='Festa',
                            dtinicioevento=None, nmlocalevento='Teatro',
                            urlnarracaoevento=None, hashnarracaoevento=None)
    banco = Mock()
    banco.query.return_value.filter.return_value.first.return_value = None
    banco.query.return_value.filter_by.return_value.with_for_update.return_value.first.return_value = evento
    banco.get.return_value = None
    gerar = AsyncMock(return_value=b'RIFFteste')
    with patch('app.routers.eventos._evento_gerenciavel', return_value=evento) as acesso, \
         patch('app.routers.eventos.gerar_audio_narracao', gerar), \
         patch('app.routers.eventos.validar_mutacao_loja'), \
         patch('app.routers.eventos.salvar_bytes', return_value='/uploads/voz.wav'):
        resposta = asyncio.run(previa_narracao_evento(12, {'usuario_id': 1}, banco))
    acesso.assert_called_once_with(banco, 12, {'usuario_id': 1})
    assert resposta.body == b'RIFFteste'
    assert resposta.media_type == 'audio/wav'
    assert 'Teatro' in gerar.await_args.args[0]
    assert evento.urlnarracaoevento == '/uploads/voz.wav'


def test_trabalho_nao_publica_audio_se_evento_mudar(monkeypatch):
    from app.services import narracao_evento_worker as worker

    evento = SimpleNamespace(nmtituloevento='Festa alterada', dtinicioevento=None,
                            nmlocalevento='Teatro', loja_id=2,
                            urlnarracaoevento=None, hashnarracaoevento=None)
    banco = Mock()
    banco.query.return_value.filter_by.return_value.with_for_update.return_value.first.return_value = evento
    banco.get.return_value = None
    contexto = MagicMock()
    contexto.__enter__.return_value = banco
    contexto.__exit__.return_value = False
    monkeypatch.setattr(worker, 'SessionLocal', lambda: contexto)
    monkeypatch.setattr(worker, '_reservar', lambda: (12, 'texto desatualizado'))
    monkeypatch.setattr(worker, 'gerar_audio_narracao', AsyncMock(return_value=b'audio'))
    monkeypatch.setattr(worker, 'salvar_bytes', lambda *args: '/uploads/voz.wav')
    assert worker._processar_uma() is True
    assert evento.urlnarracaoevento is None
    assert evento.hashnarracaoevento is None


def test_previa_reutiliza_mesmo_audio_do_carrossel():
    from app.routers.eventos import previa_narracao_evento

    evento = SimpleNamespace(loja_id=2, nmtituloevento='Festa', dtinicioevento=None,
                            nmlocalevento='Teatro', urlnarracaoevento='/uploads/voz.wav')
    evento.hashnarracaoevento = narracao_evento.hash_narracao(texto_narracao_evento(evento))
    banco = Mock()
    banco.query.return_value.filter.return_value.first.return_value = None
    gerar = AsyncMock()
    with patch('app.routers.eventos._evento_gerenciavel', return_value=evento), \
         patch('app.routers.eventos.gerar_audio_narracao', gerar), \
         patch('app.routers.eventos.obter_arquivo', return_value=(b'audio salvo', 'audio/wav')):
        resposta = asyncio.run(previa_narracao_evento(12, {'usuario_id': 1}, banco))
    assert resposta.body == b'audio salvo'
    gerar.assert_not_awaited()
