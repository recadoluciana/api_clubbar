import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from math import ceil
from uuid import UUID, uuid4, uuid5

from fastapi import HTTPException
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.core.config import APP_ENV, MERCADO_PAGO_OAUTH_TEST_TOKEN
from app.models.caixa_point import CaixaEstoque, CaixaPagamentoPoint, CaixaTerminalPoint, CaixaTerminalPointHistorico
from app.models.cardapio import CardapioItem
from app.models.carrinho import Carrinho
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.loja import Loja
from app.models.pagvenda import PagVenda
from app.routers.cardapios import cardapio_publicado
from app.routers.pagamentos import _recalcular_itens_carrinho
from app.services import caixa_impressao_point as impressao
from app.services import mercado_pago_point as mp
from app.services.caixa_ofertas import cotar_campanha
from app.services.campanhas_grupo import preco_grupo
from app.services.carrinho_service import get_carrinho
from app.services.compre_ganhe_reserva_service import concluir_reserva, liberar_reserva, reservar_para_pagamento
from app.services.mercado_pago_service import obter_token_loja
from app.services.pagamento_status_service import set_venda_como_cancelada, set_venda_como_paga
from app.services.venda_service import criar_ou_obter_venda_idempotente


EM_ABERTO = ("ENVIANDO", "INCERTO", "PENDENTE", "PAGAR_NO_TERMINAL", "EM_ANALISE")
ESTADOS_TERMINAIS = {
    "failed": "RECUSADO", "canceled": "CANCELADO", "expired": "EXPIRADO", "refunded": "REEMBOLSADO",
}


def _agora_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def point_habilitada() -> bool:
    ativada = os.getenv("MERCADO_PAGO_POINT_ENABLED", "").strip().lower() in {"1", "true"}
    return bool(ativada and (APP_ENV in {"production", "prod"} or MERCADO_PAGO_OAUTH_TEST_TOKEN))


async def credencial_point(db: Session, loja_id: int, conta_id: int | None = None):
    if APP_ENV not in {"production", "prod"} and not MERCADO_PAGO_OAUTH_TEST_TOKEN:
        raise HTTPException(409, "Autorize a conta Mercado Pago em modo de teste para usar a Point neste ambiente.")
    return await obter_token_loja(db, loja_id, conta_id)


def travar_loja(db: Session, loja_id: int) -> Loja:
    return db.query(Loja).filter_by(loja_id=loja_id).with_for_update().one()


def estrutura_disponivel(db: Session) -> bool:
    esquema = inspect(db.connection())
    return all(esquema.has_table(modelo.__tablename__) for modelo in (
        CaixaTerminalPoint, CaixaEstoque, CaixaPagamentoPoint,
    ))


def exigir_estrutura(db: Session) -> None:
    if not estrutura_disponivel(db):
        raise HTTPException(409, "O estoque e a Point da Frente de Caixa ainda precisam ser configurados neste ambiente.")


def pedidos_point(db: Session, loja_id: int):
    return (
        db.query(CheckoutMercadoPago, CaixaPagamentoPoint)
        .join(CaixaPagamentoPoint, CaixaPagamentoPoint.checkout_id == CheckoutMercadoPago.checkout_mercadopago_id)
        .filter(CheckoutMercadoPago.loja_id == loja_id)
    )


def pedido_pendente(db: Session, loja_id: int, usuario_id: int | None = None, *, bloquear: bool = False):
    consulta = pedidos_point(db, loja_id).filter(CheckoutMercadoPago.status.in_(EM_ABERTO))
    if usuario_id is not None:
        consulta = consulta.filter(CaixaPagamentoPoint.usuario_id == usuario_id)
    if bloquear:
        consulta = consulta.with_for_update()
    return consulta.order_by(CheckoutMercadoPago.checkout_mercadopago_id.desc()).first()


