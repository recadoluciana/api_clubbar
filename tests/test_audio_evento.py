import asyncio
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from fastapi import HTTPException, UploadFile

from app.routers.eventos import _validar_audio_evento, atualizar_audio_evento, remover_audio_evento
from fastapi.testclient import TestClient
from main import app
from app.database import get_db
from app.routers.eventos import get_usuario_logado


def test_audio_valida_assinatura_e_extensao():
    assert _validar_audio_evento('som.mp3', b'ID3' + b'\x00' * 8) == ('.mp3', 'audio/mpeg')
    assert _validar_audio_evento('som.wav', b'RIFF\x00\x00\x00\x00WAVE') == ('.wav', 'audio/wav')
    with pytest.raises(HTTPException):
        _validar_audio_evento('som.mp3', b'nao e audio')
    with pytest.raises(HTTPException):
        _validar_audio_evento('som.exe', b'ID3\x00')


def test_envio_e_remocao_exigem_evento_autorizado_e_persistem():
    evento = SimpleNamespace(urlaudioevento=None)
    db = Mock()
    arquivo = UploadFile(filename='som.mp3', file=BytesIO(b'ID3\x00teste'))
    with patch('app.routers.eventos._evento_gerenciavel', return_value=evento) as acesso, \
         patch('app.routers.eventos.salvar_bytes', return_value='/uploads/eventos/audio/teste.mp3'):
        resultado = asyncio.run(atualizar_audio_evento(12, arquivo, {'usuario_id': 1}, db))
        acesso.assert_called_once_with(db, 12, {'usuario_id': 1})
        assert resultado['urlaudioevento'] == '/uploads/eventos/audio/teste.mp3'
        assert evento.urlaudioevento == resultado['urlaudioevento']
        remover_audio_evento(12, {'usuario_id': 1}, db)
        assert evento.urlaudioevento is None
        assert db.commit.call_count == 2


def test_audio_maior_que_limite_e_recusado():
    arquivo = UploadFile(filename='som.mp3', file=BytesIO(b'ID3' + b'x' * (12 * 1024 * 1024)))
    with patch('app.routers.eventos._evento_gerenciavel', return_value=SimpleNamespace()):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(atualizar_audio_evento(12, arquivo, {}, Mock()))
    assert exc.value.status_code == 413


def test_envio_bloqueia_quem_nao_pode_gerenciar_o_evento():
    arquivo = UploadFile(filename='som.mp3', file=BytesIO(b'ID3audio'))
    with patch('app.routers.eventos._evento_gerenciavel', side_effect=HTTPException(403)), \
         patch('app.routers.eventos.salvar_bytes') as salvar:
        with pytest.raises(HTTPException) as exc:
            asyncio.run(atualizar_audio_evento(12, arquivo, {}, Mock()))
        assert exc.value.status_code == 403
        salvar.assert_not_called()


def test_audio_aceita_requisicoes_parciais_e_head():
    with patch('main.obter_arquivo', return_value=(b'0123456789', 'audio/mpeg')):
        cliente = TestClient(app)
        resposta = cliente.get('/uploads/eventos/audio/teste.mp3', headers={'Range': 'bytes=2-5'})
        assert resposta.status_code == 206
        assert resposta.content == b'2345'
        assert resposta.headers['content-range'] == 'bytes 2-5/10'
        assert cliente.get('/uploads/eventos/audio/teste.mp3', headers={'Range': 'bytes=15-'}).status_code == 416
        resposta = cliente.head('/uploads/eventos/audio/teste.mp3')
        assert resposta.status_code == 200 and resposta.content == b''
        assert resposta.headers['content-length'] == '10'


def test_envio_multipart_pelo_endpoint_do_partner():
    evento = SimpleNamespace(urlaudioevento=None)
    db = Mock()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_usuario_logado] = lambda: {'usuario_id': 1}
    try:
        with patch('app.routers.eventos._evento_gerenciavel', return_value=evento), \
             patch('app.routers.eventos.salvar_bytes', return_value='/uploads/eventos/audio/x.mp3'):
            resposta = TestClient(app).put('/eventos/12/audio', files={'arquivo': ('som.mp3', b'ID3\x00audio', 'audio/mpeg')})
        assert resposta.status_code == 200
        assert resposta.json()['urlaudioevento'] == '/uploads/eventos/audio/x.mp3'
        db.commit.assert_called_once()
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_usuario_logado, None)
