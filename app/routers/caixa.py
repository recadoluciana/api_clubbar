import uuid
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.permissoes_loja import validar_mutacao_loja
from app.core.security import get_usuario_logado, hash_senha
from app.database import get_db
from app.models.caixa_point import CaixaEstoque, CaixaPagamentoPoint, CaixaTerminalPoint
from app.models.carrinho import Carrinho
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.itcarrinho import ItCarrinho
from app.models.cliente import Cliente
from app.models.itvenda import ItVenda
from app.models.loja import Loja
from app.models.produto import Produto
from app.models.venda import Venda
from app.routers.cardapios import cardapio_publicado
from app.routers.carrinho import _adicionar_item
from app.schemas.carrinho import AddItemIn
from app.services import caixa_point_service as point
from app.services import mercado_pago_point as mp
from app.services.caixa_ofertas import ofertas_do_cardapio
from app.services.carrinho_service import get_carrinho
from app.services.gateway_checkout import GatewayCheckout, exigir_gateway, gateway_ativo


router = APIRouter(prefix="/caixa", tags=["Frente de caixa"])
EMAIL_CLIENTE_PADRAO = "consumidor.nao.identificado@clubbar.app"


class CaixaItemIn(BaseModel):
    produto_id: int
    cardapioitem_id: int | None = None
    quantidade: int = Field(default=1, ge=1, le=200)
    observacao: str | None = None


class CaixaSelecaoItemIn(BaseModel):
    cardapioitem_id: int = Field(gt=0)
    quantidade: int = Field(ge=1, le=200)
    campanha_id: int | None = Field(default=None, gt=0)
    grupoitem_id: int | None = Field(default=None, gt=0)
    preco_normal: bool = False


class CaixaSelecaoIn(BaseModel):
    id: uuid.UUID
    itens: list[CaixaSelecaoItemIn] = Field(min_length=1, max_length=200)


class CaixaCobrancaIn(BaseModel):
    valor: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    meio: Literal["PIX"] | None = None
    selecao: CaixaSelecaoIn | None = None


class CaixaTerminalIn(BaseModel):
    terminal_id: str = Field(min_length=1, max_length=120)


class CaixaEstoqueIn(BaseModel):
    saldo: int = Field(ge=0, le=2147483647)


def _contexto_caixa(payload: dict, db: Session) -> tuple[Loja, Cliente]:
    cargo = str(payload.get("dscargo") or "").upper()
    if payload.get("role") != "usuario" or cargo not in {"CASHIER", "TOTEM"}:
        raise HTTPException(403, "Acesso exclusivo para usuários CASHIER.")
    loja_id = payload.get("loja_id")
    organizacao_id = payload.get("organizacao_id")
    if not loja_id:
        raise HTTPException(403, "O usuário CASHIER deve estar vinculado a uma loja.")
    loja = db.query(Loja).filter(
        Loja.loja_id == int(loja_id),
        Loja.organizacao_id == int(organizacao_id),
    ).first()
    if not loja:
        raise HTTPException(404, "Loja do caixa não encontrada.")
    cliente = db.query(Cliente).filter(Cliente.cliente_padrao == "S").first()
    if not cliente:
        cliente = Cliente(
            nmcliente="Consumidor nao identificado",
            emailcliente=EMAIL_CLIENTE_PADRAO,
            senhahashcli=hash_senha(uuid.uuid4().hex),
            sitcliente="ATIVO",
            emailconf="S",
            cliente_padrao="S",
        )
        db.add(cliente)
        db.commit()
        db.refresh(cliente)
    return loja, cliente