def travar_vinculo_terminal(db: Session, loja_id: int) -> CaixaTerminalPoint | None:
    if not inspect(db.connection()).has_table(CaixaTerminalPointHistorico.__tablename__):
        raise HTTPException(503, "O histórico de vínculos da Point ainda precisa ser configurado neste ambiente.")
    travar_loja(db, loja_id)
    if pedido_pendente(db, loja_id, bloquear=True):
        raise HTTPException(409, "Aguarde o resultado da cobrança antes de alterar o vínculo da Point.")
    return db.get(CaixaTerminalPoint, loja_id, populate_existing=True, with_for_update=True)


def registrar_periodo_terminal(
    db: Session, terminal: CaixaTerminalPoint, agora: datetime, *, encerrar: bool = False,
) -> None:
    dados = {
        "loja_id": terminal.loja_id,
        "lojamercadopago_id": terminal.lojamercadopago_id,
        "terminal_id": terminal.terminal_id,
        "mp_store_id": terminal.mp_store_id,
        "mp_pos_id": terminal.mp_pos_id,
    }
    if not encerrar:
        db.add(CaixaTerminalPointHistorico(**dados, dtinicio=agora))
        return
    periodo = db.query(CaixaTerminalPointHistorico).filter_by(
        **dados, dtfim=None,
    ).with_for_update().one_or_none()
    if periodo is not None:
        periodo.dtfim = agora
    else:
        # Vínculos anteriores ao histórico não têm uma data inicial registrada.
        db.add(CaixaTerminalPointHistorico(**dados, dtfim=agora))


def exigir_caixa_livre(db: Session, loja_id: int, usuario_id: int) -> None:
    travar_loja(db, loja_id)
    if inspect(db.connection()).has_table(CaixaPagamentoPoint.__tablename__) and pedido_pendente(db, loja_id, usuario_id):
        raise HTTPException(409, "Aguarde o resultado da cobrança na Point antes de editar o pedido.")


def resumo(checkout: CheckoutMercadoPago) -> dict:
    return {
        "id": checkout.checkout_mercadopago_id,
        "status": checkout.status,
        "valor": checkout.valor,
        "venda_id": checkout.venda_id if checkout.status == "PAGO" else None,
        "meio": "PIX" if checkout.external_reference.startswith(mp.PREFIXO_PIX) else None,
    }


def resumo_para_caixa(
    checkout: CheckoutMercadoPago, tentativa: CaixaPagamentoPoint, *, resultado: dict | None = None,
) -> dict:
    dados = resultado if resultado is not None else resumo(checkout)
    segundos_restantes = None
    if dados["status"] in EM_ABERTO:
        limite = checkout.dtcriacao + timedelta(minutes=mp.PRAZO_ORDEM_MINUTOS)
        segundos_restantes = max(0, ceil((limite - _agora_utc()).total_seconds()))
    itens = [
        {
            "nome": _nome_do_item(item),
            "quantidade": item["qtitcarrinho"],
            "subtotal": Decimal(str(item["vrunitario"])) * item["qtitcarrinho"],
        }
        for item in tentativa.itens
    ]
    return {**dados, "segundos_restantes": segundos_restantes, "itens": itens}


def _nome_do_item(item: dict, *, incluir_brinde: bool = True) -> str:
    nome = " ".join(item["nmproduto"].split())
    if unidades := item.get("qtitenspacote"):
        return f"{nome} · Pacote de {unidades}"
    if incluir_brinde and (brinde := item.get("nome_brinde")):
        return f"{nome} + {brinde}"
    return nome


def _quantidades(itens: list[dict]) -> Counter:
    quantidades = Counter()
    for item in itens:
        quantidade = item["qtitcarrinho"]
        quantidades[item["produto_id"]] += quantidade * (item.get("qtitenspacote") or 1)
        if brinde := item.get("produto_brinde_id"):
            quantidades[brinde] += quantidade
    return quantidades


