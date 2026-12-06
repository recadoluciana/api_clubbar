"""Vínculos locais dos clientes aos cofres das contas vendedoras."""
from sqlalchemy.orm import Session

from app.models.cliente_mercadopago import ClienteMercadoPago


def buscar_vinculo(db: Session, cliente_id: int, conta_id: int) -> ClienteMercadoPago | None:
    return db.query(ClienteMercadoPago).filter_by(
        cliente_id=cliente_id, lojamercadopago_id=conta_id,
    ).first()


def registrar_vinculo(db: Session, cliente_id: int, conta_id: int, customer_id: str) -> ClienteMercadoPago:
    vinculo = ClienteMercadoPago(
        cliente_id=cliente_id, lojamercadopago_id=conta_id, customer_id=customer_id,
    )
    db.add(vinculo)
    db.flush()
    return vinculo
