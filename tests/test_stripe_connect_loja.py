import asyncio
import hashlib
import hmac
import time
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Response
from fastapi.testclient import TestClient

from app.routers import stripe_apple_pay, stripe_connect as onboarding
from app.services import stripe_connect, venda_gateway_service


def test_checkout_embutido_permite_apenas_o_client_configurado(monkeypatch):
    cfg = SimpleNamespace(destino_cliente='https://app.exemplo.com')
    monkeypatch.setattr(stripe_apple_pay, '_configurar', lambda: cfg)
    app = FastAPI()
    app.include_router(stripe_apple_pay.router)
    cliente = TestClient(app)
    prefixo = stripe_apple_pay.PREFIXO

    pagina = cliente.get(f'{prefixo}/checkout')
    assert "frame-ancestors 'none'" in pagina.headers['content-security-policy']
    assert 'const origemPai = null;' in pagina.text
    pagina = cliente.get(f'{prefixo}/checkout?embutido=true')
    assert 'frame-ancestors https://app.exemplo.com;' in pagina.headers['content-security-policy']
    assert 'const origemPai = "https://app.exemplo.com";' in pagina.text
    retorno = cliente.get(f'{prefixo}/retorno?embutido=true', follow_redirects=False)
    assert retorno.headers['location'] == f'{prefixo}/checkout?embutido=true'


@pytest.mark.parametrize('dominio_ativo', [True, False])
@pytest.mark.parametrize('loja_id', [1, 2], ids=['motor-rock', 'forro-do-x'])
def test_apple_pay_embutido_exige_dominio_ativo_da_loja(monkeypatch, dominio_ativo, loja_id):
    monkeypatch.setenv('GATEWAY_PAGAMENTOS', 'STRIPE')
    cfg = SimpleNamespace(origem='https://api.exemplo.com', destino_cliente='https://app.exemplo.com',
                          dominio='api.exemplo.com', segredo='exemplo' * 6, producao=True)
    loja = SimpleNamespace(loja_id=loja_id, vrtaxaprod=Decimal('2'))
    conta = SimpleNamespace(conta='acct_exemplo', dominio_id='pmd_api', titularfinanceiro_id=12)
    db = Mock()
    db.get.return_value = loja
    monkeypatch.setattr(stripe_apple_pay, '_configurar', lambda: cfg)
    monkeypatch.setattr(stripe_apple_pay, '_conta_loja', lambda *args: conta)
    monkeypatch.setattr(stripe_apple_pay, '_resumo', lambda *args: (12, Decimal('10'), 'itens', []))
    monkeypatch.setattr(stripe_apple_pay, '_verificar_pagamentos_pendentes', Mock())
    monkeypatch.setattr(stripe_connect, 'garantir_sem_captura_stripe', Mock())
    monkeypatch.setattr(stripe_connect, 'conta_pronta', lambda _: True)
    monkeypatch.setenv('STRIPE_CONNECT_CHECKOUT_LOJA_PILOTO', '')
    monkeypatch.setenv('STRIPE_CONNECT_CHECKOUT_CLIENTE_PILOTO', '')
    dominio = {'enabled': True, 'livemode': True, 'apple_pay': {'status': 'active'}}
    consultas_iniciadas = set()
    todas_iniciadas = asyncio.Event()

    async def aguardar_consultas(consulta):
        consultas_iniciadas.add(consulta)
        if len(consultas_iniciadas) == 3:
            todas_iniciadas.set()
        await asyncio.wait_for(todas_iniciadas.wait(), timeout=2)

    async def consultar_conta(*_):
        await aguardar_consultas('conta')

    async def consultar_dominio(_cfg, _metodo, caminho, **_):
        await aguardar_consultas(caminho)
        if caminho == '/v1/payment_method_domains/pmd_api':
            return {'domain_name': cfg.dominio, **dominio}
        return {'data': [{'domain_name': 'app.exemplo.com', **dominio}] if dominio_ativo else []}

    monkeypatch.setattr(stripe_connect, 'conta_stripe', consultar_conta)
    chamadas = AsyncMock(side_effect=consultar_dominio)
    monkeypatch.setattr(stripe_connect, 'api', chamadas)
    payload = stripe_apple_pay.IniciarIn(loja_id=loja_id, cliente_id=9, valor_total_confirmado=10, embutido=True)
    usuario = {'role': 'cliente', 'sub': '9'}

    if dominio_ativo:
        dados = asyncio.run(stripe_apple_pay.iniciar(payload, Response(), db, usuario))
        assert dados['url'].startswith('https://api.exemplo.com/pagamentos/apple-pay/stripe/checkout?embutido=true#')
        db.add.assert_called_once()
        assert dados['referencia'] == db.add.call_args.args[0].referencia
    else:
        with pytest.raises(HTTPException) as erro:
            asyncio.run(stripe_apple_pay.iniciar(payload, Response(), db, usuario))
        assert erro.value.status_code == 409
        db.add.assert_not_called()
    assert [c.args[1] for c in chamadas.await_args_list] == ['GET', 'GET']
    chamadas.assert_any_await(cfg, 'GET', '/v1/payment_method_domains', conta=conta.conta,
                             params={'domain_name': 'app.exemplo.com', 'limit': 10})
    with pytest.raises(HTTPException) as erro:
        asyncio.run(stripe_apple_pay.iniciar(payload.model_copy(update={'loja_id': 4}), Response(), db, usuario))
    assert erro.value.status_code == 404