def _estoque(db: Session, loja_id: int, quantidades: Counter) -> dict:
    linhas = (
        db.query(CaixaEstoque)
        .filter(CaixaEstoque.loja_id == loja_id, CaixaEstoque.produto_id.in_(quantidades.keys()))
        .order_by(CaixaEstoque.produto_id)
        .populate_existing()
        .with_for_update()
        .all()
    )
    return {linha.produto_id: linha for linha in linhas}


def _chave_selecao(loja_id: int, usuario_id: int, selecao_id: UUID) -> str:
    return uuid5(selecao_id, f"{loja_id}/{usuario_id}").hex


def pedido_da_selecao(db: Session, loja_id: int, usuario_id: int, selecao_id: UUID):
    chave = _chave_selecao(loja_id, usuario_id, selecao_id)
    return pedidos_point(db, loja_id).filter(
        CaixaPagamentoPoint.usuario_id == usuario_id,
        CheckoutMercadoPago.external_reference.in_(
            (f"{mp.PREFIXO_PEDIDO}{chave}", f"{mp.PREFIXO_PIX}{chave}"),
        ),
    ).populate_existing().first()


def _itens_selecionados(db: Session, loja: Loja, selecao: list[dict]) -> list[dict]:
    cardapio = cardapio_publicado(loja.loja_id, db)
    if cardapio.get("vendas_habilitadas") is False:
        raise HTTPException(409, "As vendas deste cardápio estão desativadas.")
    disponiveis = {
        item["cardapioitem_id"]: item
        for categoria in cardapio["categorias"]
        for item in categoria["itens"]
        if item["sitproduto"] == "ATIVO" and item["vrprecofinal"] > 0
    }
    itens = []
    ids = set()
    for escolha in sorted(selecao, key=lambda item: item.get("campanha_id") or 0):
        item_id = escolha["cardapioitem_id"]
        campanha_id = escolha.get("campanha_id")
        grupoitem_id = escolha.get("grupoitem_id")
        preco_normal = escolha.get("preco_normal", False)
        chave = (item_id, campanha_id, grupoitem_id, preco_normal)
        if chave in ids or sum(bool(opcao) for opcao in chave[1:]) > 1:
            raise HTTPException(422, "Seleção promocional duplicada ou inválida.")
        ids.add(chave)
        item = disponiveis.get(item_id)
        if not item:
            raise HTTPException(409, "Um item saiu do cardápio da loja. Atualize a seleção.")
        dados = {
            "cardapioitem_id": item_id,
            "produto_id": item["produto_id"],
            "qtitcarrinho": escolha["quantidade"],
            "vrprecoprod": item.get("vrpreco", item["vrprecofinal"]) if preco_normal else item["vrprecofinal"],
        }
        if campanha_id is not None:
            dados.update(cotar_campanha(db, loja, cardapio["cardapio_id"], item, campanha_id))
        if grupoitem_id is not None:
            cardapioitem = db.get(CardapioItem, item_id)
            if not cardapioitem:
                raise HTTPException(409, "Um item saiu do cardápio da loja. Atualize a seleção.")
            dados.update(
                grupoitem_id=grupoitem_id,
                vrprecoprod=preco_grupo(db, grupoitem_id, cardapioitem, loja.loja_id, loja.organizacao_id),
            )
        if dados["vrprecoprod"] <= 0:
            raise HTTPException(409, "Cortesias e benefícios pessoais são resgatados no Clubbar Client.")
        itens.append(dados)
    return itens


