from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal

import httpx
from fastapi import HTTPException
from sqlalchemy import exists, func
from sqlalchemy.orm import Session

from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.cliente import Cliente
from app.models.itvenda import ItVenda
from app.models.lojamercadopago import LojaMercadoPago
from app.models.produto import Produto
from app.models.venda import Venda
from app.services.extrato_mercado_pago_consulta import buscar_linhas_extrato
from app.services.extrato_mercado_pago_service import resumir_vendas_pagamentos
from app.services.mercado_pago_service import obter_token_loja
from app.utils.datetime_utils import FUSO_BRASIL, iso_utc


async def _liquidos_mercado_pago(
    db: Session, organizacao_id: int, loja_id: int, vendas, inicio: date, fim: date,
    credencial_atual: tuple[str, LojaMercadoPago] | None = None,
) -> dict[int, float]:
    checkout = CheckoutMercadoPago
    filtro = (checkout.loja_id == loja_id) & (checkout.venda_id.in_(vendas))
    if credencial_atual is None:
        contas = [conta_id for conta_id, in db.query(checkout.lojamercadopago_id).filter(
            filtro, checkout.lojamercadopago_id.isnot(None),
        ).distinct().all()]
    else:
        contas = [credencial_atual[1].lojamercadopago_id]
    por_venda = defaultdict(dict)
    for conta_id in contas:
        try:
            token, conta = credencial_atual or await obter_token_loja(db, loja_id, lojamercadopago_id=conta_id)
            if conta.organizacao_id != organizacao_id or not conta.mercadopago_user_id:
                continue
            linhas = await buscar_linhas_extrato(
                db, token=token, conta=conta, inicio=inicio, fim=fim, filtro_lojas=filtro,
            )
        except (HTTPException, httpx.HTTPError, ValueError):
            # Falhas no gateway não devem ocultar as vendas e os itens da loja.
            continue
        for linha in linhas:
            pagamento_id = linha.pagamento.get('id')
            if linha.checkout is not None and pagamento_id:
                por_venda[linha.checkout.venda_id][str(pagamento_id)] = linha.pagamento

    liquidos = {}
    for venda_id, pagamentos in por_venda.items():
        pagos = [pagamento for pagamento in pagamentos.values() if pagamento.get('status') == 'approved']
        if pagos:
            liquido = resumir_vendas_pagamentos(pagos)['liquido']
            if liquido is not None:
                liquidos[venda_id] = liquido
    return liquidos


def _situacao_item(item: ItVenda, agora: datetime) -> str:
    if item.sititvenda != 'ATIVO':
        return item.sititvenda
    if item.identregaitvenda == 'SIM':
        return 'ENTREGUE'
    if ((item.dtexpiraevento is not None and item.dtexpiraevento <= agora)
            or (item.dtexpiraitvenda is not None and item.dtexpiraitvenda < agora.date())):
        return 'EXPIRADO'
    return 'PENDENTE'


def _itens_por_venda(db: Session, vendas: list[int]) -> dict[int, list[dict]]:
    if not vendas:
        return {}
    agora = datetime.now(FUSO_BRASIL).replace(tzinfo=None)
    grupos = defaultdict(dict)
    rows = db.query(ItVenda, Produto.nmproduto).outerjoin(
        Produto, Produto.produto_id == ItVenda.produto_id,
    ).filter(ItVenda.venda_id.in_(vendas), ItVenda.tipoitem == 'PRODUTO').order_by(ItVenda.itvenda_id).all()
    for item, nome in rows:
        situacao = _situacao_item(item, agora)
        chave = item.produto_id, item.vrunititvenda, situacao
        grupo = grupos[item.venda_id].setdefault(chave, {
            'produto': nome or 'Produto', 'quantidade': 0, 'situacao': situacao,
            'preco_unitario': float(item.vrunititvenda),
        })
        grupo['quantidade'] += int(item.qtitvenda or 0)
        grupo['total'] = float(item.vrunititvenda * grupo['quantidade'])
    return {venda_id: list(itens.values()) for venda_id, itens in grupos.items()}


async def consultar_vendas_produtos(
    db: Session, *, organizacao_id: int, loja_id: int, inicio: date, fim: date,
    limite: int, offset: int, pode_ver_liquido: bool, somente_conta_atual: bool = False,
) -> dict:
    vendas = db.query(Venda).filter(
        Venda.organizacao_id == organizacao_id, Venda.loja_id == loja_id,
        Venda.tipovenda == 'PRODUTO', Venda.sitvenda == 'PAGA', Venda.totalvenda > 0,
        Venda.dtcriacao >= datetime.combine(inicio, time.min),
        Venda.dtcriacao < datetime.combine(fim + timedelta(days=1), time.min),
    )
    credencial_atual = None
    if somente_conta_atual:
        credencial_atual = await obter_token_loja(db, loja_id)
        conta = credencial_atual[1]
        if conta.organizacao_id != organizacao_id or not conta.mercadopago_user_id:
            raise HTTPException(409, 'A conta atual do Mercado Pago não está disponível.')
        checkout = CheckoutMercadoPago
        vendas = vendas.filter(exists().where(
            checkout.venda_id == Venda.venda_id,
            checkout.loja_id == loja_id,
            checkout.lojamercadopago_id == conta.lojamercadopago_id,
            checkout.payment_id.isnot(None),
            checkout.status.in_(['APPROVED', 'PAID', 'PAGO']),
        ))
    total, bruto = vendas.with_entities(func.count(Venda.venda_id), func.sum(Venda.totalvenda)).one()
    pagina = vendas.with_entities(Venda, Cliente.nmcliente, Cliente.cliente_padrao).outerjoin(
        Cliente, Cliente.cliente_id == Venda.cliente_id,
    ).order_by(Venda.dtcriacao.desc(), Venda.venda_id.desc()).offset(offset).limit(limite).all()
    itens = _itens_por_venda(db, [venda.venda_id for venda, _, _ in pagina])
    liquidos = {}
    if pode_ver_liquido and total:
        liquidos = await _liquidos_mercado_pago(
            db, organizacao_id, loja_id, vendas.with_entities(Venda.venda_id).statement, inicio, fim,
            credencial_atual=credencial_atual,
        )

    faltantes = total - len(liquidos) if pode_ver_liquido else None
    liquido_periodo = None
    if faltantes == 0:
        liquido_periodo = float(sum((Decimal(str(valor)) for valor in liquidos.values()), Decimal(0)))
    return {
        'vendas': [{
            'id': venda.venda_id, 'data': iso_utc(venda.dtcriacao),
            'cliente': 'Consumidor não identificado' if padrao == 'S' else cliente or 'Cliente não identificado',
            'total': float(venda.totalvenda), 'liquido': liquidos.get(venda.venda_id),
            'itens': itens.get(venda.venda_id, []),
        } for venda, cliente, padrao in pagina],
        'resumo': {
            'quantidade': total, 'bruto': float(bruto or 0), 'liquido': liquido_periodo,
            'vendas_sem_liquido': faltantes, 'pode_ver_liquido': pode_ver_liquido,
        },
        'possui_mais': offset + len(pagina) < total,
    }
