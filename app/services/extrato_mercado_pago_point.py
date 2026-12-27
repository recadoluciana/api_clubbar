from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import and_, inspect, or_
from sqlalchemy.orm import Session

from app.models.caixa_point import CaixaTerminalPoint
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.lojamercadopago import LojaMercadoPago
from app.models.pagvenda import PagVenda
from app.models.venda import Venda
from app.services.mercado_pago_point import PAGAMENTO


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


def caixas_point_da_conta(db: Session, conta: LojaMercadoPago) -> dict[tuple[str, str], int]:
    if not conta.mercadopago_user_id or not inspect(db.connection()).has_table(CaixaTerminalPoint.__tablename__):
        return {}

    # Uma conta Mercado Pago pode atender a organizações diferentes. Um caixa
    # ambíguo entre os vínculos da conta não pode ser atribuído por aproximação.
    candidatos = defaultdict(list)
    for store_id, pos_id, loja_id, conta_id in (
        db.query(CaixaTerminalPoint.mp_store_id, CaixaTerminalPoint.mp_pos_id,
                 CaixaTerminalPoint.loja_id, CaixaTerminalPoint.lojamercadopago_id)
        .join(LojaMercadoPago, LojaMercadoPago.lojamercadopago_id == CaixaTerminalPoint.lojamercadopago_id)
        .filter(LojaMercadoPago.ambiente == conta.ambiente,
                LojaMercadoPago.mercadopago_user_id == conta.mercadopago_user_id)
        .all()
    ):
        candidatos[(store_id, pos_id)].append((loja_id, conta_id))
    return {
        chave: vinculos[0][0] for chave, vinculos in candidatos.items()
        if len(vinculos) == 1 and vinculos[0][1] == conta.lojamercadopago_id
    }


def pagamentos_presenciais_sem_checkout(
    db: Session, itens: list[dict], conta: LojaMercadoPago,
    caixas: dict[tuple[str, str], int], lojas_permitidas: set[int],
) -> list[LinhaExtrato]:
    candidatos = []
    for item in itens:
        interacao = item.get('point_of_interaction') or {}
        if (not item.get('id') or str(item.get('collector_id')) != str(conta.mercadopago_user_id)
                or not isinstance(interacao, dict) or interacao.get('type') not in {'INSTORE', 'POS', 'POINT'}
                or item.get('status') not in {'approved', 'refunded', 'charged_back', 'in_mediation'}):
            continue
        loja_id = caixas.get((str(item.get('store_id')), str(item.get('pos_id'))))
        if loja_id in lojas_permitidas:
            candidatos.append(LinhaExtrato(item, loja_id, presencial=True))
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
        # Uma order confirmada pode não estar indexada na Payments API. O
        # registro local garante o bruto; o líquido e a liberação ficam ausentes.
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
