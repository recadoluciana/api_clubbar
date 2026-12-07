from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, String, UniqueConstraint, func

from app.database import Base


class ClienteMercadoPagoGlobal(Base):
    """Identificador do cliente no cofre da aplicação; não guarda dados de cartão."""
    __tablename__ = 'cliente_mercadopago_global'

    cliente_id = Column(BigInteger, ForeignKey('cliente.cliente_id'), primary_key=True)
    conta_mp_id = Column(String(100), primary_key=True)
    customer_id = Column(String(128), nullable=False)
    dtcriacao = Column(DateTime, nullable=False, server_default=func.current_timestamp())
    __table_args__ = (UniqueConstraint('conta_mp_id', 'customer_id', name='uq_cliente_mp_global_customer'),)
