from sqlalchemy import Column, String

from app.database import Base


class UnidadeMedida(Base):
    __tablename__ = 'unidade_medida'

    codigo = Column(String(30), primary_key=True)
    nome = Column(String(80), nullable=False)
    grandeza = Column(String(40), nullable=False)
