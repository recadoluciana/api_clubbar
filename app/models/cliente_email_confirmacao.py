from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Integer, String

from app.database import Base


class ClienteEmailConfirmacao(Base):
    __tablename__ = 'cliente_email_confirmacao'

    cliente_id = Column(BigInteger, ForeignKey('cliente.cliente_id', ondelete='CASCADE'), primary_key=True)
    token_hash = Column(String(64), nullable=False)
    enviado_em = Column(DateTime, nullable=False)
    tentativas = Column(Integer, nullable=False)