@pytest.mark.parametrize('metodo', ['GET', 'POST'])
def test_abrir_apple_pay_nao_cria_intent_na_stripe(monkeypatch, metodo):
    cfg = SimpleNamespace(chave_publica='pk_test_exemplo', destino_cliente='https://app.exemplo.com')
    checkout = SimpleNamespace(conta='acct_exemplo', valor=Decimal('14.40'), intent_id=None,
                               status='ABERTO', expira_em=stripe_apple_pay._agora().replace(year=2099))
    chamar_stripe = AsyncMock()
    monkeypatch.setattr(stripe_apple_pay, '_configurar', lambda: cfg)
    monkeypatch.setattr(stripe_apple_pay, '_checkout_por_ticket', lambda *args: checkout)
    monkeypatch.setattr(stripe_connect, 'api', chamar_stripe)
    db = Mock()
    app = FastAPI()
    app.include_router(stripe_apple_pay.router)
    app.dependency_overrides[stripe_apple_pay.get_db] = lambda: db

    with TestClient(app) as cliente:
        resposta = cliente.request(metodo, f'{stripe_apple_pay.PREFIXO}/intent')

    assert resposta.status_code == 200
    assert resposta.json() == {'voltar': cfg.destino_cliente, 'conta': checkout.conta,
                               'chave_publica': cfg.chave_publica, 'status': 'ABERTO',
                               'valor': '14.40', 'valor_centavos': 1440, 'client_secret': None}
    chamar_stripe.assert_not_awaited()
    db.commit.assert_not_called()


def test_abrir_apple_pay_retoma_intent_autorizado(monkeypatch):
    monkeypatch.setenv('GATEWAY_PAGAMENTOS', 'MERCADO_PAGO')
    cfg = SimpleNamespace(chave_publica='pk_test_exemplo', destino_cliente='https://app.exemplo.com')
    checkout = SimpleNamespace(conta='acct_exemplo', valor=Decimal('10.00'), intent_id='pi_exemplo',
                               referencia='compra1', status='CAPTURANDO', producao=False,
                               vrtaxaclubbar=Decimal('0.20'))
    consultar = AsyncMock(return_value=_intent(checkout, 'requires_capture'))
    monkeypatch.setattr(stripe_apple_pay, '_configurar', lambda: cfg)
    monkeypatch.setattr(stripe_apple_pay, '_checkout_por_ticket', lambda *args: checkout)
    monkeypatch.setattr(stripe_connect, 'api', consultar)

    resultado = asyncio.run(stripe_apple_pay.consultar_configuracao(
        SimpleNamespace(method='GET'), Response(), Mock()))

    assert resultado['status'] == 'requires_capture'
    assert resultado['client_secret'] is None
    consultar.assert_awaited_once_with(cfg, 'GET', '/v1/payment_intents/pi_exemplo',
                                      conta=checkout.conta, params={'expand[]': 'latest_charge'})


