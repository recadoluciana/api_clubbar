"""Cria uma estrutura de relatório; não altera automaticamente as variáveis."""

import argparse
import os
import sys

import httpx

from app.services.relatorio_split_estrutura import criar_estrutura


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--criar', action='store_true', help='Cria a estrutura no Mercado Pago')
    args = parser.parse_args()
    if not args.criar:
        parser.error('Informe --criar para criar a estrutura explicitamente.')
    token = os.getenv('MERCADO_PAGO_REPORT_ACCESS_TOKEN', '').strip()
    if not token:
        print('MERCADO_PAGO_REPORT_ACCESS_TOKEN não configurado.', file=sys.stderr)
        return 1
    try:
        with httpx.Client(timeout=35) as client:
            status, identificador, request_id = criar_estrutura(token, client)
    except (httpx.RequestError, ValueError):
        print('Não foi possível confirmar a criação da estrutura.', file=sys.stderr)
        return 1
    print(f'Mercado Pago HTTP {status}; x-request-id: {request_id or "não informado"}')
    if identificador is None:
        print('A estrutura não foi criada.', file=sys.stderr)
        return 1
    print(f'Estrutura criada: {identificador}')
    print('Configure esse identificador em MERCADO_PAGO_REPORT_STRUCTURE_ID.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
