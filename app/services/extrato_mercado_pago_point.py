import asyncio
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from fastapi import HTTPException
from sqlalchemy import and_, inspect, literal, or_
from sqlalchemy.orm import Session

from app.models.caixa_point import CaixaTerminalPoint, CaixaTerminalPointHistorico
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.lojamercadopago import LojaMercadoPago
from app.models.pagvenda import PagVenda
from app.models.venda import Venda
from app.services.extrato_mercado_pago_service import valores_liquido_e_estorno
from app.services.mercado_pago_point import ORDER_ID, PAGAMENTO, consultar_order
from app.services.mercado_pago_service import buscar_pagamento_por_id


CLIENTE_BALCAO = 'Consumidor não identificado'
BRASILIA = ZoneInfo('America/Sao_Paulo')
MEIOS_POINT = {
    'PIX': ('pix', 'bank_transfer'),
    'CREDITO': ('cartao', 'credit_card'),
    'DEBITO': ('cartao', 'debit_card'),
}


@dataclass
class LinhaExtrato:
    pagamento: dict
    loja_id: int | None
    tipo_venda: str | None = None
    checkout: CheckoutMercadoPago | None = None
    presencial: bool = False

    def data_ordenacao(self) -> datetime:
        data = self.pagamento.get('date_created')
        try:
            instante = datetime.fromisoformat(str(data))
        except ValueError:
            return datetime.min.replace(tzinfo=timezone.utc)
        return instante if instante.tzinfo else instante.replace(tzinfo=BRASILIA)


@dataclass(frozen=True)
class VinculoCaixa:
    loja_id: int
    conta_id: int
    inicio: datetime | None = None
    fim: datetime | None = None

    def vigente_em(self, instante: datetime) -> bool:
        if instante.year == datetime.min.year:
            return self.inicio is None and self.fim is None
        return (
            (self.inicio is None or self.inicio.replace(tzinfo=timezone.utc) <= instante)
            and (self.fim is None or instante < self.fim.replace(tzinfo=timezone.utc))
        )


def caixas_point_da_conta(db: Session, conta: LojaMercadoPago) -> dict[tuple[str, str], list[VinculoCaixa]]:
    if not conta.mercadopago_user_id:
        return {}
    esquema = inspect(db.connection())
    if not esquema.has_table(CaixaTerminalPoint.__tablename__):
        return {}

    atual, historico = CaixaTerminalPoint, CaixaTerminalPointHistorico
    tem_historico = esquema.has_table(historico.__tablename__)
    mesma_conta = (
        LojaMercadoPago.ambiente == conta.ambiente,
        LojaMercadoPago.mercadopago_user_id == conta.mercadopago_user_id,
    )
    vigentes = db.query(
        atual.mp_store_id, atual.mp_pos_id, atual.loja_id, atual.lojamercadopago_id,
        historico.dtinicio if tem_historico else literal(None), literal(None),
    ).join(LojaMercadoPago, LojaMercadoPago.lojamercadopago_id == atual.lojamercadopago_id).filter(*mesma_conta)
    encerrados = []
    if tem_historico:
        vigentes = vigentes.outerjoin(historico, and_(
            historico.loja_id == atual.loja_id,
            historico.lojamercadopago_id == atual.lojamercadopago_id,
            historico.terminal_id == atual.terminal_id,
            historico.mp_store_id == atual.mp_store_id,
            historico.mp_pos_id == atual.mp_pos_id,
            historico.dtfim.is_(None),
        ))
        encerrados = db.query(
            historico.mp_store_id, historico.mp_pos_id, historico.loja_id,
            historico.lojamercadopago_id, historico.dtinicio, historico.dtfim,
        ).join(LojaMercadoPago, LojaMercadoPago.lojamercadopago_id == historico.lojamercadopago_id).filter(
            *mesma_conta, historico.dtfim.is_not(None),
        ).all()

    candidatos = defaultdict(list)
    for store_id, pos_id, loja_id, conta_id, inicio, fim in [*vigentes.all(), *encerrados]:
        candidatos[(store_id, pos_id)].append(VinculoCaixa(loja_id, conta_id, inicio, fim))
    return dict(candidatos)