@pytest.mark.parametrize(('percentual', 'centavos'), [('2', 20), ('3.75', 38), ('0', 0)])
def test_intent_direto_calcula_comissao_por_loja(monkeypatch, percentual, centavos):
    monkeypatch.setenv('GATEWAY_PAGAMENTOS', 'STRIPE')
    cfg = SimpleNamespace(chave_publica='pk_test_exemplo', destino_cliente='https://app.exemplo.com', producao=False)
    valor = Decimal('10.00')
    checkout = SimpleNamespace(referencia='compra1', conta='acct_exemplo', producao=False,
        valor=valor, vrtaxaclubbar=stripe_connect.comissao(valor, Decimal(percentual)),
        status='ABERTO', venda_id=None, intent_id=None, expira_em=stripe_apple_pay._agora().replace(year=2099))
    dados = _intent(checkout, 'requires_payment_method', comissao=centavos)
    criar = AsyncMock(return_value=dados)
    monkeypatch.setattr(stripe_apple_pay, '_configurar', lambda: cfg)
    monkeypatch.setattr(stripe_apple_pay, '_checkout_por_ticket', lambda *args: checkout)
    monkeypatch.setattr(stripe_connect, 'api', criar)

    db = Mock()
    app = FastAPI()
    app.include_router(stripe_apple_pay.router)
    app.dependency_overrides[stripe_apple_pay.get_db] = lambda: db
    with TestClient(app) as cliente:
        resposta = cliente.post(f'{stripe_apple_pay.PREFIXO}/autorizar')
        repeticao = cliente.post(f'{stripe_apple_pay.PREFIXO}/autorizar')

    assert resposta.status_code == 200
    assert repeticao.status_code == 200
    criacao, consulta = criar.await_args_list
    assert consulta.args == (cfg, 'GET', '/v1/payment_intents/pi_exemplo')
    assert criacao.args == (cfg, 'POST', '/v1/payment_intents')
    assert criacao.kwargs['conta'] == checkout.conta
    assert criacao.kwargs['dados']['amount'] == 1000
    assert criacao.kwargs['dados']['capture_method'] == 'manual'
    assert criacao.kwargs['dados']['allowed_payment_method_types[]'] == 'card'
    assert 'payment_method_types[]' not in criacao.kwargs['dados']
    assert criacao.kwargs['chave'] == 'clubbar-compra1-criar'
    assert criacao.kwargs['dados'].get('application_fee_amount', 0) == centavos


def _intent(checkout, status, *, comissao=20, carteira='apple_pay'):
    return {'id': 'pi_exemplo', 'currency': 'brl', 'livemode': False, 'capture_method': 'manual', 'amount': 1000,
            'application_fee_amount': comissao, 'metadata': {'clubbar_checkout': checkout.referencia},
            'status': status, 'amount_capturable': 1000, 'amount_received': 1000,
            'latest_charge': {'payment_method_details': {'card': {'wallet': {'type': carteira}}}}}


def test_apple_pay_stripe_bloqueia_novas_autorizacoes_apos_desativar_checkout(monkeypatch):
    monkeypatch.setenv('GATEWAY_PAGAMENTOS', 'MERCADO_PAGO')
    cfg = SimpleNamespace(chave_publica='pk_test_exemplo', destino_cliente='https://app.exemplo.com')
    checkout = SimpleNamespace(
        conta='acct_exemplo', valor=Decimal('10.00'), intent_id='pi_exemplo',
        referencia='compra1', status='ABERTO', producao=False,
        vrtaxaclubbar=Decimal('0.20'), expira_em=stripe_apple_pay._agora().replace(year=2099),
    )
    intent = {**_intent(checkout, 'requires_payment_method'), 'client_secret': 'segredo-teste'}
    consultar = AsyncMock(return_value=intent)
    monkeypatch.setattr(stripe_apple_pay, '_configurar', lambda: cfg)
    monkeypatch.setattr(stripe_apple_pay, '_checkout_por_ticket', lambda *args: checkout)
    monkeypatch.setattr(stripe_connect, 'api', consultar)
    db = Mock()
    usuario = {'role': 'cliente', 'sub': '9'}
    req = SimpleNamespace(method='POST')
    payload = stripe_apple_pay.IniciarIn(loja_id=2, cliente_id=9, valor_total_confirmado=10)

    with pytest.raises(HTTPException) as inicio:
        asyncio.run(stripe_apple_pay.iniciar(payload, Response(), db, usuario))
    assert inicio.value.status_code == 404
    with pytest.raises(HTTPException) as autorizacao:
        asyncio.run(stripe_apple_pay.preparar_intent(req, Response(), db))
    assert autorizacao.value.status_code == 409
    consultar.assert_not_awaited()
    db.add.assert_not_called()

    resultado = asyncio.run(stripe_apple_pay.consultar_configuracao(req, Response(), db))
    assert resultado['status'] == 'requires_payment_method'
    assert resultado['client_secret'] is None
    consultar.assert_awaited_once_with(cfg, 'GET', '/v1/payment_intents/pi_exemplo',
                                      conta=checkout.conta, params={'expand[]': 'latest_charge'})


def test_api_registra_codigo_e_id_stripe_sem_registrar_mensagem(monkeypatch, caplog):
    transporte = httpx.MockTransport(lambda _: httpx.Response(400, headers={'request-id': 'req_exemplo'},
        json={'error': {'code': 'parameter_unknown', 'message': 'tok_segredo_do_cliente'}}))
    cliente_http = httpx.AsyncClient
    monkeypatch.setattr(stripe_connect.httpx, 'AsyncClient', lambda **kwargs: cliente_http(transport=transporte, **kwargs))
    cfg = SimpleNamespace(chave_api='rk_test_exemplo')

    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(stripe_connect.api(cfg, 'POST', '/v1/payment_intents/pi_exemplo/capture'))

    assert 'Stripe POST /v1/payment_intents HTTP 400 codigo=parameter_unknown request_id=req_exemplo' in caplog.text
    assert 'tok_segredo_do_cliente' not in caplog.text
    assert 'pi_exemplo' not in caplog.text


