from datetime import datetime, timedelta
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.cashback_config import CashbackConfig
from app.models.cashback_movimento import CashbackMovimento
from app.models.cashback_saldo import CashbackSaldo
from app.models.checkout_asaas import CheckoutAsaas
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.itvenda import ItVenda
from app.models.produto import Produto
from app.models.stripe_connect import CheckoutStripe
from app.models.cardapio import CardapioItem
from app.models.venda import Venda
from app.services.rateio_reembolso import mensagem_saldo_insuficiente


CENTAVOS = Decimal("0.01")


def dinheiro(valor) -> Decimal:
    return Decimal(str(valor or 0)).quantize(CENTAVOS, rounding=ROUND_HALF_UP)


def calcular_liberacao_cashback(dias_liberacao, *, agora: datetime | None = None) -> datetime:
    """Garante o prazo mínimo de sete dias antes de liberar o crédito."""
    dias = max(7, int(dias_liberacao if dias_liberacao is not None else 7))
    referencia = agora or datetime.now()
    return referencia + timedelta(days=dias)


def obter_ou_criar_config(db: Session, organizacao_id: int, loja_id: int, *, ativo: bool = False, percentual=0) -> CashbackConfig:
    config = db.query(CashbackConfig).filter(CashbackConfig.loja_id == loja_id).first()
    if not config:
        config = CashbackConfig(organizacao_id=organizacao_id, loja_id=loja_id, sitcashback="ATIVO" if ativo else "INATIVO", pccashback=dinheiro(percentual), nrdiapliberacao=7, nrdiavalidade=90, permiteusoparcial="S", pcmaxusocompra=Decimal("30.00"))
        db.add(config)
        db.flush()
    return config


def obter_ou_criar_saldo(db: Session, cliente_id: int, organizacao_id: int, loja_id: int, *, bloquear=False) -> CashbackSaldo:
    query = db.query(CashbackSaldo).filter(CashbackSaldo.cliente_id == cliente_id, CashbackSaldo.loja_id == loja_id)
    if bloquear:
        query = query.with_for_update()
    saldo = query.first()
    if not saldo:
        saldo = CashbackSaldo(cliente_id=cliente_id, organizacao_id=organizacao_id, loja_id=loja_id, vrdisponivel=0, vrpendente=0)
        db.add(saldo); db.flush()
    return saldo


