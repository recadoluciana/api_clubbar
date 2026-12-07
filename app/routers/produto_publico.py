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


def _imagem_situacao_produto(mensagem: str, *, data_retirada=None, entregue_por=None) -> bytes:
    try:
        titulo = ImageFont.truetype("DejaVuSans.ttf", 46)
        detalhe = ImageFont.truetype("DejaVuSans.ttf", 30)
    except OSError:
        titulo = ImageFont.load_default(size=46)
        detalhe = ImageFont.load_default(size=30)

    linhas = []
    if data_retirada is not None or entregue_por is not None:
        linhas.append(f"Retirado em: {data_retirada or 'Não informado'}")
        linhas.append(f"Entregue por: {entregue_por or 'Não informado'}")
    # Nomes longos devem continuar legíveis no espaço do QR dentro do e-mail.
    medidor = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    ajustadas = []
    for linha in linhas:
        atual = ''
        for palavra in linha.split():
            candidata = f'{atual} {palavra}'.strip()
            if atual and medidor.textlength(candidata, font=detalhe) > 480:
                ajustadas.append(atual)
                atual = palavra
            else:
                atual = candidata
            while medidor.textlength(atual, font=detalhe) > 480:
                corte = len(atual)
                while corte > 1 and medidor.textlength(atual[:corte], font=detalhe) > 480:
                    corte -= 1
                ajustadas.append(atual[:corte])
                atual = atual[corte:]
        if atual:
            ajustadas.append(atual)
    altura = max(180, 120 + 40 * len(ajustadas))
    imagem = Image.new("RGB", (520, altura), "white")
    desenho = ImageDraw.Draw(imagem)
    desenho.text((260, 55 if ajustadas else 90), mensagem, font=titulo, fill="#222222", anchor="mm")
    for indice, linha in enumerate(ajustadas):
        desenho.text((260, 110 + indice * 40), linha, font=detalhe, fill="#414141", anchor="mm")
    arquivo = BytesIO()
    imagem.save(arquivo, format="PNG")
    return arquivo.getvalue()


@router.get("/{token}/qr.png")
def baixar_qr_produto(token: str, db: Session = Depends(get_db)):
    """Retorna o QR válido ou uma imagem informando que ele não pode ser usado.

    O token opaco é aleatório; após a retirada, a imagem pode incluir a data
    e o nome de quem registrou a entrega. O anexo permanece disponível offline.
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
        data = item.dtentregaitvenda
        data_formatada = data.strftime('%d/%m/%Y às %H:%M') if data else 'Não informado'
        nome = (item.nmuserentregaitvenda or '').strip() or 'Não informado'
        conteudo = _imagem_situacao_produto("Produto retirado", data_retirada=data_formatada, entregue_por=nome)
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