@pytest.mark.parametrize(('http_status', 'erro', 'tenta_novamente'), [
    (400, {'type': 'idempotency_error'}, True),
    (400, {'type': 'invalid_request_error', 'code': 'idempotency_error'}, True),
    (409, {'type': 'idempotency_error', 'code': 'idempotency_key_in_use'}, False),
    (400, {'type': 'invalid_request_error', 'code': 'parameter_unknown'}, False),
])
def test_chave_nova_so_para_conflito_com_parametros_antigos(monkeypatch, http_status, erro, tenta_novamente):
    checkout = SimpleNamespace(referencia='compra1', conta='acct_exemplo', valor=Decimal('10'),
                               vrtaxaclubbar=Decimal('0.20'))
    request = httpx.Request('POST', 'https://api.stripe.com/v1/payment_intents')
    falha = httpx.HTTPStatusError('Stripe rejeitou a chamada', request=request,
        response=httpx.Response(http_status, request=request, json={'error': erro}))
    criar = AsyncMock(side_effect=[falha, {'id': 'pi_exemplo', 'status': 'requires_payment_method'}])
    monkeypatch.setattr(stripe_connect, 'api', criar)

    if tenta_novamente:
        assert asyncio.run(stripe_apple_pay._criar_intent(Mock(), checkout))['id'] == 'pi_exemplo'
        assert [c.kwargs['chave'] for c in criar.await_args_list] == [
            'clubbar-compra1-criar', 'clubbar-compra1-criar-v2',
        ]
        assert criar.await_args_list[0].kwargs['dados'] == criar.await_args_list[1].kwargs['dados']
    else:
        with pytest.raises(httpx.HTTPStatusError):
            asyncio.run(stripe_apple_pay._criar_intent(Mock(), checkout))
        criar.assert_awaited_once()


@pytest.mark.parametrize('carteira', ['google_pay', None])
def test_captura_recusa_autorizacao_de_outro_meio(carteira):
    checkout = SimpleNamespace(referencia='compra1', producao=False, intent_id='pi_exemplo',
                               vrtaxaclubbar=Decimal('0.20'), valor=Decimal('10'))
    with pytest.raises(HTTPException) as erro:
        stripe_apple_pay._validar_captura(_intent(checkout, 'requires_capture', carteira=carteira), checkout)
    assert erro.value.status_code == 409


def test_confirmacao_repete_sem_capturar_ou_gerar_nova_venda(monkeypatch):
    checkout = SimpleNamespace(referencia='compra1', producao=False, conta='acct_exemplo', intent_id='pi_exemplo',
                               vrtaxaclubbar=Decimal('0.20'), valor=Decimal('10'), carrinho_id=1,
                               venda_id=None, status='CAPTURANDO')
    db, cfg = Mock(), Mock()
    consultar = AsyncMock(side_effect=[_intent(checkout, 'requires_capture'), _intent(checkout, 'succeeded')])

    async def captura_sem_bloqueio(*args, **kwargs):
        db.commit.assert_called_once()

    capturar = AsyncMock(side_effect=captura_sem_bloqueio)
    vender = AsyncMock(return_value={'venda_id': 3})
    monkeypatch.setattr(stripe_apple_pay, '_consultar_intent', consultar)
    monkeypatch.setattr(stripe_apple_pay, '_carrinho_travado', Mock())
    monkeypatch.setattr(stripe_connect, 'api', capturar)
    monkeypatch.setattr(venda_gateway_service, 'criar_venda_paga_por_carrinho_gateway', vender)
    monkeypatch.setattr('app.routers.pagamentos._enviar_confirmacao_produtos_sem_bloquear', Mock())
    assert asyncio.run(stripe_apple_pay._processar(db, cfg, checkout)) == {'status': 'PAGO'}
    assert asyncio.run(stripe_apple_pay._processar(db, cfg, checkout)) == {'status': 'PAGO'}
    capturar.assert_awaited_once()
    vender.assert_awaited_once()
    assert capturar.call_args.kwargs['dados'] == {'amount_to_capture': 1000, 'application_fee_amount': 20}
    assert capturar.call_args.kwargs['conta'] == checkout.conta
    assert checkout.venda_id == 3


