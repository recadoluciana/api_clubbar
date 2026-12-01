from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from app.database import Base


class ReservaCompreGanhe(Base):
    __tablename__ = "reserva_compre_ganhe"
    __table_args__ = (UniqueConstraint("referencia", "campanha_id", name="uq_reserva_cg_referencia_campanha"),)
    reserva_compre_ganhe_id = Column(BigInteger, primary_key=True, autoincrement=True)
    campanha_id = Column(BigInteger, ForeignKey("beneficioprodutocampanha.beneficioprodutocampanha_id"), nullable=False, index=True)
    carrinho_id = Column(BigInteger, nullable=False, index=True)
    referencia = Column(String(140), nullable=False, index=True)
    quantidade = Column(Integer, nullable=False)
    situacao = Column(String(20), nullable=False, default="RESERVADA")
    venda_id = Column(BigInteger, ForeignKey("venda.venda_id"), nullable=True)
    dtcriacao = Column(DateTime, nullable=False, server_default=func.current_timestamp())