async def preparar(
    db: Session, *, loja_id: int, cliente_id: int, usuario_id: int, conta_id: int,
    valor: Decimal, pix: bool = False, selecao_id: UUID | None = None,
    selecao: list[dict] | None = None,
):
    loja = travar_loja(db, loja_id)
    if selecao_id is not None:
        anterior = pedido_da_selecao(db, loja_id, usuario_id, selecao_id)
        if anterior:
            db.commit()
            return (*anterior, False)
    pendente = pedido_pendente(db, loja_id, bloquear=True)
    if pendente:
        checkout, tentativa = pendente
        if selecao is None and tentativa.usuario_id == usuario_id and checkout.cliente_id == cliente_id:
            db.commit()
            return checkout, tentativa, False
        raise HTTPException(409, "A Point da loja já está atendendo outro pedido.")
    terminal = db.get(CaixaTerminalPoint, loja_id, populate_existing=True, with_for_update=True)
    if not terminal or terminal.lojamercadopago_id != conta_id:
        raise HTTPException(409, "Vincule uma Point em modo PDV à conta Mercado Pago da loja.")

    if selecao is None:
        carrinho = get_carrinho(db, cliente_id, loja_id, usuario_id, commit_revisao=False)
        carrinho_id = carrinho["carrinho_id"]
        itens_pedido = carrinho["itens"]
    else:
        itens_pedido = _itens_selecionados(db, loja, selecao)

    itens, total = _recalcular_itens_carrinho(db, itens_pedido, loja_id, loja.organizacao_id)
    if any(item["vrunitario"] <= 0 for item in itens):
        raise HTTPException(409, "A Point aceita apenas itens com valor de compra.")
    total = Decimal(str(total)).quantize(Decimal("0.01"))
    if total != valor or total <= 0:
        raise HTTPException(409, "O total do pedido mudou. Atualize a seleção antes de cobrar.")
    if selecao is None and any(item.get("campanha_id") or item.get("grupoitem_id") or item.get("beneficio_resgate_id") for item in itens):
        raise HTTPException(409, "Retire os itens com benefícios exclusivos do app do cliente.")
    quantidades = _quantidades(itens)
    estoque = _estoque(db, loja_id, quantidades)
    for produto_id, quantidade in quantidades.items():
        linha = estoque.get(produto_id)
        if not linha or linha.saldo - linha.reservado < quantidade:
            nome = next(
                (item["nmproduto"] for item in itens if item["produto_id"] == produto_id),
                next((item.get("nome_brinde") for item in itens_pedido if item.get("produto_brinde_id") == produto_id), "o brinde"),
            )
            raise HTTPException(409, f"Estoque insuficiente para {nome}.")
        linha.reservado += quantidade

    if selecao is not None:
        # A venda usa este ID para conciliação. Os itens ficam no snapshot da Point.
        registro = Carrinho(
            organizacao_id=loja.organizacao_id, loja_id=loja_id, cliente_id=cliente_id,
            usuario_id=usuario_id, sitcarrinho="FECHADO",
        )
        db.add(registro)
        db.flush()
        carrinho_id = registro.carrinho_id

    # A Point liquida na conta da loja. O snapshot não atribui comissão ao Clubbar.
    snapshot = [{
        **item, "pctaxaitvenda": 0, "vrtaxaitvenda": 0,
        **({"nome_brinde": original["nome_brinde"]} if original.get("nome_brinde") else {}),
    } for item, original in zip(itens, itens_pedido, strict=True)]
    # A referência também conserva a configuração original para reenvios.
    prefixo = mp.PREFIXO_PIX if pix else mp.PREFIXO_PEDIDO
    chave = uuid4().hex if selecao_id is None else _chave_selecao(loja_id, usuario_id, selecao_id)
    referencia = f"{prefixo}{chave}"
    agora = _agora_utc()
    venda_id = None
    if any(item.get("campanha_id") or item.get("grupoitem_id") for item in snapshot):
        # A venda pendente reserva a promoção junto aos demais canais de venda.
        # As fichas só ficam disponíveis após a aprovação.
        reservar_para_pagamento(db, itens=snapshot, carrinho_id=carrinho_id, referencia=referencia, snapshot_point=True)
        venda = await criar_ou_obter_venda_idempotente(
            db, loja_id=loja_id, organizacao_id=loja.organizacao_id,
            cliente_id=cliente_id, usuario_id=usuario_id,
            carrinho={"carrinho_id": carrinho_id, "itens": snapshot, "total": total},
            plataforma="OUTROS", metodo_pagamento="PIX" if pix else "CREDITO", provedor="MERCADO_PAGO",
        )
        venda_id = venda["venda_id"]
    checkout = CheckoutMercadoPago(
        carrinho_id=carrinho_id, loja_id=loja_id, cliente_id=cliente_id,
        lojamercadopago_id=conta_id, preference_id=referencia, external_reference=referencia,
        metodo_solicitado=mp.PAGAMENTO, status="ENVIANDO", valor=total,
        dtcriacao=agora, venda_id=venda_id,
    )
    db.add(checkout)
    db.flush()
    tentativa = CaixaPagamentoPoint(
        checkout_id=checkout.checkout_mercadopago_id, usuario_id=usuario_id,
        terminal_id=terminal.terminal_id, itens=snapshot, ultimo_envio=agora,
    )
    db.add(tentativa)
    db.commit()
    return checkout, tentativa, True