def test_situacao_mostra_venda_confirmada_pelo_webhook_sem_processar_pagamento(monkeypatch):
    cfg = SimpleNamespace(origem='https://api.exemplo.com', destino_cliente='https://app.exemplo.com',
                          segredo='exemplo' * 6, producao=False)
    checkout = SimpleNamespace(referencia='compra1', metodo='APPLE_PAY', producao=False, status='ABERTO', venda_id=None)
    db = Mock()
    db.get.return_value = checkout
    api_stripe = AsyncMock()
    processar = AsyncMock()
    monkeypatch.setattr(stripe_apple_pay, '_configurar', lambda: cfg)
    monkeypatch.setattr(stripe_connect, 'api', api_stripe)
    monkeypatch.setattr(stripe_apple_pay, '_processar', processar)
    app = FastAPI()
    app.include_router(stripe_apple_pay.router)
    app.dependency_overrides[stripe_apple_pay.get_db] = lambda: db
    cliente = TestClient(app, base_url=cfg.origem)
    rota = f'{stripe_apple_pay.PREFIXO}/situacao'
    headers = {'Authorization': f'Bearer {stripe_apple_pay._ticket(cfg, checkout)}'}

    assert cliente.get(rota).status_code == 403
    db.get.assert_not_called()
    for estado, esperado in [('ABERTO', 'PENDENTE'), ('CAPTURANDO', 'PENDENTE'),
                             ('PAGO', 'PAGO'), ('CANCELADO', 'CANCELADO')]:
        checkout.status = estado
        checkout.venda_id = 15 if estado == 'PAGO' else None
        resposta = cliente.get(rota, headers=headers)
        assert resposta.status_code == 200
        dados = {'status': esperado}
        if estado == 'PAGO':
            dados['url_sucesso'] = 'https://app.exemplo.com/?pagamento=stripe_apple_pay&referencia=compra1'
        assert resposta.json() == dados
        assert resposta.headers['cache-control'] == 'no-store'

    checkout.producao = True
    assert cliente.get(rota, headers=headers).status_code == 404
    api_stripe.assert_not_awaited()
    processar.assert_not_awaited()
    db.refresh.assert_not_called()
    db.commit.assert_not_called()


def test_retorno_do_client_exige_a_venda_paga_na_conta_do_comprador(monkeypatch):
    referencia = 'cafe' * 8
    checkout = SimpleNamespace(metodo='APPLE_PAY', producao=False, cliente_id=9, loja_id=2, status='ABERTO', venda_id=15)
    venda = SimpleNamespace(venda_id=15, cliente_id=9, loja_id=2, sitvenda='PENDENTE')
    usuario = {'role': 'cliente', 'sub': '42'}
    db = Mock()
    db.get.side_effect = lambda modelo, _: checkout if modelo is stripe_apple_pay.CheckoutStripe else venda
    gateway = AsyncMock()
    monkeypatch.setattr(stripe_apple_pay, '_configurar', lambda: SimpleNamespace(producao=False))
    monkeypatch.setattr(stripe_connect, 'api', gateway)
    monkeypatch.setattr('app.routers.pagamentos._valor_cashback_gerado', lambda _db, _venda: 0.75)
    app = FastAPI()
    app.include_router(stripe_apple_pay.router)
    app.dependency_overrides[stripe_apple_pay.get_db] = lambda: db
    app.dependency_overrides[stripe_apple_pay.get_usuario_logado] = lambda: usuario
    cliente = TestClient(app)
    rota = f'{stripe_apple_pay.PREFIXO}/retorno-cliente'

    assert cliente.get(rota, params={'referencia': 'sem-referencia'}).status_code == 422
    assert cliente.get(rota, params={'referencia': referencia}).status_code == 403
    usuario['sub'] = '9'
    assert cliente.get(rota, params={'referencia': referencia}).status_code == 409
    checkout.status = 'PAGO'
    assert cliente.get(rota, params={'referencia': referencia}).status_code == 409
    venda.sitvenda = 'PAGA'
    resposta = cliente.get(rota, params={'referencia': referencia})
    assert resposta.status_code == 200
    assert resposta.headers['cache-control'] == 'no-store'
    assert resposta.json() == {'status': 'PAGO', 'loja_id': 2, 'cashback_gerado': 0.75}
    checkout.producao = True
    assert cliente.get(rota, params={'referencia': referencia}).status_code == 404
    gateway.assert_not_awaited()
    db.commit.assert_not_called()


