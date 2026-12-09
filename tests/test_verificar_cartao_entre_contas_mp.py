import httpx
import pytest

from scripts.verificar_cartao_entre_contas_mp import verificar


def cliente(tags_vendedor=None):
    chamadas = []

    def handler(request):
        chamadas.append((request.method, request.url.path))
        vendedor = request.headers['Authorization'] == 'Bearer vendedor'
        if request.url.path == '/users/me':
            return httpx.Response(200, json={
                'id': 2 if vendedor else 1,
                'tags': (tags_vendedor if tags_vendedor is not None else ['test_user']) if vendedor else ['test_user'],
            })
        return httpx.Response(403 if vendedor else 200, json=[] if vendedor else [{'id': 'cartao'}])

    return httpx.Client(transport=httpx.MockTransport(handler)), chamadas


def test_consulta_apenas_com_contas_de_teste(capsys):
    client, chamadas = cliente()
    with client:
        verificar(client, 'central', 'vendedor', 'cliente-1')
    assert all(metodo == 'GET' for metodo, _ in chamadas)
    assert 'HTTP 403' in capsys.readouterr().out


def test_bloqueia_conta_real_antes_de_consultar_cartoes():
    client, chamadas = cliente(tags_vendedor=[])
    with client, pytest.raises(ValueError):
        verificar(client, 'central', 'vendedor', 'cliente-1')
    assert all(path == '/users/me' for _, path in chamadas)
