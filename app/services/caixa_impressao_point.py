"""Envia à Point as fichas de retirada de vendas confirmadas no caixa."""

import asyncio
import logging
import threading
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from textwrap import wrap
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException
from PIL import Image, ImageDraw, ImageFont, ImageOps
from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import SessionLocal, engine
from app.models.caixa_point import CaixaImpressaoPoint, CaixaPagamentoPoint, CaixaTerminalPoint
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.itvenda import ItVenda
from app.models.venda import Venda
from app.services import mercado_pago_point as mp
from app.services.ingresso_qrcode_service import dados_qr_produto, gerar_qr_png
from app.services.mercado_pago_service import obter_token_loja
from app.utils.datetime_utils import FUSO_BRASIL


logger = logging.getLogger(__name__)
_parar = threading.Event()
_fichas_disponiveis = threading.Event()
_thread: threading.Thread | None = None
INTERVALO_CONSULTA = timedelta(seconds=8)
INTERVALO_FILA_OCUPADA = timedelta(seconds=15)


@lru_cache(maxsize=1)
def _logo_termica() -> Image.Image:
    caminho = Path(__file__).resolve().parents[1] / "static" / "logo_coruja_clubbar.png"
    with Image.open(caminho) as original:
        logo = ImageOps.invert(original.convert("L"))
    logo.thumbnail((235, 70), Image.Resampling.LANCZOS)
    return logo.point(lambda pixel: 255 if pixel >= 145 else 0, mode="1")


