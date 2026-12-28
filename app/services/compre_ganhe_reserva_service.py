from collections import Counter
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.beneficio_produto import BeneficioProdutoCampanha
from app.models.reserva_compre_ganhe import ReservaCompreGanhe
from app.models.carrinho import Carrinho
from app.models.itcarrinho import ItCarrinho
from app.models.produto import Produto
from app.utils.datetime_utils import FUSO_BRASIL


def reservar_para_pagamento(
    db: Session, *, itens: list[dict], carrinho_id: int, referencia: str,
    snapshot_point: bool = False,
) -> None:
    """Reserva na abertura de pagamento, serializando por campanha; não confirma transação."""
    quantidades = Counter()
    for item in itens:
        if item.get("produto_brinde_id"):
            campanha_id = int(item.get("campanha_id") or 0)
            quantidade = int(item.get("qtitcarrinho") or item.get("qt_prod") or 1)
            if campanha_id <= 0 or quantidade <= 0:
                raise HTTPException(409, "Promoção inválida no carrinho.")
            quantidades[campanha_id] += quantidade
    if not quantidades:
        return
    carrinho = db.query(Carrinho).filter(Carrinho.carrinho_id == carrinho_id).with_for_update().first()
    if not carrinho or carrinho.sitcarrinho != ("FECHADO" if snapshot_point else "ABERTO"):
        raise HTTPException(409, "O carrinho não está disponível.")
    recebido = Counter()
    for item in itens:
        if item.get("produto_brinde_id"):
            recebido[(int(item["campanha_id"]), int(item["produto_id"]), int(item["produto_brinde_id"]))] += int(item.get("qtitcarrinho") or item.get("qt_prod") or 1)
    if not snapshot_point:
        atual = Counter()
        for linha in db.query(ItCarrinho).filter(ItCarrinho.carrinho_id == carrinho_id, ItCarrinho.produto_brinde_id.is_not(None)).with_for_update().all():
            atual[(int(linha.beneficioprodutocampanha_id or 0), int(linha.produto_id), int(linha.produto_brinde_id))] += int(linha.qtitcarrinho or 1)
        if atual != recebido:
            raise HTTPException(409, "O carrinho mudou. Atualize-o antes de pagar.")
    if db.query(ReservaCompreGanhe).filter_by(carrinho_id=carrinho_id, situacao="RESERVADA").filter(ReservaCompreGanhe.referencia != referencia).with_for_update().first():
        raise HTTPException(409, "Há um pagamento pendente para esta promoção. Aguarde a confirmação ou o cancelamento.")
    for campanha_id in sorted(quantidades):
        campanha = db.query(BeneficioProdutoCampanha).filter(
            BeneficioProdutoCampanha.beneficioprodutocampanha_id == campanha_id
        ).with_for_update().first()
        agora = datetime.now(FUSO_BRASIL).replace(tzinfo=None)
        if (not campanha or campanha.tipo != "COMPRE_GANHE" or campanha.situacao != "ATIVA"
                or campanha.dthrinicio > agora or (campanha.dthrfim and campanha.dthrfim < agora)):
            raise HTTPException(409, "Esta promoção não está mais disponível. Remova-a do carrinho.")
        for (cid, produto_id, brinde_id), _ in recebido.items():
            if cid != campanha_id:
                continue
            brinde = db.query(Produto).filter_by(produto_id=brinde_id, organizacao_id=campanha.organizacao_id, sitproduto="ATIVO").with_for_update().first()
            if produto_id != campanha.produto_id or brinde_id != campanha.produto_brinde_id or not brinde:
                raise HTTPException(409, "A promoção foi alterada. Remova-a do carrinho e adicione novamente.")
        anterior = db.query(ReservaCompreGanhe).filter_by(referencia=referencia, campanha_id=campanha_id).first()
        if anterior:
            if anterior.situacao != "RESERVADA" or anterior.quantidade != quantidades[campanha_id] or anterior.carrinho_id != carrinho_id:
                raise HTTPException(409, "A reserva da promoção não corresponde ao carrinho.")
            continue
        # Leitura bloqueante vê reservas já confirmadas mesmo sob REPEATABLE READ.
        reservas = db.query(ReservaCompreGanhe).filter(
            ReservaCompreGanhe.campanha_id == campanha_id,
            ReservaCompreGanhe.situacao.in_(("RESERVADA", "CONSUMIDA")),
        ).with_for_update().all()
        usados = sum(int(reserva.quantidade) for reserva in reservas)
        if campanha.qtlimite is not None and int(usados) + quantidades[campanha_id] > campanha.qtlimite:
            raise HTTPException(409, "Os brindes desta promoção se esgotaram. Remova a promoção do carrinho.")
        db.add(ReservaCompreGanhe(campanha_id=campanha_id, carrinho_id=carrinho_id,
                                  referencia=referencia, quantidade=quantidades[campanha_id], situacao="RESERVADA"))
        db.flush()


def concluir_reserva(db: Session, *, referencia: str, venda_id: int, itens: list[dict] | None = None) -> None:
    reservas = db.query(ReservaCompreGanhe).filter_by(referencia=referencia).with_for_update().all()
    if not reservas:
        raise HTTPException(409, "Pagamento sem reserva da promoção. É necessária a conciliação.")
    if itens is not None:
        esperados = Counter()
        for item in itens:
            if item.get("produto_brinde_id"):
                esperados[int(item["campanha_id"])] += int(item.get("qtitcarrinho") or item.get("qt_prod") or 1)
        recebidos = Counter({int(r.campanha_id): int(r.quantidade) for r in reservas})
        if esperados != recebidos:
            raise HTTPException(409, "A reserva da promoção diverge do pagamento. É necessária a conciliação.")
    for reserva in reservas:
        if reserva.situacao == "CONSUMIDA" and reserva.venda_id == venda_id:
            continue
        if reserva.situacao != "RESERVADA":
            raise HTTPException(409, "A reserva da promoção precisa de conciliação.")
        reserva.situacao = "CONSUMIDA"
        reserva.venda_id = venda_id


def liberar_reserva(db: Session, *, referencia: str) -> None:
    db.query(ReservaCompreGanhe).filter_by(referencia=referencia, situacao="RESERVADA").update(
        {"situacao": "LIBERADA"}, synchronize_session=False)
