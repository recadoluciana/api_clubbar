from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, ForeignKey, Numeric, String, Text
from app.database import Base


class Receita(Base):
    __tablename__ = 'receita'
    receita_id = Column(BigInteger, primary_key=True, autoincrement=True)
    organizacao_id = Column(BigInteger, ForeignKey('organizacao.organizacao_id'), nullable=False, index=True)
    pai_id = Column(BigInteger, ForeignKey('receita.receita_id'), nullable=True, index=True)
    nome = Column(String(120), nullable=False)
    tipo = Column(String(10), nullable=False)  # GRUPO ou RECEITA
    modo_preparo = Column(Text, nullable=True)
    fotos_json = Column(Text, nullable=True)


class ReceitaIngrediente(Base):
    __tablename__ = 'receita_ingrediente'
    __table_args__ = (
        CheckConstraint('(produto_id IS NULL) <> (subreceita_id IS NULL)', name='ck_receita_ingrediente_tipo'),
        CheckConstraint('quantidade > 0', name='ck_receita_ingrediente_quantidade'),
    )
    ingrediente_id = Column(BigInteger, primary_key=True, autoincrement=True)
    receita_id = Column(BigInteger, ForeignKey('receita.receita_id'), nullable=False, index=True)
    produto_id = Column(BigInteger, ForeignKey('produto.produto_id'), nullable=True)
    subreceita_id = Column(BigInteger, ForeignKey('receita.receita_id'), nullable=True)
    quantidade = Column(Numeric(14, 4), nullable=False)
    unidade = Column(String(30), nullable=False)
