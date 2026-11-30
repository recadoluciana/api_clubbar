"""Notificações de produto enviadas após a confirmação da venda."""

import logging
from urllib.parse import urljoin, urlsplit

from sqlalchemy.orm import Session

from app.models.cliente import Cliente
from app.models.itvenda import ItVenda
from app.models.loja import Loja
from app.models.produto import Produto
from app.models.venda import Venda
from app.services.email_service import enviar_produtos_confirmados
from app.services.ingresso_qrcode_service import dados_qr_produto
from app.services.public_urls import url_api_publica

logger = logging.getLogger(__name__)


def _url_foto_produto(base_url: str, caminho: str | None) -> str:
    caminho = (caminho or "").strip()
    if not caminho:
        return ""
    url = urljoin(f"{base_url}/", caminho)
    partes = urlsplit(url)
    return url if partes.scheme in {"http", "https"} and partes.netloc else ""


def enviar_confirmacao_produtos_sem_bloquear(db: Session, venda_id: int) -> None:
    """O resgate já foi confirmado; falhas de e-mail não devem desfazê-lo."""
    try:
        enviar_produtos_confirmados_da_venda(db, venda_id)
    except Exception:
        logger.exception("Falha ao enviar confirmação de produtos da venda %s", venda_id)


def enviar_produtos_confirmados_da_venda(db: Session, venda_id: int) -> bool:
    """Envia, em uma única mensagem, os QR Codes dos produtos da venda."""
    registros = (
        db.query(ItVenda, Cliente, Loja, Produto)
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .join(Cliente, Cliente.cliente_id == Venda.cliente_id)
        .join(Loja, Loja.loja_id == Venda.loja_id)
        .outerjoin(Produto, Produto.produto_id == ItVenda.produto_id)
        .filter(
            ItVenda.venda_id == venda_id,
            ItVenda.tipoitem == "PRODUTO",
            ItVenda.sititvenda == "ATIVO",
            Venda.sitvenda == "PAGA",
        )
        .order_by(ItVenda.itvenda_id)
        .all()
    )
    if not registros:
        return False

    _, cliente, _, _ = registros[0]
    if not (cliente.emailcliente or "").strip():
        return False

    base_url = url_api_publica()
    produtos: list[dict[str, str]] = []
    for item, _, loja, produto in registros:
        token = (item.qrtokenitvenda or "").strip()
        if not token:
            continue
        produtos.append(
            {
                "produto": produto.nmproduto if produto else "Produto Clubbar",
                "loja": loja.nmloja or "Estabelecimento Clubbar",
                "qr_url": f"{base_url}/publico/produtos/{token}/qr.png",
                "dados_qr": dados_qr_produto(token),
                "foto_url": _url_foto_produto(base_url, produto.urlfotoproduto if produto else None),
                "descricao": (produto.dsproduto or "") if produto else "",
                "quantidade": str(item.qtitvenda or 1),
                "validade": item.dtexpiraitvenda.strftime("%d/%m/%Y") if item.dtexpiraitvenda else "",
            }
        )

    if not produtos:
        return False
    enviar_produtos_confirmados(
        destinatario=cliente.emailcliente.strip(),
        nome_cliente=cliente.nmcliente or "cliente",
        produtos=produtos,
    )
    return True