def atualizar_estados(db: Session, cliente_id: int, loja_id: int) -> CashbackSaldo | None:
    agora = datetime.now()
    saldo = db.query(CashbackSaldo).filter(CashbackSaldo.cliente_id == cliente_id, CashbackSaldo.loja_id == loja_id).with_for_update().first()
    if not saldo:
        return None
    debitos_expirados = db.query(CashbackMovimento, CheckoutAsaas).join(CheckoutAsaas, CheckoutAsaas.checkout_asaas_id == CashbackMovimento.checkout_asaas_id).filter(CashbackMovimento.cliente_id == cliente_id, CashbackMovimento.loja_id == loja_id, CashbackMovimento.tipomovimento == "DEBITO", CashbackMovimento.sitcashback == "PENDENTE", CheckoutAsaas.venda_id.is_(None), ((CheckoutAsaas.pix_expiration_date.isnot(None) & (CheckoutAsaas.pix_expiration_date <= agora)) | (CheckoutAsaas.status.in_(["CANCELLED", "CANCELED", "EXPIRED"])) | ((CheckoutAsaas.pix_expiration_date.is_(None)) & (CheckoutAsaas.dtcriacao <= agora - timedelta(minutes=10))))).with_for_update().all()
    for debito, _ in debitos_expirados:
        debito.sitcashback = "CANCELADO"
        debito.observacao = "Reserva de cashback expirada"
        saldo.vrdisponivel = dinheiro(saldo.vrdisponivel) + dinheiro(debito.vrcashback)
    liberar = db.query(CashbackMovimento).filter(CashbackMovimento.cliente_id == cliente_id, CashbackMovimento.loja_id == loja_id, CashbackMovimento.tipomovimento == "CREDITO", CashbackMovimento.sitcashback == "PENDENTE", CashbackMovimento.dtliberacao <= agora).with_for_update().all()
    for movimento in liberar:
        movimento.sitcashback = "DISPONIVEL"
        comprometido = dinheiro(db.query(func.coalesce(func.sum(CashbackMovimento.vrcashback), 0)).filter(
            CashbackMovimento.cashback_movimento_origem_id == movimento.cashback_movimento_id,
            CashbackMovimento.tipomovimento == 'DEBITO',
            CashbackMovimento.sitcashback.in_(['PENDENTE', 'UTILIZADO']),
        ).scalar())
        liberado = max(dinheiro(movimento.vrcashback) - comprometido, Decimal('0'))
        saldo.vrpendente = max(dinheiro(saldo.vrpendente) - liberado, Decimal('0'))
        saldo.vrdisponivel = dinheiro(saldo.vrdisponivel) + liberado
    expirar = db.query(CashbackMovimento).filter(CashbackMovimento.cliente_id == cliente_id, CashbackMovimento.loja_id == loja_id, CashbackMovimento.tipomovimento == "CREDITO", CashbackMovimento.sitcashback == "DISPONIVEL", CashbackMovimento.dtvalidade <= agora).with_for_update().all()
    for credito in expirar:
        usado = dinheiro(db.query(func.coalesce(func.sum(CashbackMovimento.vrcashback), 0)).filter(CashbackMovimento.cashback_movimento_origem_id == credito.cashback_movimento_id, CashbackMovimento.sitcashback.in_(["PENDENTE", "UTILIZADO"])).scalar())
        restante = max(dinheiro(credito.vrcashback) - usado, Decimal("0"))
        credito.sitcashback = "EXPIRADO"
        saldo.vrdisponivel = max(dinheiro(saldo.vrdisponivel) - restante, Decimal("0"))
    return saldo


def reservar_uso(db: Session, *, cliente_id: int, organizacao_id: int, loja_id: int, total_produtos, valor_solicitado=None, minimo_gateway=5) -> tuple[Decimal, list[CashbackMovimento]]:
    config = db.query(CashbackConfig).filter(CashbackConfig.loja_id == loja_id, CashbackConfig.sitcashback == "ATIVO").first()
    if not config:
        return Decimal("0"), []
    saldo = obter_ou_criar_saldo(db, cliente_id, organizacao_id, loja_id, bloquear=True)
    atualizar_estados(db, cliente_id, loja_id)
    db.refresh(saldo)
    limite = (dinheiro(total_produtos) * dinheiro(config.pcmaxusocompra or 30) / Decimal("100")).quantize(CENTAVOS, rounding=ROUND_DOWN)
    desejado = dinheiro(valor_solicitado) if valor_solicitado is not None else limite
    usar = min(dinheiro(saldo.vrdisponivel), limite, desejado, max(dinheiro(total_produtos) - dinheiro(minimo_gateway), Decimal("0")))
    if usar <= 0:
        return Decimal("0"), []
    creditos = db.query(CashbackMovimento).filter(CashbackMovimento.cliente_id == cliente_id, CashbackMovimento.loja_id == loja_id, CashbackMovimento.tipomovimento == "CREDITO", CashbackMovimento.sitcashback == "DISPONIVEL", CashbackMovimento.dtvalidade > datetime.now()).order_by(CashbackMovimento.dtvalidade, CashbackMovimento.cashback_movimento_id).with_for_update().all()
    restante = usar; debitos = []
    for credito in creditos:
        comprometido = dinheiro(db.query(func.coalesce(func.sum(CashbackMovimento.vrcashback), 0)).filter(CashbackMovimento.cashback_movimento_origem_id == credito.cashback_movimento_id, CashbackMovimento.sitcashback.in_(["PENDENTE", "UTILIZADO"])).scalar())
        disponivel = max(dinheiro(credito.vrcashback) - comprometido, Decimal("0"))
        consumir = min(disponivel, restante)
        if consumir > 0:
            debito = CashbackMovimento(cliente_id=cliente_id, organizacao_id=organizacao_id, loja_id=loja_id, cashback_movimento_origem_id=credito.cashback_movimento_id, tipomovimento="DEBITO", sitcashback="PENDENTE", vrbase=dinheiro(total_produtos), vrcashback=consumir, descricao="Cashback reservado para pagamento")
            db.add(debito); debitos.append(debito); restante -= consumir
        if restante <= 0: break
    usado = usar - restante
    saldo.vrdisponivel = dinheiro(saldo.vrdisponivel) - usado
    return usado, debitos