def test_client_recupera_venda_confirmada_depois_que_o_iframe_fecha(monkeypatch):
    referencia = 'cafe' * 8
    cfg = SimpleNamespace(producao=True, destino_cliente='https://app.exemplo.com')
    checkout = SimpleNamespace(referencia=referencia, metodo='APPLE_PAY', producao=True, cliente_id=9, status='ABERTO', venda_id=None)
    db = Mock()
    db.get.return_value = checkout
    processar = AsyncMock()
    gateway = AsyncMock()
    monkeypatch.setattr(stripe_apple_pay, '_configurar', lambda: cfg)
    monkeypatch.setattr(stripe_apple_pay, '_processar', processar)
    monkeypatch.setattr(stripe_connect, 'api', gateway)
    app = FastAPI()
    app.include_router(stripe_apple_pay.router)
    app.dependency_overrides[stripe_apple_pay.get_db] = lambda: db
    rota = f'{stripe_apple_pay.PREFIXO}/situacao-cliente'
    params = {'referencia': referencia}
    cliente = TestClient(app)

    assert cliente.get(rota, params=params).status_code == 403
    usuario = {'role': 'cliente', 'sub': '42'}
    app.dependency_overrides[stripe_apple_pay.get_usuario_logado] = lambda: usuario
    assert cliente.get(rota, params=params).status_code == 403
    usuario['sub'] = '9'
    assert cliente.get(rota, params=params).json() == {'status': 'PENDENTE'}

    checkout.venda_id = 277
    checkout.status = 'PAGO'
    resposta = cliente.get(rota, params=params)
    assert resposta.json() == {'status': 'PAGO', 'url_sucesso':
        f'https://app.exemplo.com/?pagamento=stripe_apple_pay&referencia={referencia}'}
    assert resposta.headers['cache-control'] == 'no-store'
    processar.assert_not_awaited()
    gateway.assert_not_awaited()
    db.commit.assert_not_called()


def test_webhook_exige_assinatura_do_conteudo_integral():
    body, segredo = b'{"livemode":false}', 'whsec_ficticio'
    timestamp = str(int(time.time()))
    hash_stripe = hmac.new(segredo.encode(), timestamp.encode() + b'.' + body, hashlib.sha256).hexdigest()
    assinatura = f't={timestamp},v1={hash_stripe}'
    assert stripe_apple_pay._evento_webhook(body, assinatura, segredo) == {'livemode': False}
    with pytest.raises(HTTPException) as erro:
        stripe_apple_pay._evento_webhook(b'{"livemode":true}', assinatura, segredo)
    assert erro.value.status_code == 400


def test_oauth_preserva_loja_e_titular_na_mesma_sessao(monkeypatch):
    cfg = SimpleNamespace(origem='https://api.exemplo.com', client_id='ca_exemplo', segredo='exemplo' * 6)
    monkeypatch.setattr(onboarding, '_configurar', lambda: cfg)
    app = FastAPI()
    app.include_router(onboarding.router)
    cliente = TestClient(app, base_url=cfg.origem)
    ticket = onboarding._estado(cfg, {'tipo': 'inicio', 'loja': 2, 'titular': 15, 'sub': '3'})
    rota = '/stripe-connect/lojas/autorizar'

    assert cliente.post(rota, content=ticket, headers={'Origin': 'https://exemplo.org'}).status_code == 403
    sessao = cliente.post(rota, content=ticket, headers={'Origin': cfg.origem})
    assert sessao.status_code == 200
    url = urlsplit(sessao.json()['url'])
    assert (url.scheme, url.netloc) == ('https', 'connect.stripe.com')
    params = parse_qs(url.query)
    state = params['state'][0]
    assert cliente.cookies.get(onboarding.COOKIE) == state
    claims = onboarding._ler_estado(cfg, state, 'oauth')
    assert (claims['loja'], claims['titular'], claims['sub']) == (2, 15, '3')


@pytest.mark.parametrize('ja_cadastrado', [False, True])
def test_cadastro_do_dominio_usa_a_conta_conectada_sem_recriar(monkeypatch, ja_cadastrado):
    conta = 'acct_exemplo123'
    nome = 'app.clubbar.com.br'
    cfg = SimpleNamespace(producao=True)
    registrado = {'id': 'pmd_cliente', 'domain_name': nome, 'enabled': True, 'livemode': True,
                  'apple_pay': {'status': 'active'}}
    respostas = [{'data': [registrado] if ja_cadastrado else []}]
    if not ja_cadastrado:
        respostas.append({**registrado, 'apple_pay': {'status': 'inactive'}})
        respostas.append(registrado)
    api = AsyncMock(side_effect=respostas)
    monkeypatch.setattr(stripe_connect, 'api', api)

    assert asyncio.run(stripe_connect.registrar_dominio_pagamento(cfg, conta, nome)) == registrado
    assert api.await_args_list[0].kwargs == {'conta': conta, 'params': {'domain_name': nome}}
    if ja_cadastrado:
        api.assert_awaited_once()
    else:
        assert api.await_args_list[1].args[1:] == ('POST', '/v1/payment_method_domains')
        assert api.await_args_list[1].kwargs == {'conta': conta, 'dados': {'domain_name': nome},
                                                'chave': f'clubbar-dominio-{nome}'}
        assert api.await_args_list[2].args[1:] == ('POST', '/v1/payment_method_domains/pmd_cliente/validate')
        assert api.await_args_list[2].kwargs == {'conta': conta}