def _travar_pedido(db: Session, loja_id: int, checkout_id: int):
    loja = travar_loja(db, loja_id)
    checkout, tentativa = pedidos_point(db, loja_id).filter(
        CheckoutMercadoPago.checkout_mercadopago_id == checkout_id,
    ).populate_existing().with_for_update().one()
    return loja, checkout, tentativa


def _concluir_estoque(db: Session, checkout, tentativa, *, baixar: bool) -> None:
    quantidades = _quantidades(tentativa.itens)
    estoque = _estoque(db, checkout.loja_id, quantidades)
    for produto_id, quantidade in quantidades.items():
        linha = estoque.get(produto_id)
        if not linha or linha.reservado < quantidade or linha.saldo < linha.reservado:
            raise HTTPException(409, "A reserva de estoque diverge do pedido. É necessária a conciliação.")
        linha.reservado -= quantidade
        if baixar:
            linha.saldo -= quantidade


def _encerrar_sem_pagamento(db: Session, checkout, tentativa, status: str) -> None:
    _concluir_estoque(db, checkout, tentativa, baixar=False)
    if checkout.venda_id:
        set_venda_como_cancelada(db, venda_id=checkout.venda_id, gateway="MERCADO_PAGO")
    if any(item.get("produto_brinde_id") for item in tentativa.itens):
        liberar_reserva(db, referencia=checkout.external_reference)
    checkout.status = status


def _validar_order(checkout, tentativa, ordem: dict) -> tuple[str, dict | None]:
    order_id = str(ordem.get("id") or "")
    status = ordem.get("status")
    if (
        ordem.get("type") != "point" or not mp.ORDER_ID.fullmatch(order_id)
        or ordem.get("external_reference") != checkout.external_reference
        or ordem.get("currency", "BRL") != "BRL"
        or checkout.preference_id not in {checkout.external_reference, order_id}
        or ((ordem.get("config") or {}).get("point") or {}).get("terminal_id") != tentativa.terminal_id
        or not status
    ):
        raise HTTPException(409, "Identificação da ordem Point divergente do pedido.")
    if status == "processed":
        pagamentos = (ordem.get("transactions") or {}).get("payments") or []
        pagamento = pagamentos[0] if len(pagamentos) == 1 else {}
        try:
            validado = (
                ordem.get("status_detail") == "accredited"
                and pagamento.get("status") == "processed"
                and pagamento.get("status_detail") == "accredited"
                and bool(pagamento.get("id"))
                and Decimal(str(pagamento.get("paid_amount"))) == checkout.valor
                and Decimal(str(ordem.get("total_paid_amount", pagamento["paid_amount"]))) == checkout.valor
            )
        except InvalidOperation:
            validado = False
        if not validado:
            raise HTTPException(409, "O Mercado Pago não confirmou o valor integral deste pedido.")
        return order_id, pagamento
    return order_id, None