def reservar_reversao_cashback_produto(
    db: Session, *, cliente_id: int, organizacao_id: int, loja_id: int,
    venda_id: int, itvenda_id: int, valor,
) -> list[CashbackMovimento]:
    """Reserva crédito gerado antes do estorno; o chamador controla a transação."""
    valor = dinheiro(valor)
    if valor < 0:
        raise ValueError('Valor de cashback inválido')
    if valor == 0:
        return []
    marcador = f'REEMBOLSO_PRODUTO:{itvenda_id}'
    saldo = obter_ou_criar_saldo(db, cliente_id, organizacao_id, loja_id, bloquear=True)
    existentes = db.query(CashbackMovimento).filter(
        CashbackMovimento.cliente_id == cliente_id,
        CashbackMovimento.loja_id == loja_id,
        CashbackMovimento.observacao == marcador,
        CashbackMovimento.tipomovimento == 'DEBITO',
        CashbackMovimento.sitcashback.in_(['PENDENTE', 'UTILIZADO']),
    ).with_for_update().all()
    if existentes:
        if sum((dinheiro(m.vrcashback) for m in existentes), Decimal('0')) != valor:
            raise ValueError('Reserva de cashback inconsistente')
        return existentes
    creditos = db.query(CashbackMovimento).filter(
        CashbackMovimento.cliente_id == cliente_id,
        CashbackMovimento.loja_id == loja_id,
        CashbackMovimento.tipomovimento == 'CREDITO',
        CashbackMovimento.sitcashback.in_(['PENDENTE', 'DISPONIVEL']),
    ).order_by(CashbackMovimento.cashback_movimento_id).with_for_update().all()
    agora = datetime.now()
    creditos.sort(key=lambda c: (0 if c.sitcashback == 'PENDENTE' and c.venda_origem_id == venda_id else 1, c.cashback_movimento_id))
    restante, reservas = valor, []
    necessario_disponivel = valor
    for credito in creditos:
        pendente_original = credito.sitcashback == 'PENDENTE' and credito.venda_origem_id == venda_id
        if not pendente_original and (credito.sitcashback != 'DISPONIVEL' or not credito.dtvalidade or credito.dtvalidade <= agora):
            continue
        comprometido = dinheiro(db.query(func.coalesce(func.sum(CashbackMovimento.vrcashback), 0)).filter(
            CashbackMovimento.cashback_movimento_origem_id == credito.cashback_movimento_id,
            CashbackMovimento.tipomovimento == 'DEBITO',
            CashbackMovimento.sitcashback.in_(['PENDENTE', 'UTILIZADO']),
        ).scalar())
        teto_saldo = dinheiro(saldo.vrpendente if pendente_original else saldo.vrdisponivel)
        parte = min(restante, teto_saldo, max(dinheiro(credito.vrcashback) - comprometido, Decimal('0')))
        if parte <= 0:
            continue
        movimento = CashbackMovimento(cliente_id=cliente_id, organizacao_id=organizacao_id, loja_id=loja_id,
            cashback_movimento_origem_id=credito.cashback_movimento_id, tipomovimento='DEBITO',
            sitcashback='PENDENTE', vrbase=0, vrcashback=parte,
            descricao='Reserva de cashback para cancelamento de produto', observacao=marcador)
        db.add(movimento)
        reservas.append(movimento)
        if pendente_original:
            saldo.vrpendente = dinheiro(saldo.vrpendente) - parte
            necessario_disponivel -= parte
        else:
            saldo.vrdisponivel = dinheiro(saldo.vrdisponivel) - parte
        restante -= parte
        if restante == 0:
            break
    if restante > 0:
        raise ValueError(mensagem_saldo_insuficiente(necessario_disponivel))
    db.flush()
    return reservas