def test_cadastro_automatico_respeita_dominio_desativado(monkeypatch):
    nome = 'app.clubbar.com.br'
    cfg = SimpleNamespace(producao=True)
    api = AsyncMock(return_value={'data': [{'id': 'pmd_cliente', 'livemode': True,
                                          'domain_name': nome, 'enabled': False}]})
    monkeypatch.setattr(stripe_connect, 'api', api)

    with pytest.raises(HTTPException) as erro:
        asyncio.run(stripe_connect.registrar_dominio_pagamento(cfg, 'acct_exemplo123', nome))
    assert erro.value.status_code == 409
    api.assert_awaited_once()


@pytest.mark.parametrize('stripe_tem_falha_transitoria', [False, True])
def test_oauth_cadastra_dominio_do_checkout_depois_de_salvar_o_vinculo(monkeypatch, stripe_tem_falha_transitoria):
    cfg = SimpleNamespace(origem='https://api.exemplo.com', dominio_cliente='app.clubbar.com.br',
                          segredo='exemplo' * 6, chave_oauth='rk_live_exemplo', producao=True)
    conta = 'acct_exemplo123'
    loja = SimpleNamespace(loja_id=50, titularfinanceiro_id=15)
    db = Mock()
    db.get.return_value = SimpleNamespace(organizacao_id=1, loja_id=50, dscargo='ADMIN')
    cliente_stripe = httpx.AsyncClient
    transporte = httpx.MockTransport(lambda req: httpx.Response(200, json={
        'stripe_user_id': conta, 'livemode': True, 'scope': 'read_write',
    }))
    monkeypatch.setattr(onboarding.httpx, 'AsyncClient', lambda **kwargs: cliente_stripe(transport=transporte))
    monkeypatch.setattr(onboarding, '_configurar', lambda: cfg)
    monkeypatch.setattr(onboarding, '_loja_gerenciada', lambda *args, **kwargs: loja)
    monkeypatch.setattr(stripe_connect, 'vinculo', Mock(return_value=None))
    monkeypatch.setattr(stripe_connect, 'titular_ativo', Mock(return_value=True))
    monkeypatch.setattr(stripe_connect, 'conta_stripe', AsyncMock(return_value={'country': 'BR', 'type': 'standard'}))
    cadastro = AsyncMock()

    async def registrar(*args):
        db.commit.assert_called_once()
        if stripe_tem_falha_transitoria and cadastro.await_count == 1:
            raise httpx.ReadTimeout('falha transitória simulada')

    cadastro.side_effect = registrar
    monkeypatch.setattr(stripe_connect, 'registrar_dominio_pagamento', cadastro)
    app = FastAPI()
    app.include_router(onboarding.router)
    app.dependency_overrides[onboarding.get_db] = lambda: db
    cliente = TestClient(app, base_url=cfg.origem)
    state = onboarding._estado(cfg, {'tipo': 'oauth', 'loja': 50, 'titular': 15, 'sub': '3'})
    cliente.cookies.set(onboarding.COOKIE, state)

    resposta = cliente.get('/stripe-connect/lojas/callback', params={'state': state, 'code': 'autorizacao_simulada'})

    assert resposta.status_code == 200
    assert 'Conta Stripe vinculada' in resposta.text
    assert cadastro.await_count == (2 if stripe_tem_falha_transitoria else 1)
    assert all(chamada.args == (cfg, conta, cfg.dominio_cliente) for chamada in cadastro.await_args_list)
    vinculo = db.merge.call_args.args[0]
    assert vinculo.conectada and vinculo.conta == conta and vinculo.dominio_id is None


