from __future__ import annotations

from datetime import datetime, date, timedelta
from typing import Any, Dict, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.venda import Venda
from app.models.pagvenda import PagVenda
from app.models.loja import Loja
from app.models.itvenda import ItVenda
from app.models.carrinho import Carrinho
from app.models.itcarrinho import ItCarrinho
from app.models.beneficio_produto import BeneficioProdutoCampanha, BeneficioProdutoResgate, BeneficioProdutoGrupo, BeneficioProdutoGrupoItem
from app.services.cortesia_produto_service import validar_cortesias_da_venda
from app.utils.datetime_utils import FUSO_BRASIL

def set_venda_como_paga(
    db: Session,
    *,
    venda_id: int,
    gateway: str = "ASAAS",
    payload: Optional[Dict[str, Any]] = None,
    finalizar_carrinho: bool = True,
) -> dict:
    """
    - PagVenda.sitpagvenda = PAGO
    - Venda.sitvenda = PAGA
    - define dtconftranspagvenda
    - guarda idtransacaopagvenda (charge_id do PagBank)
    - calcula a validade dos produtos conforme a configuração da loja
    - fecha carrinho e limpa itens
    Chamar dentro de: with db.begin():
    """
    payload = payload or {}

    charge = (payload.get("charges") or [{}])[0]
    qr_code = (payload.get("qr_codes") or [{}])[0]

    charge_id = (
        charge.get("id")
        or qr_code.get("id")
        or payload.get("id")
    )

    charge_status = (
        charge.get("status")
        or qr_code.get("status")
        or payload.get("status")
        or "PAID"
    )

    venda = (
        db.query(Venda)
        .filter(Venda.venda_id == venda_id)
        .with_for_update()
        .first()
    )
    if not venda:
        raise HTTPException(status_code=404, detail="Venda não encontrada")

    pag = (
        db.query(PagVenda)
        .filter(PagVenda.venda_id == venda_id)
        .order_by(PagVenda.pagvenda_id.desc())
        .with_for_update()
        .first()
    )
    if not pag:
        raise HTTPException(status_code=404, detail="PagVenda não encontrada")

    # idempotência
    if (pag.sitpagvenda or "").upper() == "PAGO" and (venda.sitvenda or "").upper() == "PAGA":
        return {"ok": True, "already_processed": True, "venda_id": venda_id}

    if (venda.tipovenda or "").upper() == "PRODUTO":
        validar_cortesias_da_venda(db, venda_id)

    # atualiza status
    pag.sitpagvenda = "PAGO"
    pag.provedor = gateway or "ASAAS"
    pag.dtconftranspagvenda = datetime.now()
    pag.dtultatu = datetime.now()

    # guarda id da transação (charge id)
    if charge_id:
        pag.idtransacaopagvenda = str(charge_id)

    # venda
    venda.sitvenda = "PAGA"
    venda.dtultatu = datetime.now()
    # Benefícios resgatados somente são consumidos depois da confirmação real
    # do pagamento; uma tentativa de checkout abandonada não os elimina.
    db.query(BeneficioProdutoResgate).filter(
        BeneficioProdutoResgate.beneficioprodutoresgate_id.in_(
            db.query(ItVenda.beneficioprodutoresgate_id).filter(
                ItVenda.venda_id == venda_id,
                ItVenda.beneficioprodutoresgate_id.is_not(None),
            )
        )
    ).update({"situacao": "USADO", "venda_id": venda_id}, synchronize_session=False)

    # Se o cliente comprou o produto por outra promoção, a compra concluída
    # também encerra o giro anterior, sem acumular os descontos. Um giro que
    # esteja em outro pagamento pendente permanece reservado àquela compra.
    if venda.cliente_id and venda.dtcriacao:
        produtos_pagos = (db.query(ItVenda.produto_id)
            .filter(ItVenda.venda_id == venda_id, ItVenda.tipoitem == "PRODUTO",
                    ItVenda.sititvenda == "ATIVO", ItVenda.vrunititvenda > 0))
        resultados = (db.query(BeneficioProdutoResgate)
            .join(BeneficioProdutoCampanha, BeneficioProdutoCampanha.beneficioprodutocampanha_id == BeneficioProdutoResgate.campanha_id)
            .filter(BeneficioProdutoResgate.cliente_id == venda.cliente_id,
                    BeneficioProdutoResgate.produto_id.in_(produtos_pagos),
                    BeneficioProdutoResgate.situacao.in_(("SORTEADO", "DISPONIVEL")),
                    BeneficioProdutoResgate.dtresgate <= venda.dtcriacao,
                    BeneficioProdutoCampanha.tipo == "ROLETA",
                    BeneficioProdutoCampanha.loja_id == venda.loja_id,
                    BeneficioProdutoCampanha.organizacao_id == venda.organizacao_id)
            .with_for_update().all())
        for resultado in resultados:
            outro_pagamento = (db.query(ItVenda.itvenda_id)
                .join(Venda, Venda.venda_id == ItVenda.venda_id)
                .filter(ItVenda.beneficioprodutoresgate_id == resultado.beneficioprodutoresgate_id,
                        ItVenda.sititvenda == "ATIVO", Venda.sitvenda == "PENDENTE",
                        Venda.venda_id != venda_id).first())
            if not outro_pagamento:
                resultado.situacao = "USADO"
                resultado.venda_id = venda_id

    # Ingressos não expiram. Produtos expiram somente quando a loja
    # mantém o controle de validade habilitado.
    loja = (
        db.query(Loja)
        .filter(
            Loja.loja_id == venda.loja_id,
            Loja.organizacao_id == venda.organizacao_id,
        )
        .first()
    )
    db.query(ItVenda).filter(ItVenda.venda_id == venda_id).update(
        {"dtexpiraitvenda": None},
        synchronize_session=False,
    )

    controla_validade = (
        (getattr(loja, "idvalidadeprod", "S") or "S").upper() == "S"
        if loja
        else True
    )
    nr_dias = int(getattr(loja, "nrdiavalidade", 0) or 0) if loja else 0

    if controla_validade and nr_dias > 0:
        data_expira = datetime.now(FUSO_BRASIL).date() + timedelta(days=nr_dias)
        db.query(ItVenda).filter(
            ItVenda.venda_id == venda_id,
            ItVenda.tipoitem == "PRODUTO",
        ).update(
            {"dtexpiraitvenda": data_expira},
            synchronize_session=False,
        )

    # A roleta associa a campanha pelo resgate; pacotes e descontos, pelo item.
    itens = db.query(ItVenda).filter(
        ItVenda.venda_id == venda_id, ItVenda.tipoitem == "PRODUTO"
    ).all()
    ids_diretos = {i.beneficioprodutocampanha_id for i in itens if i.beneficioprodutocampanha_id}
    ids_resgates = {i.beneficioprodutoresgate_id for i in itens if i.beneficioprodutoresgate_id}
    resgates = {r.beneficioprodutoresgate_id: r.campanha_id for r in db.query(BeneficioProdutoResgate).filter(
        BeneficioProdutoResgate.beneficioprodutoresgate_id.in_(ids_resgates)
    ).all()} if ids_resgates else {}
    campanhas_ids = ids_diretos | set(resgates.values())
    campanhas = {c.beneficioprodutocampanha_id: c for c in db.query(BeneficioProdutoCampanha).filter(
        BeneficioProdutoCampanha.beneficioprodutocampanha_id.in_(campanhas_ids)
    ).all()} if campanhas_ids else {}
    ids_grupo = {i.grupoitem_id for i in itens if i.grupoitem_id}
    validades_grupo = dict(db.query(BeneficioProdutoGrupoItem.grupoitem_id, BeneficioProdutoGrupo.validade_ticket_dias)
        .join(BeneficioProdutoGrupo, BeneficioProdutoGrupo.grupo_id == BeneficioProdutoGrupoItem.grupo_id)
        .filter(BeneficioProdutoGrupoItem.grupoitem_id.in_(ids_grupo)).all()) if ids_grupo else {}
    for item in itens:
        campanha_id = item.beneficioprodutocampanha_id or resgates.get(item.beneficioprodutoresgate_id)
        campanha = campanhas.get(campanha_id)
        dias = campanha.validade_ticket_dias if campanha else validades_grupo.get(item.grupoitem_id)
        if dias:
            item.dtexpiraitvenda = datetime.now(FUSO_BRASIL).date() + timedelta(days=dias)

    # fecha carrinho + limpa itens
    carrinho_id = venda.carrinho_id
    carrinho_ok = False
    if finalizar_carrinho and carrinho_id:
        carrinho = (
            db.query(Carrinho)
            .filter(Carrinho.carrinho_id == carrinho_id)
            .with_for_update()
            .first()
        )
        if carrinho:
            carrinho.sitcarrinho = "FECHADO"
            db.query(ItCarrinho).filter(ItCarrinho.carrinho_id == carrinho_id).delete(
                synchronize_session=False
            )
            carrinho_ok = True

    return {
        "ok": True,
        "venda_id": venda_id,
        "charge_status": charge_status,
        "idtransacaopagvenda": pag.idtransacaopagvenda,
        "carrinho_fechado": carrinho_ok,
    }