def concluir_reversao_cashback_produto(
    db: Session, *, cliente_id: int, organizacao_id: int, loja_id: int,
    itvenda_id: int, confirmada: bool,
) -> None:
    """Confirma ou libera uma reserva, sem liberar crédito vencido."""
    marcador = f'REEMBOLSO_PRODUTO:{itvenda_id}'
    saldo = obter_ou_criar_saldo(db, cliente_id, organizacao_id, loja_id, bloquear=True)
    reservas = db.query(CashbackMovimento).filter(
        CashbackMovimento.cliente_id == cliente_id,
        CashbackMovimento.loja_id == loja_id,
        CashbackMovimento.observacao == marcador,
        CashbackMovimento.tipomovimento == 'DEBITO',
        CashbackMovimento.sitcashback == 'PENDENTE',
    ).with_for_update().all()
    agora = datetime.now()
    for reserva in reservas:
        credito = db.query(CashbackMovimento).filter(
            CashbackMovimento.cashback_movimento_id == reserva.cashback_movimento_origem_id,
        ).with_for_update().first()
        if not credito:
            raise ValueError('Crédito de cashback da reserva não encontrado')
        if confirmada:
            reserva.sitcashback = 'UTILIZADO'
            reserva.dtutilizacao = agora
        else:
            reserva.sitcashback = 'CANCELADO'
            if credito.sitcashback == 'PENDENTE':
                saldo.vrpendente = dinheiro(saldo.vrpendente) + dinheiro(reserva.vrcashback)
            elif credito.sitcashback == 'DISPONIVEL' and credito.dtvalidade and credito.dtvalidade > agora:
                saldo.vrdisponivel = dinheiro(saldo.vrdisponivel) + dinheiro(reserva.vrcashback)
    db.flush()


def devolver_cashback_usado_produto(
    db: Session, *, cliente_id: int, organizacao_id: int, loja_id: int,
    venda_id: int, itvenda_id: int, valor,
) -> CashbackMovimento | None:
    """Cria um crédito disponível após o estorno, uma vez por produto."""
    valor = dinheiro(valor)
    if valor < 0:
        raise ValueError('Valor de cashback inválido')
    if valor == 0:
        return None
    marcador = f'REEMBOLSO_PRODUTO_USADO:{itvenda_id}'
    saldo = obter_ou_criar_saldo(db, cliente_id, organizacao_id, loja_id, bloquear=True)
    existente = db.query(CashbackMovimento).filter(
        CashbackMovimento.cliente_id == cliente_id,
        CashbackMovimento.loja_id == loja_id,
        CashbackMovimento.tipomovimento == 'CREDITO',
        CashbackMovimento.observacao == marcador,
    ).with_for_update().first()
    if existente:
        if dinheiro(existente.vrcashback) != valor:
            raise ValueError('Devolução de cashback inconsistente')
        return existente
    utilizado = dinheiro(db.query(func.coalesce(func.sum(CashbackMovimento.vrcashback), 0)).filter(
        CashbackMovimento.cliente_id == cliente_id,
        CashbackMovimento.loja_id == loja_id,
        CashbackMovimento.venda_uso_id == venda_id,
        CashbackMovimento.tipomovimento == 'DEBITO',
        CashbackMovimento.sitcashback == 'UTILIZADO',
    ).scalar())
    devolvido = dinheiro(db.query(func.coalesce(func.sum(CashbackMovimento.vrcashback), 0)).filter(
        CashbackMovimento.cliente_id == cliente_id,
        CashbackMovimento.loja_id == loja_id,
        CashbackMovimento.venda_uso_id == venda_id,
        CashbackMovimento.tipomovimento == 'CREDITO',
        CashbackMovimento.observacao.like('REEMBOLSO_PRODUTO_USADO:%'),
    ).scalar())
    if valor + devolvido > utilizado:
        raise ValueError('Cashback utilizado na compra não confere')
    config = db.query(CashbackConfig).filter(CashbackConfig.loja_id == loja_id).first()
    dias = max(1, int(config.nrdiavalidade or 90)) if config else 90
    agora = datetime.now()
    credito = CashbackMovimento(
        cliente_id=cliente_id, organizacao_id=organizacao_id, loja_id=loja_id,
        venda_uso_id=venda_id, tipomovimento='CREDITO', sitcashback='DISPONIVEL', vrbase=0,
        vrcashback=valor, descricao='Cashback devolvido por cancelamento de produto',
        observacao=marcador, dtliberacao=agora, dtvalidade=agora + timedelta(days=dias),
    )
    db.add(credito)
    saldo.vrdisponivel = dinheiro(saldo.vrdisponivel) + valor
    db.flush()
    return credito