def test_sincronizar_dominio_de_outra_loja_nao_habilita_apple_pay(monkeypatch):
    cfg = SimpleNamespace(producao=True, pagamentos=True, dominio_cliente='app.clubbar.com.br')
    loja = SimpleNamespace(loja_id=50, vrtaxaprod=Decimal('2'))
    vinculo = SimpleNamespace(conta='acct_exemplo123', dominio_id='pmd_api')
    db = Mock()
    monkeypatch.setenv('STRIPE_CONNECT_CHECKOUT_LOJA_PILOTO', '2')
    monkeypatch.setattr(onboarding, '_loja_gerenciada', lambda *args: loja)
    monkeypatch.setattr(stripe_connect, 'config', lambda: cfg)
    monkeypatch.setattr(stripe_connect, 'titular_ativo', lambda *args: True)
    monkeypatch.setattr(stripe_connect, 'vinculo', lambda *args: vinculo)
    monkeypatch.setattr(stripe_connect, 'conta_stripe', AsyncMock())
    monkeypatch.setattr(stripe_connect, 'conta_pronta', lambda _: True)
    monkeypatch.setattr(stripe_connect, 'buscar_dominio_pagamento', AsyncMock(return_value={
        'id': 'pmd_cliente', 'domain_name': cfg.dominio_cliente, 'enabled': True,
        'livemode': True, 'apple_pay': {'status': 'active'},
    }))
    registrar = AsyncMock()
    monkeypatch.setattr(stripe_connect, 'registrar_dominio_pagamento', registrar)

    assert asyncio.run(onboarding.sincronizar_dominio_checkout(50, db, {})) == {
        'dominio_checkout': cfg.dominio_cliente, 'dominio_checkout_situacao': 'ATIVO',
    }
    situacao = asyncio.run(onboarding.consultar(50, db, {}))
    assert situacao['dominio_checkout_situacao'] == 'ATIVO'
    assert not situacao['apple_pay'] and not situacao['pode_ativar']
    assert vinculo.dominio_id == 'pmd_api'
    db.commit.assert_not_called()
    registrar.assert_awaited_once_with(cfg, vinculo.conta, cfg.dominio_cliente)


def test_piloto_aparece_so_na_loja_e_para_o_cliente_configurados(monkeypatch):
    monkeypatch.setenv('GATEWAY_PAGAMENTOS', 'STRIPE')
    monkeypatch.setenv('STRIPE_CONNECT_CHECKOUT_LOJA_PILOTO', '2')
    monkeypatch.setenv('STRIPE_CONNECT_CHECKOUT_CLIENTE_PILOTO', '10')
    monkeypatch.setattr(stripe_connect, 'config', lambda: SimpleNamespace(pagamentos=True))
    monkeypatch.setattr(stripe_apple_pay, '_conta_loja', lambda *args: object())
    assert stripe_apple_pay.disponivel(Mock(), SimpleNamespace(loja_id=2), {'role': 'cliente', 'sub': '10'})
    assert not stripe_apple_pay.disponivel(Mock(), SimpleNamespace(loja_id=3), {'role': 'cliente', 'sub': '10'})
    assert not stripe_apple_pay.disponivel(Mock(), SimpleNamespace(loja_id=2), {'role': 'cliente', 'sub': '11'})


def test_piloto_por_loja_disponivel_a_todos_os_clientes_logados(monkeypatch):
    monkeypatch.setenv('GATEWAY_PAGAMENTOS', 'STRIPE')
    monkeypatch.setenv('STRIPE_CONNECT_CHECKOUT_LOJA_PILOTO', '2')
    monkeypatch.delenv('STRIPE_CONNECT_CHECKOUT_CLIENTE_PILOTO', raising=False)
    monkeypatch.setattr(stripe_connect, 'config', lambda: SimpleNamespace(pagamentos=True))
    monkeypatch.setattr(stripe_apple_pay, '_conta_loja', lambda *args: object())
    loja = SimpleNamespace(loja_id=2)

    for cliente_id in ('26', '11'):
        assert stripe_apple_pay.disponivel(Mock(), loja, {'role': 'cliente', 'sub': cliente_id})
    assert not stripe_apple_pay.disponivel(Mock(), loja, {'role': 'cliente'})
    assert not stripe_apple_pay.disponivel(Mock(), loja, {'role': 'usuario', 'sub': '11'})
    assert not stripe_apple_pay.disponivel(Mock(), SimpleNamespace(loja_id=3), {'role': 'cliente', 'sub': '11'})


def test_apple_pay_pode_ser_liberado_em_mais_de_uma_loja(monkeypatch):
    monkeypatch.setenv('GATEWAY_PAGAMENTOS', 'STRIPE')
    monkeypatch.setenv('STRIPE_CONNECT_CHECKOUT_LOJA_PILOTO', '1, 2')
    monkeypatch.delenv('STRIPE_CONNECT_CHECKOUT_CLIENTE_PILOTO', raising=False)
    monkeypatch.setattr(stripe_connect, 'config', lambda: SimpleNamespace(pagamentos=True))
    monkeypatch.setattr(stripe_apple_pay, '_conta_loja', lambda *args: object())
    cliente = {'role': 'cliente', 'sub': '11'}

    assert stripe_apple_pay.disponivel(Mock(), SimpleNamespace(loja_id=1), cliente)
    assert stripe_apple_pay.disponivel(Mock(), SimpleNamespace(loja_id=2), cliente)
    assert not stripe_apple_pay.disponivel(Mock(), SimpleNamespace(loja_id=3), cliente)
