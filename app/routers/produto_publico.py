"""Imagem pública, não indexável, do QR Code de retirada de um produto."""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont

from app.database import get_db
from app.models.itvenda import ItVenda
from app.models.venda import Venda
from app.services.ingresso_qrcode_service import dados_qr_produto, gerar_qr_png


router = APIRouter(prefix="/publico/produtos", tags=["Produtos públicos"])


def _imagem_situacao_produto(mensagem: str) -> bytes:
    imagem = Image.new("RGB", (520, 180), "white")
    desenho = ImageDraw.Draw(imagem)
    try:
        fonte = ImageFont.truetype("DejaVuSans.ttf", 29)
    except OSError:
        fonte = ImageFont.load_default(size=29)
    desenho.text((260, 90), mensagem, font=fonte, fill="#414141", anchor="mm")
    arquivo = BytesIO()
    imagem.save(arquivo, format="PNG")
    return arquivo.getvalue()


@router.get("/{token}/qr.png")
def baixar_qr_produto(token: str, db: Session = Depends(get_db)):
    """Retorna o QR válido ou uma imagem informando que ele não pode ser usado.

    O token opaco é aleatório; a rota não expõe nome, e-mail ou outros dados
    do cliente. O anexo PNG do e-mail continua disponível offline.
    """
    if len(token) < 24:
        raise HTTPException(status_code=404, detail="Produto não encontrado.")

    registro = (
        db.query(ItVenda, Venda.sitvenda)
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .filter(
            ItVenda.qrtokenitvenda == token,
            ItVenda.tipoitem == "PRODUTO",
        )
        .first()
    )
    if not registro:
        raise HTTPException(status_code=404, detail="Produto não encontrado.")
    item, situacao_venda = registro
    if item.sititvenda == "CANCELADO" or situacao_venda == "CANCELADA":
        conteudo = _imagem_situacao_produto("Produto cancelado")
    elif item.identregaitvenda == "SIM":
        conteudo = _imagem_situacao_produto("Produto já resgatado")
    elif item.sititvenda == "ATIVO" and situacao_venda == "PAGA":
        conteudo = gerar_qr_png(dados_qr_produto(item.qrtokenitvenda))
    else:
        raise HTTPException(status_code=404, detail="Produto não encontrado.")

    return Response(
        content=conteudo,
        media_type="image/png",
        headers={
            "Cache-Control": "private, no-store, max-age=0",
            "X-Robots-Tag": "noindex, nofollow",
        },
    )