def _chave_checkout(checkout):
    if isinstance(checkout, CheckoutStripe):
        if checkout.venda_id is None:
            raise ValueError('A reserva Stripe precisa estar vinculada à venda.')
        return CashbackMovimento.venda_uso_id, checkout.venda_id
    if isinstance(checkout, CheckoutMercadoPago):
        return CashbackMovimento.checkout_mercadopago_id, checkout.checkout_mercadopago_id
    return CashbackMovimento.checkout_asaas_id, checkout.checkout_asaas_id


def vincular_uso_ao_checkout(db: Session, debitos: list[CashbackMovimento], checkout) -> None:
    if not debitos:
        return
    coluna, identificador = _chave_checkout(checkout)
    for debito in debitos:
        setattr(debito, coluna.key, identificador)


def cancelar_uso_pendente(db: Session, checkout) -> None:
    coluna, identificador = _chave_checkout(checkout)
    debitos = db.query(CashbackMovimento).filter(coluna == identificador, CashbackMovimento.tipomovimento == "DEBITO", CashbackMovimento.sitcashback == "PENDENTE").with_for_update().all()
    if not debitos: return
    saldo = db.query(CashbackSaldo).filter(CashbackSaldo.cliente_id == checkout.cliente_id, CashbackSaldo.loja_id == checkout.loja_id).with_for_update().first()
    if not saldo:
        return
    devolvido = sum((dinheiro(d.vrcashback) for d in debitos), Decimal("0"))
    saldo.vrdisponivel = dinheiro(saldo.vrdisponivel) + devolvido
    for debito in debitos:
        debito.sitcashback = "CANCELADO"; debito.observacao = "Reserva liberada sem confirmação do pagamento"


def confirmar_uso(db: Session, checkout, venda_id: int) -> None:
    coluna, identificador = _chave_checkout(checkout)
    for debito in db.query(CashbackMovimento).filter(coluna == identificador, CashbackMovimento.tipomovimento == "DEBITO", CashbackMovimento.sitcashback == "PENDENTE").with_for_update().all():
        debito.sitcashback = "UTILIZADO"; debito.venda_uso_id = venda_id; debito.dtutilizacao = datetime.now()
        origem = db.query(CashbackMovimento).filter(CashbackMovimento.cashback_movimento_id == debito.cashback_movimento_origem_id).first()
        if origem:
            db.flush()
            total_usado = dinheiro(db.query(func.coalesce(func.sum(CashbackMovimento.vrcashback), 0)).filter(CashbackMovimento.cashback_movimento_origem_id == origem.cashback_movimento_id, CashbackMovimento.sitcashback == "UTILIZADO").scalar())
            if total_usado >= dinheiro(origem.vrcashback): origem.sitcashback = "UTILIZADO"


