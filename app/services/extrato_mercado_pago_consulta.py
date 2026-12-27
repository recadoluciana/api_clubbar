from datetime import date

import httpx
from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.config import MERCADO_PAGO_API_BASE_URL
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.lojamercadopago import LojaMercadoPago
from app.services.extrato_mercado_pago_point import (
    LinhaExtrato, VinculoCaixa, completar_dados_financeiros_point,
    pagamentos_presenciais_sem_checkout, vendas_point_confirmadas,
)
from app.services.mercado_pago_diagnostico import registrar_erro_mercado_pago
from app.services.mercado_pago_point import ORDER_ID, PAGAMENTO


async def buscar_linhas_extrato(
    db: Session, *, token: str, conta: LojaMercadoPago, inicio: date, fim: date,
    filtro_lojas, caixas: dict[tuple[str, str], list[VinculoCaixa]] | None = None,
    lojas_permitidas: set[int] | None = None,
) -> list[LinhaExtrato]:
    """Consulta os pagamentos conciliados e completa os dados das vendas na Point."""
    pagamentos_loja = []
    ids_exibidos = set()
    checkouts_exibidos = set()
    try:
        cursor = 0
        async with httpx.AsyncClient(timeout=25) as cliente:
            while True:
                resposta = await cliente.get(
                    f'{MERCADO_PAGO_API_BASE_URL}/v1/payments/search',
                    headers={'Authorization': f'Bearer {token}'},
                    params={'sort': 'date_created', 'criteria': 'desc', 'range': 'date_created',
                            'begin_date': f'{inicio.isoformat()}T00:00:00.000-03:00',
                            'end_date': f'{fim.isoformat()}T23:59:59.999-03:00',
                            'limit': 50, 'offset': cursor},
                )
                if resposta.is_error:
                    registrar_erro_mercado_pago('extrato_mercado_pago', resposta)
                    raise HTTPException(502, 'Não foi possível consultar os pagamentos no Mercado Pago.')
                dados = resposta.json()
                itens = [item for item in dados.get('results', []) if isinstance(item, dict)]
                ids = [str(item.get('id')) for item in itens if item.get('id')]
                refs = [str(item.get('external_reference')) for item in itens if item.get('external_reference')]
                ordens = [str((item.get('order') or {}).get('id') or '') for item in itens if isinstance(item.get('order'), dict)]
                ordens_point = [ordem for ordem in ordens if ORDER_ID.fullmatch(ordem)]
                if ids or refs or ordens_point:
                    condicoes = []
                    if ids:
                        condicoes.append(CheckoutMercadoPago.payment_id.in_(ids))
                    if refs:
                        condicoes.append(CheckoutMercadoPago.external_reference.in_(refs))
                    if ordens_point:
                        condicoes.append(CheckoutMercadoPago.preference_id.in_(ordens_point))
                    checkouts = db.query(CheckoutMercadoPago).filter(
                        filtro_lojas, CheckoutMercadoPago.lojamercadopago_id == conta.lojamercadopago_id, or_(*condicoes),
                    ).all()
                    por_id = {str(c.payment_id): c for c in checkouts if c.payment_id}
                    por_ref = {str(c.external_reference): c for c in checkouts if c.external_reference}
                    por_ordem = {c.preference_id: c for c in checkouts if getattr(c, 'preference_id', None) in ordens_point}
                    nao_vinculados = []
                    for item in itens:
                        pagamento_id = str(item.get('id') or '')
                        if pagamento_id in ids_exibidos:
                            continue
                        ordem = item.get('order') if isinstance(item.get('order'), dict) else {}
                        checkout = (por_id.get(pagamento_id) or por_ref.get(str(item.get('external_reference') or ''))
                                    or por_ordem.get(str(ordem.get('id') or '')))
                        if checkout:
                            tipo = 'INGRESSO' if checkout.reserva_ingresso_id and not checkout.carrinho_id else 'PRODUTO' if checkout.carrinho_id and not checkout.reserva_ingresso_id else None
                            pagamentos_loja.append(LinhaExtrato(
                                item, getattr(checkout, 'loja_id', None), tipo, checkout,
                                presencial=getattr(checkout, 'metodo_solicitado', None) == PAGAMENTO,
                            ))
                            if pagamento_id:
                                ids_exibidos.add(pagamento_id)
                            checkouts_exibidos.add(getattr(checkout, 'checkout_mercadopago_id', None))
                        elif caixas:
                            nao_vinculados.append(item)
                    for linha in pagamentos_presenciais_sem_checkout(db, nao_vinculados, conta, caixas or {}, lojas_permitidas or set()):
                        pagamento_id = str(linha.pagamento['id'])
                        if pagamento_id not in ids_exibidos:
                            pagamentos_loja.append(linha)
                            ids_exibidos.add(pagamento_id)
                cursor += len(itens)
                if not itens or cursor >= int((dados.get('paging') or {}).get('total') or 0):
                    break
                if cursor >= 10000:
                    raise HTTPException(422, 'O período possui muitos pagamentos. Selecione um período menor.')
    except (httpx.RequestError, ValueError) as exc:
        raise HTTPException(502, 'Não foi possível consultar os pagamentos no Mercado Pago.') from exc
    if conta.mercadopago_user_id:
        pagamentos_loja.extend(vendas_point_confirmadas(
            db, conta.lojamercadopago_id, filtro_lojas, inicio, fim, checkouts_exibidos,
        ))
        pagamentos_loja = await completar_dados_financeiros_point(
            pagamentos_loja, token=token, recebedor=str(conta.mercadopago_user_id),
        )
    return pagamentos_loja