def set_venda_como_cancelada(
    db: Session,
    *,
    venda_id: int,
    gateway: str = "ASAAS",
    payload: Optional[Dict[str, Any]] = None,
    limpar_carrinho: bool = False,
) -> dict:
    payload = payload or {}

    charge = (payload.get("charges") or [{}])[0]

    charge_id = (
        charge.get("id")
        or payload.get("id")
    )

    charge_status = (
        charge.get("status")
        or payload.get("status")
        or ""
    )

    venda = (
        db.query(Venda)
        .filter(Venda.venda_id == venda_id)
        .with_for_update()
        .first()
    )
    if not venda:
        raise HTTPException(status_code=404, detail="Venda não encontrada")

    pag = (
        db.query(PagVenda)
        .filter(PagVenda.venda_id == venda_id)
        .order_by(PagVenda.pagvenda_id.desc())
        .with_for_update()
        .first()
    )
    if not pag:
        raise HTTPException(status_code=404, detail="PagVenda não encontrada")

    if (
        (pag.sitpagvenda or "").upper() == "CANCELADO"
        and (venda.sitvenda or "").upper() == "CANCELADA"
    ):
        return {"ok": True, "already_processed": True, "venda_id": venda_id}

    pag.sitpagvenda = "CANCELADO"
    pag.provedor = gateway or "ASAAS"
    pag.dtconftranspagvenda = datetime.now()
    pag.dtultatu = datetime.now()

    if charge_id:
        pag.idtransacaopagvenda = str(charge_id)

    venda.sitvenda = "CANCELADA"
    venda.dtultatu = datetime.now()
    from app.services.cashback_service import cancelar_cashback_da_venda
    cancelar_cashback_da_venda(db, venda_id)

    carrinho_id = venda.carrinho_id
    carrinho_fechado = False
    itens_removidos = False

    if limpar_carrinho and carrinho_id:
        carrinho = (
            db.query(Carrinho)
            .filter(Carrinho.carrinho_id == carrinho_id)
            .with_for_update()
            .first()
        )

        if carrinho:
            carrinho.sitcarrinho = "FECHADO"
            carrinho_fechado = True

            db.query(ItCarrinho).filter(
                ItCarrinho.carrinho_id == carrinho_id
            ).delete(synchronize_session=False)

            itens_removidos = True

    return {
        "ok": True,
        "venda_id": venda_id,
        "charge_status": charge_status,
        "idtransacaopagvenda": pag.idtransacaopagvenda,
        "carrinho_fechado": carrinho_fechado,
        "itens_removidos": itens_removidos,
    }