def gerar_cashback_venda(db: Session, venda_id: int) -> CashbackMovimento | None:
    existente = db.query(CashbackMovimento).filter(CashbackMovimento.venda_origem_id == venda_id, CashbackMovimento.tipomovimento == "CREDITO").first()
    if existente: return existente
    venda = db.query(Venda).filter(Venda.venda_id == venda_id).first()
    if not venda or not venda.cliente_id or venda.reserva_ingresso_id is not None: return None
    config = db.query(CashbackConfig).filter(CashbackConfig.loja_id == venda.loja_id, CashbackConfig.sitcashback == "ATIVO").first()
    if not config: return None
    itens = db.query(ItVenda, Produto, CardapioItem).join(Produto, Produto.produto_id == ItVenda.produto_id).outerjoin(CardapioItem, CardapioItem.cardapioitem_id == ItVenda.cardapioitem_id).filter(ItVenda.venda_id == venda_id, ItVenda.tipoitem == "PRODUTO", ItVenda.sititvenda == "ATIVO").all()
    base = sum((dinheiro(item.vrunititvenda) * int(item.qtitvenda or 1) for item, _, _ in itens), Decimal("0"))
    if base < dinheiro(config.vrmincompra): return None
    valor = sum(((dinheiro(item.vrunititvenda) * int(item.qtitvenda or 1)) * dinheiro(cardapio_item.pccashback if cardapio_item and cardapio_item.pccashback is not None else config.pccashback) / Decimal("100") for item, _, cardapio_item in itens), Decimal("0")).quantize(CENTAVOS)
    if config.vrmaxcashback is not None: valor = min(valor, dinheiro(config.vrmaxcashback))
    if valor <= 0: return None
    liberacao = calcular_liberacao_cashback(config.nrdiapliberacao)
    movimento = CashbackMovimento(
        cliente_id=venda.cliente_id,
        organizacao_id=venda.organizacao_id,
        loja_id=venda.loja_id,
        venda_origem_id=venda_id,
        tipomovimento="CREDITO",
        sitcashback="PENDENTE",
        pcaplicado=config.pccashback,
        vrbase=base,
        vrcashback=valor,
        descricao=f"Cashback da compra #{venda_id}",
        dtliberacao=liberacao,
        dtvalidade=liberacao + timedelta(days=int(config.nrdiavalidade or 90)),
    )
    db.add(movimento)
    saldo = obter_ou_criar_saldo(db, venda.cliente_id, venda.organizacao_id, venda.loja_id, bloquear=True)
    saldo.vrpendente = dinheiro(saldo.vrpendente) + valor
    return movimento


def cancelar_cashback_da_venda(db: Session, venda_id: int) -> None:
    agora = datetime.now()
    venda = db.query(Venda).filter(Venda.venda_id == venda_id).first()
    if not venda or not venda.cliente_id: return
    saldo = obter_ou_criar_saldo(db, venda.cliente_id, venda.organizacao_id, venda.loja_id, bloquear=True)
    for credito in db.query(CashbackMovimento).filter(CashbackMovimento.venda_origem_id == venda_id, CashbackMovimento.tipomovimento == "CREDITO", CashbackMovimento.sitcashback.in_(["PENDENTE", "DISPONIVEL"])).with_for_update().all():
        if credito.sitcashback == "PENDENTE": saldo.vrpendente = max(dinheiro(saldo.vrpendente) - dinheiro(credito.vrcashback), Decimal("0"))
        else:
            usado = dinheiro(db.query(func.coalesce(func.sum(CashbackMovimento.vrcashback), 0)).filter(CashbackMovimento.cashback_movimento_origem_id == credito.cashback_movimento_id, CashbackMovimento.sitcashback == "UTILIZADO").scalar())
            saldo.vrdisponivel = max(dinheiro(saldo.vrdisponivel) - max(dinheiro(credito.vrcashback) - usado, Decimal("0")), Decimal("0"))
        credito.sitcashback = "CANCELADO"
    for debito in db.query(CashbackMovimento).filter(CashbackMovimento.venda_uso_id == venda_id, CashbackMovimento.tipomovimento == "DEBITO", CashbackMovimento.sitcashback == "UTILIZADO").with_for_update().all():
        origem = db.query(CashbackMovimento).filter(CashbackMovimento.cashback_movimento_id == debito.cashback_movimento_origem_id).with_for_update().first()
        debito.sitcashback = "CANCELADO"
        if origem and origem.sitcashback != "CANCELADO" and origem.dtvalidade and origem.dtvalidade > agora:
            origem.sitcashback = "DISPONIVEL"
            saldo.vrdisponivel = dinheiro(saldo.vrdisponivel) + dinheiro(debito.vrcashback)
