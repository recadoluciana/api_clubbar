"""Diagnóstico somente de leitura para contas de teste do Mercado Pago.

Variáveis: MP_TESTE_TOKEN_CLUBBAR, MP_TESTE_TOKEN_VENDEDOR e
MP_TESTE_CUSTOMER_ID. Não acessa o banco nem cria pagamentos.
"""
import os
import re
import sys

import httpx

BASE = 'https://api.mercadopago.com'


def verificar(client, token_clubbar, token_vendedor, customer_id):
    if not all((token_clubbar, token_vendedor, customer_id)):
        raise ValueError('Informe as três variáveis de ambiente do diagnóstico.')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', customer_id):
        raise ValueError('Identificador de cliente inválido.')

    def get(path, token):
        return client.get(BASE + path, headers={'Authorization': f'Bearer {token}'})

    identidades = []
    for token in (token_clubbar, token_vendedor):
        resposta = get('/users/me', token)
        if resposta.status_code != 200:
            raise ValueError('Não foi possível validar as duas contas de teste.')
        identidade = resposta.json()
        if not isinstance(identidade, dict) or 'test_user' not in (identidade.get('tags') or []) or not identidade.get('id'):
            raise ValueError('As duas credenciais devem pertencer a usuários de teste.')
        identidades.append(str(identidade['id']))
    if identidades[0] == identidades[1]:
        raise ValueError('Clubbar e vendedor devem ser contas de teste diferentes.')

    path = f'/v1/customers/{customer_id}/cards'
    central = get(path, token_clubbar)
    if central.status_code != 200 or not isinstance(central.json(), list):
        raise ValueError('A conta Clubbar de teste não conseguiu listar esse cliente.')
    if not central.json():
        raise ValueError('O cliente da conta Clubbar de teste não tem cartão salvo.')
    vendedor = get(path, token_vendedor)
    print(f'Conta central: cartão salvo encontrado. Consulta do vendedor: HTTP {vendedor.status_code}.')
    if vendedor.status_code == 200 and isinstance(vendedor.json(), list):
        print('O vendedor conseguiu consultar a lista. Isso não comprova tokenização nem pagamento com split.')
    else:
        print('A consulta do vendedor não confirmou acesso. Isso não comprova, por si só, que o pagamento é impossível.')


def main():
    if os.getenv('APP_ENV', '').lower() not in {'development', 'test', 'testing'}:
        raise ValueError('Defina APP_ENV como development, test ou testing.')
    with httpx.Client(timeout=20, follow_redirects=False) as client:
        verificar(client, os.getenv('MP_TESTE_TOKEN_CLUBBAR', ''),
                  os.getenv('MP_TESTE_TOKEN_VENDEDOR', ''),
                  os.getenv('MP_TESTE_CUSTOMER_ID', ''))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, httpx.HTTPError):
        print('Não foi possível concluir o diagnóstico; confira as contas e a conexão.', file=sys.stderr)
        sys.exit(1)