def gerar_ficha_png(produto: str, venda_id: int, token: str) -> bytes:
    """Gera uma cópia da ficha para apresentação ou impressão fora da Point."""
    largura = 384
    logo = _logo_termica()
    linhas = wrap(" ".join(produto.split()) or "Produto Clubbar", width=22)
    fonte_produto = ImageFont.load_default(size=28)
    maior_linha = max(fonte_produto.getlength(linha) for linha in linhas)
    if maior_linha > largura - 24:
        fonte_produto = ImageFont.load_default(size=int(28 * (largura - 24) / maior_linha))
    fonte_legenda = ImageFont.load_default(size=21)
    with Image.open(BytesIO(gerar_qr_png(dados_qr_produto(token)))) as qr:
        topo_nome = 16 + logo.height + 18
        topo_venda = topo_nome + len(linhas) * 33 + 5
        topo_qr = topo_venda + 33
        papel = Image.new("1", (largura, topo_qr + qr.height + 32), 1)
        papel.paste(logo, ((largura - logo.width) // 2, 10))
        papel.paste(qr, ((largura - qr.width) // 2, topo_qr))

    texto = ImageDraw.Draw(papel)
    for indice, linha in enumerate(linhas):
        texto.text((largura // 2, topo_nome + indice * 33), linha, 0, fonte_produto, anchor="mt")
    texto.text((largura // 2, topo_venda), f"Venda #{venda_id}", 0, fonte_legenda, anchor="mt")
    texto.text((largura // 2, papel.height - 27), "Ficha de retirada", 0, fonte_legenda, anchor="mt")
    arquivo = BytesIO()
    papel.save(arquivo, format="PNG")
    return arquivo.getvalue()


def _gerar_ficha_texto(produto: str, venda_id: int, token: str) -> str:
    # Chaves no nome do produto poderiam ser interpretadas como tags da Point.
    nome = produto.replace("{", "(").replace("}", ")")
    return (
        f"{{center}}{{w}}Clubbar{{/w}}{{br}}{{b}}{nome}{{/b}}{{br}}"
        f"Venda #{venda_id}{{br}}Ficha de retirada{{br}}"
        f"{{qr}}{dados_qr_produto(token)}{{/qr}}{{/center}}"
    )


def enfileirar_fichas(db: Session, checkout: CheckoutMercadoPago, tentativa: CaixaPagamentoPoint) -> None:
    if checkout.status != "PAGO" or not checkout.venda_id:
        return
    nomes = {
        item["produto_id"]: " ".join((item.get("nmproduto") or "").split())
        for item in tentativa.itens
    }
    nomes.update({
        item["produto_brinde_id"]: item["nome_brinde"]
        for item in tentativa.itens if item.get("produto_brinde_id") and item.get("nome_brinde")
    })
    db.flush()
    try:
        # A fila só fica disponível ao worker depois do commit do pagamento.
        with db.begin_nested():
            fichas = db.query(ItVenda).filter_by(
                venda_id=checkout.venda_id, tipoitem="PRODUTO", sititvenda="ATIVO", qtitvenda=1,
            ).all()
            db.add_all([
                CaixaImpressaoPoint(
                    itvenda_id=ficha.itvenda_id,
                    checkout_id=checkout.checkout_mercadopago_id,
                    nome_produto=nomes.get(ficha.produto_id) or "Produto Clubbar",
                    tentar_em=checkout.dtconfirmacao,
                )
                for ficha in fichas
            ])
    except SQLAlchemyError:
        logger.exception("Não foi possível enfileirar as fichas da venda %s", checkout.venda_id)


async def _processar_uma(db: Session, agora: datetime) -> bool:
    tarefa = (
        db.query(CaixaImpressaoPoint)
        .filter(CaixaImpressaoPoint.tentar_em <= agora)
        .order_by(CaixaImpressaoPoint.tentar_em, CaixaImpressaoPoint.itvenda_id)
        .with_for_update(skip_locked=True)
        .first()
    )
    if not tarefa:
        return False

    checkout = db.get(CheckoutMercadoPago, tarefa.checkout_id)
    tentativa = db.get(CaixaPagamentoPoint, tarefa.checkout_id)
    ficha = db.get(ItVenda, tarefa.itvenda_id)
    venda = db.get(Venda, ficha.venda_id)
    loja_id = checkout.loja_id
    if (
        venda.loja_id != loja_id or checkout.status != "PAGO" or checkout.venda_id != venda.venda_id
        or venda.sitvenda != "PAGA" or ficha.sititvenda != "ATIVO" or ficha.identregaitvenda != "NAO"
        or (ficha.dtexpiraitvenda and ficha.dtexpiraitvenda < datetime.now(FUSO_BRASIL).date())
    ):
        tarefa.tentar_em = None
        return True

    terminal = db.get(CaixaTerminalPoint, loja_id, with_for_update=True)
    if (
        not terminal or terminal.terminal_id != tentativa.terminal_id
        or terminal.lojamercadopago_id != checkout.lojamercadopago_id
    ):
        tarefa.tentar_em = None
        logger.warning("Ficha %s não enviada porque o vínculo da Point mudou", tarefa.itvenda_id)
        return True

    if not tarefa.acao_id:
        consulta_pendente = (
            db.query(CaixaImpressaoPoint.tentar_em)
            .join(CaixaPagamentoPoint, CaixaPagamentoPoint.checkout_id == CaixaImpressaoPoint.checkout_id)
            .filter(
                CaixaPagamentoPoint.terminal_id == terminal.terminal_id,
                CaixaImpressaoPoint.acao_id.is_not(None),
                CaixaImpressaoPoint.tentar_em.is_not(None),
            )
            .order_by(CaixaImpressaoPoint.tentar_em)
            .limit(1)
            .scalar()
        )
        if consulta_pendente is not None:
            tarefa.tentar_em = max(agora + INTERVALO_CONSULTA, consulta_pendente)
            return True

    try:
        # A renovação OAuth pode fazer commit. Usa outra sessão para preservar
        # os bloqueios da ficha e do vínculo até o retorno do Mercado Pago.
        with SessionLocal() as credenciais:
            token, _ = await obter_token_loja(credenciais, loja_id, checkout.lojamercadopago_id)
        referencia_base = f"{checkout.external_reference}/fichas/{tarefa.itvenda_id}"
        referencia = str(uuid5(NAMESPACE_URL, referencia_base))
        if tarefa.acao_id:
            status, referencia_atual = await mp.consultar_impressao(
                token, acao_id=tarefa.acao_id, terminal_id=terminal.terminal_id,
            )
            if status in {"processed", "failed", "canceled"}:
                tarefa.tentar_em = None
                if status != "processed":
                    logger.warning("Impressão da ficha %s encerrada com status %s", tarefa.itvenda_id, status)
                return True
            if status != "expired":
                tarefa.tentar_em = agora + INTERVALO_CONSULTA
                return True
            # Só a ação original pode ter um segundo envio. Recriar ações
            # expiradas indefinidamente impede a Point de receber cobranças.
            if referencia_atual != referencia:
                tarefa.tentar_em = None
                logger.warning("Impressão da ficha %s encerrada após expirar", tarefa.itvenda_id)
                return True
            referencia = str(uuid5(NAMESPACE_URL, f"{referencia_base}/{tarefa.acao_id}/texto"))
        conteudo = _gerar_ficha_texto(tarefa.nome_produto, venda.venda_id, ficha.qrtokenitvenda)
        tarefa.acao_id = await mp.enviar_impressao(
            token, terminal_id=terminal.terminal_id, referencia=referencia,
            subtipo="custom", conteudo=conteudo,
        )
        tarefa.tentativas = 0
        tarefa.tentar_em = agora + INTERVALO_CONSULTA
        return True
    except mp.FilaPointOcupada:
        tarefa.tentar_em = agora + INTERVALO_FILA_OCUPADA
        return True
    except mp.OrdemPointRecusada:
        logger.warning("Mercado Pago recusou a impressão da ficha %s", tarefa.itvenda_id)
    except (HTTPException, OSError, ValueError):
        tarefa.tentativas += 1
        tarefa.tentar_em = agora + timedelta(seconds=min(300, 15 * 2 ** min(tarefa.tentativas - 1, 5)))
        logger.warning("A impressão da ficha %s será tentada novamente", tarefa.itvenda_id)
        return True
    tarefa.tentar_em = None
    return True


async def _executar() -> None:
    while not _parar.is_set():
        # Limpa antes da consulta para preservar o sinal de um commit concorrente.
        _fichas_disponiveis.clear()
        try:
            with SessionLocal.begin() as db:
                agora = datetime.now(timezone.utc).replace(tzinfo=None)
                processou = await _processar_uma(db, agora)
            if processou:
                continue
        except Exception:
            logger.exception("Falha no processamento da fila de impressão Point")
        if not _parar.is_set():
            _fichas_disponiveis.wait(2)


def notificar_fichas_disponiveis() -> None:
    _fichas_disponiveis.set()


def iniciar() -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    try:
        if not inspect(engine).has_table(CaixaPagamentoPoint.__tablename__):
            logger.warning("A impressão Point depende da estrutura da Frente de Caixa")
            return
        CaixaImpressaoPoint.__table__.create(bind=engine, checkfirst=True)
    except SQLAlchemyError:
        logger.exception("Não foi possível preparar a fila de impressão Point")
        return
    _parar.clear()
    _thread = threading.Thread(
        target=lambda: asyncio.run(_executar()), daemon=True, name="impressao-point",
    )
    _thread.start()


def encerrar() -> None:
    _parar.set()
    _fichas_disponiveis.set()