async def aplicar_order(db: Session, checkout: CheckoutMercadoPago, ordem: dict, *, origem: str) -> dict:
    loja, atual, tentativa = _travar_pedido(db, checkout.loja_id, checkout.checkout_mercadopago_id)
    order_id, pagamento = _validar_order(atual, tentativa, ordem)
    pagamento_id = None
    if pagamento:
        referencia_pagamento = str(pagamento.get("reference_id") or "")
        # A referência numérica também identifica o recebimento no extrato.
        pagamento_id = (
            referencia_pagamento
            if referencia_pagamento.isascii() and referencia_pagamento.isdecimal()
            else str(pagamento["id"])
        )
    if atual.status not in EM_ABERTO:
        if pagamento and atual.payment_id not in {pagamento_id, str(pagamento["id"])}:
            raise HTTPException(409, "A ordem aprovada diverge do fechamento. É necessária a conciliação.")
        return resumo(atual)

    atual.preference_id = order_id
    novo_status = str(ordem["status"])
    if pagamento:
        metodo = pagamento.get("payment_method") or {}
        tipo = str(metodo.get("type") or "")
        forma = "PIX" if metodo.get("id") == "pix" else {
            "credit_card": "CREDITO", "debit_card": "DEBITO", "bank_transfer": "PIX",
        }.get(tipo, "OUTRO")
        if atual.venda_id is None:
            venda = await criar_ou_obter_venda_idempotente(
                db, loja_id=loja.loja_id, organizacao_id=loja.organizacao_id,
                cliente_id=atual.cliente_id, usuario_id=tentativa.usuario_id,
                carrinho={"carrinho_id": atual.carrinho_id, "itens": tentativa.itens, "total": atual.valor},
                plataforma="OUTROS", metodo_pagamento=forma, provedor="MERCADO_PAGO",
            )
            if venda.get("already_paid"):
                raise HTTPException(409, "Este carrinho já foi pago. É necessária a conciliação.")
            atual.venda_id = venda["venda_id"]
            pag = db.get(PagVenda, venda["pagvenda_id"])
        else:
            pag = db.query(PagVenda).filter_by(venda_id=atual.venda_id, sitpagvenda="PENDENTE").with_for_update().one()
        pag.dsmetodopag = forma
        pag.lojamercadopago_id = atual.lojamercadopago_id
        pag.checkout_id = order_id
        pag.reference_id = atual.external_reference
        set_venda_como_paga(
            db, venda_id=atual.venda_id, gateway="MERCADO_PAGO",
            payload={**pagamento, "id": pagamento_id},
        )
        if any(item.get("produto_brinde_id") for item in tentativa.itens):
            concluir_reserva(db, referencia=atual.external_reference, venda_id=atual.venda_id, itens=tentativa.itens)
        _concluir_estoque(db, atual, tentativa, baixar=True)
        atual.status = "PAGO"
        atual.payment_id = pagamento_id
        atual.dtconfirmacao = _agora_utc()
        atual.dsorigemconfirmacao = origem
        impressao.enfileirar_fichas(db, atual, tentativa)
    elif novo_status in ESTADOS_TERMINAIS and ordem.get("status_detail") != "cancellation_requested":
        _encerrar_sem_pagamento(db, atual, tentativa, ESTADOS_TERMINAIS[novo_status])
    else:
        atual.status = {
            "at_terminal": "PAGAR_NO_TERMINAL", "action_required": "EM_ANALISE",
        }.get(novo_status, "PENDENTE")
        if novo_status == "action_required" and ordem.get("status_detail") == "waiting_payment":
            atual.status = "PAGAR_NO_TERMINAL"
    db.commit()
    if pagamento:
        impressao.notificar_fichas_disponiveis()
    return resumo(atual)


