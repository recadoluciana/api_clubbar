from sqlalchemy import BigInteger, Column, ForeignKey, Integer, Numeric, String

from app.database import Base


class CheckoutCieloGooglePay(Base):
    __tablename__ = 'checkout_cielo_google_pay'

    pedido = Column(String(32), primary_key=True)
    carrinho_id = Column(BigInteger, ForeignKey('carrinho.carrinho_id'), nullable=False, index=True)
    loja_id = Column(BigInteger, ForeignKey('loja.loja_id'), nullable=False)
    cliente_id = Column(BigInteger, ForeignKey('cliente.cliente_id'), nullable=False)
    venda_id = Column(BigInteger, ForeignKey('venda.venda_id'), unique=True)
    merchant_id = Column(String(36), nullable=False)
    seller_id = Column(String(36), nullable=False)
    payment_id = Column(String(36), unique=True)
    token_hash = Column(String(64), nullable=False, unique=True)
    valor_centavos = Column(Integer, nullable=False)
    percentual = Column(Numeric(10, 2), nullable=False)
    status = Column(String(15), nullable=False, default='PENDENTE')
    dadosentrega = None