def pagamentos_presenciais_sem_checkout(
    db: Session, itens: list[dict], conta: LojaMercadoPago,
    caixas: dict[tuple[str, str], list[VinculoCaixa]], lojas_permitidas: set[int],
) -> list[LinhaExtrato]:
    candidatos = []
    for item in itens:
        interacao = item.get('point_of_interaction') or {}
        if (not item.get('id') or str(item.get('collector_id')) != str(conta.mercadopago_user_id)
                or not isinstance(interacao, dict) or interacao.get('type') not in {'INSTORE', 'POS', 'POINT'}
                or item.get('status') not in {'approved', 'refunded', 'charged_back', 'in_mediation'}):
            continue
        linha = LinhaExtrato(item, None, presencial=True)
        instante = linha.data_ordenacao()
        chave = str(item.get("store_id")), str(item.get("pos_id"))
        vinculos = [vinculo for vinculo in caixas.get(chave, ()) if vinculo.vigente_em(instante)]
        if len(vinculos) != 1:
            continue
        vinculo = vinculos[0]
        if vinculo.conta_id == conta.lojamercadopago_id and vinculo.loja_id in lojas_permitidas:
            linha.loja_id = vinculo.loja_id
            candidatos.append(linha)
    if not candidatos:
        return []

    # Antes de usar a identificação do caixa, descarte pagamentos já associados
    # a checkouts fora do escopo do extrato, mesmo dentro da conta compartilhada.
    ids = [str(linha.pagamento['id']) for linha in candidatos]
    refs = [str(linha.pagamento['external_reference']) for linha in candidatos if linha.pagamento.get('external_reference')]
    vinculados = db.query(CheckoutMercadoPago.payment_id, CheckoutMercadoPago.external_reference).filter(or_(
        CheckoutMercadoPago.payment_id.in_(ids), CheckoutMercadoPago.external_reference.in_(refs),
    )).all()
    ids_vinculados = {pagamento_id for pagamento_id, _ in vinculados if pagamento_id}
    refs_vinculadas = {referencia for _, referencia in vinculados if referencia}
    return [linha for linha in candidatos if str(linha.pagamento['id']) not in ids_vinculados
            and str(linha.pagamento.get('external_reference') or '') not in refs_vinculadas]


def vendas_point_confirmadas(
    db: Session, conta_id: int, filtro_lojas, inicio: date, fim: date, checkouts_exibidos: set[int],
) -> list[LinhaExtrato]:
    # O caixa grava datas em UTC. A janela do extrato é o dia civil em Brasília.
    def meia_noite_utc(dia: date) -> datetime:
        return datetime.combine(dia, time.min, BRASILIA).astimezone(timezone.utc).replace(tzinfo=None)

    confirmados = (
        db.query(CheckoutMercadoPago, Venda.sitvenda, PagVenda.dsmetodopag)
        .join(Venda, Venda.venda_id == CheckoutMercadoPago.venda_id)
        .outerjoin(PagVenda, and_(PagVenda.venda_id == Venda.venda_id,
                                 PagVenda.idtransacaopagvenda == CheckoutMercadoPago.payment_id,
                                 PagVenda.provedor == 'MERCADO_PAGO'))
        .filter(filtro_lojas, CheckoutMercadoPago.lojamercadopago_id == conta_id,
                CheckoutMercadoPago.metodo_solicitado == PAGAMENTO,
                CheckoutMercadoPago.status.in_(['PAGO', 'REEMBOLSADO']),
                CheckoutMercadoPago.payment_id.isnot(None),
                CheckoutMercadoPago.dtcriacao >= meia_noite_utc(inicio),
                CheckoutMercadoPago.dtcriacao < meia_noite_utc(fim + timedelta(days=1)))
        .all()
    )
    linhas = []
    for checkout, situacao, meio in confirmados:
        if checkout.checkout_mercadopago_id in checkouts_exibidos:
            continue
        checkouts_exibidos.add(checkout.checkout_mercadopago_id)
        metodo, tipo = MEIOS_POINT.get(meio, ('point', None))
        status = ('refunded' if checkout.status == 'REEMBOLSADO' else
                  'approved' if situacao == 'PAGA' else 'cancelled')
        # Uma order confirmada pode estar ausente da busca geral de pagamentos.
        pagamento = {
            'id': checkout.payment_id,
            'date_created': checkout.dtcriacao.replace(tzinfo=timezone.utc).isoformat(),
            'description': 'Venda na Point',
            'status': status,
            'transaction_amount': float(checkout.valor),
            'payment_method_id': metodo,
            'payment_type_id': tipo,
        }
        linhas.append(LinhaExtrato(pagamento, checkout.loja_id, 'PRODUTO', checkout, presencial=True))
    return linhas