def _descricao_do_pedido(checkout, tentativa) -> str:
    if not checkout.external_reference.startswith(mp.PREFIXO_PEDIDO):
        # Pedidos anteriores precisam manter o corpo original ao usar a mesma chave.
        return "Clubbar Frente de Caixa"
    linhas = []
    for item in tentativa.itens:
        nome = _nome_do_item(item, incluir_brinde=False)
        preco = f"{item['vrunitario']:.2f}".replace(".", ",")
        linhas.append(f"{item['qtitcarrinho']} x {nome} (R$ {preco})")
    descricao = " + ".join(linhas)
    return descricao if len(descricao) <= 150 else descricao[:147].rstrip() + "..."


async def despachar(db: Session, checkout, tentativa, token: str, *, inicial: bool) -> dict:
    agora = _agora_utc()
    if agora - checkout.dtcriacao >= timedelta(minutes=mp.PRAZO_ORDEM_MINUTOS):
        return await consultar(db, checkout, token)
    if not inicial:
        _, atual, pedido = _travar_pedido(db, checkout.loja_id, checkout.checkout_mercadopago_id)
        habilitado = atual.status == "INCERTO" or (
            atual.status == "ENVIANDO" and agora - pedido.ultimo_envio > timedelta(seconds=30)
        )
        if habilitado:
            atual.status = "ENVIANDO"
            pedido.ultimo_envio = agora
        db.commit()
        if not habilitado:
            return await consultar(db, atual, token)
    try:
        ordem = await mp.criar_order(
            token, referencia=checkout.external_reference, terminal_id=tentativa.terminal_id,
            valor=checkout.valor, descricao=_descricao_do_pedido(checkout, tentativa),
        )
    except (mp.OrdemPointRecusada, mp.FilaPointOcupada) as erro:
        # Rejeições de reenvio podem ocorrer depois de o primeiro POST chegar à Point.
        if inicial:
            _, atual, pedido = _travar_pedido(db, checkout.loja_id, checkout.checkout_mercadopago_id)
            pode_encerrar = atual.status == "ENVIANDO" and atual.preference_id == atual.external_reference
            fila_ocupada = isinstance(erro, mp.FilaPointOcupada)
            if pode_encerrar:
                _encerrar_sem_pagamento(db, atual, pedido, "CANCELADO" if fila_ocupada else "RECUSADO")
            db.commit()
            if fila_ocupada and pode_encerrar:
                raise
            return resumo(atual)
        ordem = None
    except HTTPException:
        ordem = None
    if ordem:
        return await aplicar_order(db, checkout, ordem, origem="ENVIO")
    _, atual, _ = _travar_pedido(db, checkout.loja_id, checkout.checkout_mercadopago_id)
    if atual.status == "ENVIANDO":
        atual.status = "INCERTO"
    db.commit()
    return resumo(atual)


async def consultar(db: Session, checkout, token: str, order_id: str | None = None, *, origem="CONSULTA") -> dict:
    if checkout.status not in EM_ABERTO:
        return resumo(checkout)
    if not order_id and checkout.preference_id != checkout.external_reference:
        order_id = checkout.preference_id
    consulta_em = _agora_utc()
    ordem = await mp.consultar_order(token, order_id) if order_id else await mp.recuperar_order(
        token, checkout.external_reference, checkout.dtcriacao,
    )
    if ordem:
        return await aplicar_order(db, checkout, ordem, origem=origem)
    prazo = timedelta(minutes=mp.PRAZO_ORDEM_MINUTOS)
    if order_id or consulta_em - checkout.dtcriacao < prazo:
        return resumo(checkout)

    _, atual, tentativa = _travar_pedido(db, checkout.loja_id, checkout.checkout_mercadopago_id)
    # Só libera o caixa se a busca por referência não encontrar ordem e o
    # prazo já tiver passado antes da consulta, inclusive após um reenvio.
    if (
        atual.status in {"ENVIANDO", "INCERTO"} and atual.preference_id == atual.external_reference
        and not atual.payment_id and consulta_em - tentativa.ultimo_envio >= prazo
    ):
        _encerrar_sem_pagamento(db, atual, tentativa, "EXPIRADO")
    db.commit()
    return resumo(atual)