@router.get("/contexto")
def contexto(payload: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    loja, cliente = _contexto_caixa(payload, db)
    estrutura_disponivel = point.estrutura_disponivel(db)
    terminal = db.get(CaixaTerminalPoint, loja.loja_id) if estrutura_disponivel else None
    point_habilitada = (
        point.point_habilitada() and terminal is not None
        and gateway_ativo() == GatewayCheckout.MERCADO_PAGO
    )
    return {
        "cliente_id": cliente.cliente_id,
        "cliente_nome": cliente.nmcliente,
        "loja_id": loja.loja_id,
        "organizacao_id": loja.organizacao_id,
        "nmloja": loja.nmloja,
        "vrtaxaprod": float(loja.vrtaxaprod or 0),
        "vrtaxaing": float(loja.vrtaxaing or 0),
        "point_habilitada": point_habilitada,
        "point_pix_disponivel": point_habilitada,
        "terminal_vinculado": terminal is not None,
        "estoque_disponivel": estrutura_disponivel,
    }


@router.post("/carrinho/itens")
def adicionar_item_caixa(dados: CaixaItemIn, payload: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    loja, cliente = _contexto_caixa(payload, db)
    point.exigir_caixa_livre(db, loja.loja_id, int(payload["sub"]))
    produto = db.query(Produto).filter(
        Produto.produto_id == dados.produto_id,
        Produto.organizacao_id == loja.organizacao_id,
        Produto.sitproduto == "ATIVO",
    ).first()
    if not produto:
        raise HTTPException(404, "Produto não encontrado nesta loja.")
    return _adicionar_item(
        AddItemIn(
            cliente_id=cliente.cliente_id, usuario_id=int(payload["sub"]),
            organizacao_id=loja.organizacao_id, loja_id=loja.loja_id, idtipoproduto="P",
            produto_id=produto.produto_id, cardapioitem_id=dados.cardapioitem_id,
            qt=dados.quantidade, obs=dados.observacao,
            ignorar_beneficio_automatico=True,
        ),
        db,
    )


@router.delete("/carrinho/itens/{produto_id}/um")
def remover_uma_unidade_caixa(
    produto_id: int,
    observacao: str = "",
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    loja, cliente = _contexto_caixa(payload, db)
    point.exigir_caixa_livre(db, loja.loja_id, int(payload["sub"]))
    carrinho = db.query(Carrinho).filter(
        Carrinho.cliente_id == cliente.cliente_id,
        Carrinho.loja_id == loja.loja_id,
        Carrinho.usuario_id == int(payload["sub"]),
        Carrinho.sitcarrinho == "ABERTO",
    ).first()
    if not carrinho:
        raise HTTPException(404, "Carrinho aberto nao encontrado")
    item = db.query(ItCarrinho).filter(
        ItCarrinho.carrinho_id == carrinho.carrinho_id,
        ItCarrinho.produto_id == produto_id,
        ItCarrinho.dsobsitcar == (observacao.strip() or None),
    ).order_by(
        ItCarrinho.dtcriacao.desc(),
        ItCarrinho.itcarrinho_id.desc(),
    ).first()
    if not item:
        raise HTTPException(404, "Produto nao encontrado no carrinho")
    quantidade = int(item.qtitcarrinho or 1)
    if quantidade > 1:
        item.qtitcarrinho = quantidade - 1
    else:
        db.delete(item)
    db.commit()
    return {"ok": True, "produto_id": produto_id, "quantidade_removida": 1}


@router.get("/carrinho")
def consultar_carrinho(payload: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    loja, cliente = _contexto_caixa(payload, db)
    try:
        return get_carrinho(
            db, cliente.cliente_id, loja.loja_id, int(payload["sub"])
        )
    except HTTPException as exc:
        if exc.status_code not in {400, 404}:
            raise
        return {
            "carrinho_id": 0,
            "usuario_id": int(payload["sub"]),
            "itens": [],
            "total": 0,
        }


@router.delete("/carrinho")
def limpar_carrinho_caixa(
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    loja, cliente = _contexto_caixa(payload, db)
    point.exigir_caixa_livre(db, loja.loja_id, int(payload["sub"]))
    carrinho = db.query(Carrinho).filter(
        Carrinho.cliente_id == cliente.cliente_id,
        Carrinho.loja_id == loja.loja_id,
        Carrinho.usuario_id == int(payload["sub"]),
        Carrinho.sitcarrinho == "ABERTO",
    ).first()
    if not carrinho:
        return {"ok": True, "itens_removidos": 0}
    removidos = db.query(ItCarrinho).filter(
        ItCarrinho.carrinho_id == carrinho.carrinho_id
    ).delete(synchronize_session=False)
    db.commit()
    return {"ok": True, "itens_removidos": removidos}


def _publicado_caixa(db: Session, loja_id: int) -> dict:
    try:
        return cardapio_publicado(loja_id, db)
    except HTTPException as erro:
        if erro.status_code != 404:
            raise
        return {"categorias": []}


def _categorias_caixa(cardapio: dict, estoque: dict, *, apenas_pagos: bool = False) -> list[dict]:
    categorias = []
    for categoria in cardapio["categorias"]:
        produtos = []
        for item in categoria["itens"]:
            if item["sitproduto"] == "ATIVO" and (not apenas_pagos or item["vrprecofinal"] > 0):
                linha = estoque.get(item["produto_id"])
                produtos.append({
                    "produto_id": item["produto_id"], "nome": item["nmproduto"],
                    "cardapioitem_id": item["cardapioitem_id"],
                    "preco": item["vrprecofinal"], "saldo": linha.saldo if linha else None,
                    "reservado": linha.reservado if linha else 0,
                    "preco_original": item.get("vrpreco"),
                    "descricao": item.get("dsproduto"),
                    "foto": item.get("urlfotoproduto"),
                })
        if produtos:
            categorias.append({
                "id": categoria.get("categoria_id"),
                "nome": categoria.get("nmcategoria"),
                "icone": categoria.get("dsicone"),
                "itens": produtos,
            })
    return categorias


def _estoque_catalogo(db: Session, loja_id: int) -> dict:
    if not point.estrutura_disponivel(db):
        return {}
    return {linha.produto_id: linha for linha in db.query(CaixaEstoque).filter_by(loja_id=loja_id).all()}


def _produtos_caixa(db: Session, loja_id: int) -> list[dict]:
    produtos = {}
    for categoria in _categorias_caixa(_publicado_caixa(db, loja_id), _estoque_catalogo(db, loja_id)):
        for item in categoria["itens"]:
            produtos.setdefault(item["produto_id"], {
                campo: item[campo] for campo in (
                    "produto_id", "nome", "cardapioitem_id", "preco", "saldo", "reservado",
                )
            })
    return list(produtos.values())


def _contexto_cashier(payload: dict, db: Session) -> tuple[Loja, Cliente]:
    if str(payload.get("dscargo") or "").upper() != "CASHIER":
        raise HTTPException(403, "Acesso exclusivo para usuários Cashier.")
    return _contexto_caixa(payload, db)


@router.get("/produtos")
def produtos_caixa(payload: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    loja, _ = _contexto_cashier(payload, db)
    return _produtos_caixa(db, loja.loja_id)


@router.get("/cardapio")
def cardapio_caixa(payload: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    loja, _ = _contexto_cashier(payload, db)
    cardapio = _publicado_caixa(db, loja.loja_id)
    estoque = _estoque_catalogo(db, loja.loja_id)
    ofertas = ofertas_do_cardapio(db, loja.loja_id, cardapio)
    for oferta in ofertas:
        for item in oferta["itens"]:
            if produto_brinde_id := item.get("produto_brinde_id"):
                brinde = estoque.get(produto_brinde_id)
                item["saldo_brinde"] = max(0, brinde.saldo - brinde.reservado) if brinde else 0
    return {
        "categorias": _categorias_caixa(cardapio, estoque, apenas_pagos=True),
        "ofertas": ofertas,
        "vendas_habilitadas": cardapio.get("vendas_habilitadas", True),
    }


@router.get("/checkout/point/ultimo")
def ultimo_point(payload: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    loja, cliente = _contexto_cashier(payload, db)
    if not point.estrutura_disponivel(db):
        return {}
    registro = point.pedidos_point(db, loja.loja_id).filter(
        CheckoutMercadoPago.cliente_id == cliente.cliente_id,
        CaixaPagamentoPoint.usuario_id == int(payload["sub"]),
    ).order_by(CheckoutMercadoPago.checkout_mercadopago_id.desc()).first()
    return point.resumo_para_caixa(*registro) if registro else {}


@router.post("/checkout/point")
async def checkout_point(
    dados: CaixaCobrancaIn, payload: dict = Depends(get_usuario_logado), db: Session = Depends(get_db),
):
    loja, cliente = _contexto_cashier(payload, db)
    if not point.point_habilitada():
        raise HTTPException(409, "Cobranças pela Point estão desativadas neste ambiente.")
    exigir_gateway(GatewayCheckout.MERCADO_PAGO)
    point.exigir_estrutura(db)
    usuario_id = int(payload["sub"])
    selecao = dados.selecao
    anterior = point.pedido_da_selecao(db, loja.loja_id, usuario_id, selecao.id) if selecao else None
    if anterior and anterior[0].status not in point.EM_ABERTO:
        return point.resumo_para_caixa(*anterior)
    pendente = anterior or point.pedido_pendente(db, loja.loja_id, usuario_id)
    conta_id = pendente[0].lojamercadopago_id if pendente else None
    token, conta = await point.credencial_point(db, loja.loja_id, conta_id)
    checkout, tentativa, nova = await point.preparar(
        db, loja_id=loja.loja_id, cliente_id=cliente.cliente_id, usuario_id=usuario_id,
        conta_id=conta.lojamercadopago_id, valor=dados.valor, pix=dados.meio == "PIX",
        selecao_id=selecao.id if selecao else None,
        selecao=[item.model_dump() for item in selecao.itens] if selecao else None,
    )
    if checkout.status not in point.EM_ABERTO:
        return point.resumo_para_caixa(checkout, tentativa)
    if checkout.lojamercadopago_id != conta.lojamercadopago_id:
        raise HTTPException(409, "A cobrança em andamento pertence a outra conta da loja.")
    resultado = await point.despachar(db, checkout, tentativa, token, inicial=nova)
    return point.resumo_para_caixa(checkout, tentativa, resultado=resultado)


def _pedido_point_do_caixa(checkout_id: int, payload: dict, db: Session):
    loja, cliente = _contexto_cashier(payload, db)
    if not point.estrutura_disponivel(db):
        raise HTTPException(404, "Cobrança Point não encontrada.")
    registro = point.pedidos_point(db, loja.loja_id).filter(
        CheckoutMercadoPago.checkout_mercadopago_id == checkout_id,
        CheckoutMercadoPago.cliente_id == cliente.cliente_id,
        CaixaPagamentoPoint.usuario_id == int(payload["sub"]),
    ).first()
    if not registro:
        raise HTTPException(404, "Cobrança Point não encontrada.")
    return registro


@router.post("/checkout/point/{checkout_id}/reenviar")
async def reenviar_point(
    checkout_id: int, payload: dict = Depends(get_usuario_logado), db: Session = Depends(get_db),
):
    checkout, tentativa = _pedido_point_do_caixa(checkout_id, payload, db)
    if checkout.status not in {"ENVIANDO", "INCERTO"}:
        return point.resumo_para_caixa(checkout, tentativa)
    if not point.point_habilitada():
        raise HTTPException(409, "Cobranças pela Point estão desativadas neste ambiente.")
    exigir_gateway(GatewayCheckout.MERCADO_PAGO)
    token, _ = await point.credencial_point(db, checkout.loja_id, checkout.lojamercadopago_id)
    resultado = await point.despachar(db, checkout, tentativa, token, inicial=False)
    return point.resumo_para_caixa(checkout, tentativa, resultado=resultado)


@router.get("/checkout/point/{checkout_id}")
async def consultar_point(
    checkout_id: int, payload: dict = Depends(get_usuario_logado), db: Session = Depends(get_db),
):
    checkout, tentativa = _pedido_point_do_caixa(checkout_id, payload, db)
    if checkout.status not in point.EM_ABERTO:
        return point.resumo_para_caixa(checkout, tentativa)
    token, _ = await point.credencial_point(db, checkout.loja_id, checkout.lojamercadopago_id)
    resultado = await point.consultar(db, checkout, token)
    return point.resumo_para_caixa(checkout, tentativa, resultado=resultado)


def _autorizar_configuracao(db: Session, loja_id: int, payload: dict):
    validar_mutacao_loja(payload, int(payload.get("organizacao_id") or 0), loja_id)
    loja = db.query(Loja).filter_by(loja_id=loja_id, organizacao_id=payload["organizacao_id"]).first()
    if not loja:
        raise HTTPException(404, "Loja não encontrada na organização.")


@router.get("/lojas/{loja_id}/configuracao")
def configuracao_caixa(loja_id: int, payload: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    _autorizar_configuracao(db, loja_id, payload)
    point.exigir_estrutura(db)
    terminal = db.get(CaixaTerminalPoint, loja_id)
    return {"terminal_id": terminal.terminal_id if terminal else None, "produtos": _produtos_caixa(db, loja_id)}


@router.get("/lojas/{loja_id}/terminais-point")
async def terminais_point(loja_id: int, payload: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    _autorizar_configuracao(db, loja_id, payload)
    point.exigir_estrutura(db)
    token, _ = await point.credencial_point(db, loja_id)
    return await mp.listar_terminais(token)


@router.get("/lojas/{loja_id}/terminal-point")
def obter_terminal(loja_id: int, payload: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    _autorizar_configuracao(db, loja_id, payload)
    point.exigir_estrutura(db)
    terminal = db.get(CaixaTerminalPoint, loja_id)
    return {"terminal_id": terminal.terminal_id if terminal else None}


@router.put("/lojas/{loja_id}/terminal-point")
async def configurar_terminal(
    loja_id: int, dados: CaixaTerminalIn, payload: dict = Depends(get_usuario_logado), db: Session = Depends(get_db),
):
    _autorizar_configuracao(db, loja_id, payload)
    point.exigir_estrutura(db)
    token, conta = await point.credencial_point(db, loja_id)
    terminal = next((t for t in await mp.listar_terminais(token) if t.get("id") == dados.terminal_id), None)
    if not terminal or terminal.get("operating_mode") != "PDV" or not terminal.get("store_id") or not terminal.get("pos_id"):
        raise HTTPException(409, "Escolha uma Point em modo PDV, vinculada ao caixa da conta Mercado Pago da loja.")
    config = point.travar_vinculo_terminal(db, loja_id)
    novo_vinculo = {
        "terminal_id": dados.terminal_id,
        "lojamercadopago_id": conta.lojamercadopago_id,
        "mp_store_id": str(terminal["store_id"]),
        "mp_pos_id": str(terminal["pos_id"]),
    }
    if config and all(getattr(config, campo) == valor for campo, valor in novo_vinculo.items()):
        return {"terminal_id": config.terminal_id}

    agora = point._agora_utc()
    if not config:
        config = CaixaTerminalPoint(loja_id=loja_id)
        db.add(config)
    else:
        point.registrar_periodo_terminal(db, config, agora, encerrar=True)
    for campo, valor in novo_vinculo.items():
        setattr(config, campo, valor)
    point.registrar_periodo_terminal(db, config, agora)
    try:
        db.commit()
    except IntegrityError as erro:
        db.rollback()
        raise HTTPException(409, "Este terminal já está vinculado a outra loja.") from erro
    return {"terminal_id": config.terminal_id}


@router.delete("/lojas/{loja_id}/terminal-point")
def desassociar_terminal(
    loja_id: int, terminal_id: str = Query(min_length=1, max_length=120),
    payload: dict = Depends(get_usuario_logado), db: Session = Depends(get_db),
):
    _autorizar_configuracao(db, loja_id, payload)
    point.exigir_estrutura(db)
    config = point.travar_vinculo_terminal(db, loja_id)
    if config is not None:
        if config.terminal_id != terminal_id:
            raise HTTPException(409, "O terminal da loja mudou. Atualize a tela antes de desassociar.")
        point.registrar_periodo_terminal(db, config, point._agora_utc(), encerrar=True)
        db.delete(config)
        db.commit()
    return {"terminal_id": None}


@router.put("/lojas/{loja_id}/estoque/{produto_id}")
def ajustar_estoque(
    loja_id: int, produto_id: int, dados: CaixaEstoqueIn,
    payload: dict = Depends(get_usuario_logado), db: Session = Depends(get_db),
):
    _autorizar_configuracao(db, loja_id, payload)
    point.exigir_estrutura(db)
    point.travar_loja(db, loja_id)
    if produto_id not in {item["produto_id"] for item in _produtos_caixa(db, loja_id)}:
        raise HTTPException(404, "Produto não encontrado no cardápio publicado da loja.")
    linha = db.get(CaixaEstoque, (loja_id, produto_id))
    if linha and dados.saldo < linha.reservado:
        raise HTTPException(409, "O saldo deve cobrir as unidades reservadas em pagamentos pendentes.")
    if linha:
        linha.saldo = dados.saldo
    else:
        linha = CaixaEstoque(loja_id=loja_id, produto_id=produto_id, saldo=dados.saldo)
        db.add(linha)
    db.commit()
    return {"produto_id": produto_id, "saldo": linha.saldo, "reservado": linha.reservado}


def _tickets_da_venda(venda: Venda, loja: Loja, db: Session) -> dict:
    itens = db.query(ItVenda, Produto).join(
        Produto, Produto.produto_id == ItVenda.produto_id
    ).filter(
        ItVenda.venda_id == venda.venda_id
    ).order_by(ItVenda.itvenda_id).all()
    return {
        "status": "PAGO",
        "venda_id": venda.venda_id,
        "tickets": [
            {
                "itvenda_id": item.itvenda_id,
                "produto": produto.nmproduto,
                "observacao": item.dsobsitvenda,
                "valor": float(item.vrunititvenda or 0),
                "qr_token": item.qrtokenitvenda,
                "loja": loja.nmloja,
            }
            for item, produto in itens
        ],
    }


@router.get("/vendas/ultima/tickets")
def tickets_ultima_venda(
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    loja, cliente = _contexto_caixa(payload, db)
    venda = db.query(Venda).filter(
        Venda.loja_id == loja.loja_id,
        Venda.cliente_id == cliente.cliente_id,
        Venda.usuario_id == int(payload["sub"]),
        Venda.sitvenda == "PAGA",
    ).order_by(Venda.venda_id.desc()).first()
    if not venda:
        raise HTTPException(404, "Nenhuma venda paga encontrada para este caixa")
    return _tickets_da_venda(venda, loja, db)