def _id_numerico(valor) -> str | None:
    texto = str(valor or '')
    return texto if texto.isascii() and texto.isdecimal() else None


async def _id_pagamento_point(linha: LinhaExtrato, token: str) -> str | None:
    identificador = str(linha.pagamento.get('id') or '')
    numero = _id_numerico(identificador)
    checkout = linha.checkout
    if numero or not checkout or not identificador.startswith('PAY'):
        return numero

    # Pedidos antigos podem guardar o ID PAY da order em vez da referência numérica.
    order_id = checkout.preference_id or ''
    if not ORDER_ID.fullmatch(order_id):
        return None
    ordem = await consultar_order(token, order_id)
    if (ordem.get('id') != order_id or ordem.get('type') != 'point'
            or ordem.get('external_reference') != checkout.external_reference):
        return None
    for pagamento in (ordem.get('transactions') or {}).get('payments') or []:
        if pagamento.get('id') == identificador:
            return _id_numerico(pagamento.get('reference_id'))
    return None


async def completar_dados_financeiros_point(
    linhas: list[LinhaExtrato], *, token: str, recebedor: str,
) -> list[LinhaExtrato]:
    pendentes = [
        linha for linha in linhas if linha.presencial and linha.pagamento.get('status') == 'approved'
        and None in valores_liquido_e_estorno(linha.pagamento)
    ]
    if not pendentes:
        return linhas

    limite = asyncio.Semaphore(8)

    async def completar(linha: LinhaExtrato) -> None:
        async with limite:
            try:
                numero = await _id_pagamento_point(linha, token)
                if not numero:
                    return
                dados = await buscar_pagamento_por_id(access_token=token, payment_id=numero)
            except (HTTPException, httpx.RequestError, ValueError):
                return
        if (not isinstance(dados, dict) or _id_numerico(dados.get('id')) != numero
                or str(dados.get('collector_id')) != recebedor):
            return

        for campo in (
            'id', 'status', 'transaction_amount_refunded', 'fee_details', 'charges_details',
            'money_release_date', 'money_release_status', 'installments', 'payment_method_id', 'payment_type_id',
        ):
            if dados.get(campo) is not None:
                linha.pagamento[campo] = dados[campo]
        detalhes = dados.get('transaction_details')
        if isinstance(detalhes, dict):
            anteriores = linha.pagamento.get('transaction_details')
            linha.pagamento['transaction_details'] = {
                **(anteriores if isinstance(anteriores, dict) else {}),
                **{campo: valor for campo, valor in detalhes.items() if valor is not None},
            }

    try:
        async with asyncio.timeout(8):
            await asyncio.gather(*(completar(linha) for linha in pendentes))
    except TimeoutError:
        # Preserve as consultas que terminaram. O resumo sinaliza dados incompletos.
        pass

    por_id = {}
    sem_id = []
    for linha in linhas:
        numero = str(linha.pagamento.get('id') or '')
        if not numero:
            sem_id.append(linha)
        elif numero not in por_id or (linha.checkout is not None and por_id[numero].checkout is None):
            por_id[numero] = linha
    return [*por_id.values(), *sem_id]
