from unittest.mock import Mock

import pytest

from app.services.envio_promocoes_service import enviar_push_promocional, FalhaEnvio, _codigo_falha_firebase


@pytest.mark.parametrize('plataforma', ['ios', 'android'])
def test_envio_usa_parametros_apns_apenas_no_ios(monkeypatch, plataforma):
    import google.auth
    import requests

    monkeypatch.setenv('FIREBASE_PROJECT_ID', 'projeto-teste')
    monkeypatch.delenv('FIREBASE_SERVICE_ACCOUNT_JSON', raising=False)
    credenciais = Mock(token='credencial')
    monkeypatch.setattr(google.auth, 'default', lambda **kwargs: (credenciais, None))
    resposta = Mock(ok=True)
    resposta.json.return_value = {'name': 'mensagem-teste'}
    post = Mock(return_value=resposta)
    monkeypatch.setattr(requests, 'post', post)

    assert enviar_push_promocional(
        token_dispositivo='dispositivo', titulo='Título', mensagem='Mensagem',
        plataforma=plataforma, envio_id=42, nome_loja='Loja Exemplo',
    ) == 'mensagem-teste'
    mensagem = post.call_args.kwargs['json']['message']
    assert mensagem['notification']['body'] == 'Loja Exemplo: Mensagem'
    assert mensagem['data'] == {'campanha_envio_id': '42'}
    if plataforma == 'ios':
        assert mensagem['apns']['headers'] == {
            'apns-push-type': 'alert', 'apns-priority': '10',
            'apns-topic': 'br.com.clubbar.cliente',
        }
        assert mensagem['apns']['payload']['aps']['sound'] == 'default'
    else:
        assert 'apns' not in mensagem


def test_erro_firebase_preserva_somente_codigo_conhecido(monkeypatch):
    import google.auth
    import requests
    monkeypatch.setenv('FIREBASE_PROJECT_ID', 'projeto-teste')
    monkeypatch.delenv('FIREBASE_SERVICE_ACCOUNT_JSON', raising=False)
    monkeypatch.setattr(google.auth, 'default', lambda **kwargs: (Mock(token='credencial'), None))
    resposta = Mock(ok=False)
    resposta.json.return_value = {'error': {'status': 'NOT_FOUND', 'message': 'dado privado',
        'details': [{'errorCode': 'UNREGISTERED'}]}}
    monkeypatch.setattr(requests, 'post', Mock(return_value=resposta))
    with pytest.raises(FalhaEnvio) as erro:
        enviar_push_promocional(token_dispositivo='token-privado', titulo='Teste', mensagem='Teste')
    assert erro.value.codigo == 'UNREGISTERED'
    assert 'token-privado' not in str(erro.value)
    assert 'dado privado' not in str(erro.value)


def test_codigo_desconhecido_nao_e_exposto():
    resposta = Mock()
    resposta.json.return_value = {'error': {'status': 'token-privado'}}
    assert _codigo_falha_firebase(resposta) == 'NAO_IDENTIFICADO'


def test_imagem_e_incluida_no_firebase_e_apns(monkeypatch):
    import google.auth
    import requests
    monkeypatch.setenv('FIREBASE_PROJECT_ID', 'projeto-teste')
    monkeypatch.delenv('FIREBASE_SERVICE_ACCOUNT_JSON', raising=False)
    monkeypatch.setattr(google.auth, 'default', lambda **kwargs: (Mock(token='credencial'), None))
    resposta = Mock(ok=True)
    resposta.json.return_value = {'name': 'mensagem-teste'}
    post = Mock(return_value=resposta)
    monkeypatch.setattr(requests, 'post', post)
    enviar_push_promocional(token_dispositivo='x', titulo='Título', mensagem='Mensagem', plataforma='ios', envio_id=2, url_banner='/uploads/campanhas/1/a.jpg')
    mensagem = post.call_args.kwargs['json']['message']
    url = mensagem['data']['url_banner']
    assert url.endswith('/uploads/campanhas/1/a.jpg')
    assert mensagem['android']['notification']['image'] == url
    assert mensagem['apns']['payload']['aps']['mutable-content'] == 1
    assert mensagem['apns']['fcm_options']['image'] == url


def test_email_mostra_banner_antes_da_mensagem(monkeypatch):
    from app.services.envio_promocoes_service import enviar_email_promocional
    envio = Mock()
    monkeypatch.setattr('app.services.envio_promocoes_service._enviar_email_smtp', envio)
    enviar_email_promocional(destinatario='a@teste.com', titulo='Título', mensagem='Olá, venha comemorar!', nome_loja='Pérola Restaurante', url_banner='/uploads/campanhas/1/a.jpg')
    html = envio.call_args.args[2]
    assert html.index('Título') < html.index('Banner da campanha') < html.index('Olá, venha comemorar!')
    assert 'Estabelecimento:' not in html
    assert 'Pérola Restaurante' not in html
    assert '/static/logo_coruja_clubbar.png' in html
    assert 'alt="Clubbar"' in html
