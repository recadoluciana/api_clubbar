from pydantic import BaseModel, Field
from typing import Optional, Literal


class AddItemIn(BaseModel):
    cliente_id: int
    usuario_id: Optional[int] = None
    organizacao_id: int
    loja_id: int
    idtipoproduto: Literal["P", "I"]

    produto_id: Optional[int] = None
    cardapioitem_id: Optional[int] = None
    beneficio_resgate_id: Optional[int] = None
    ignorar_beneficio_automatico: bool = False
    preco_normal: bool = False
    campanha_id: Optional[int] = None
    grupoitem_id: Optional[int] = Field(default=None, gt=0)
    lote_id: Optional[int] = None

    qt: int = Field(ge=1, le=999, default=1)
    obs: Optional[str] = None

    nmparticipante: str | None = None
    cpfparticipante: str | None = None

class AddItemOut(BaseModel):
    carrinho_id: int
    itcarrinho_id: int
    produto_id: int
    qt: int
    obs: Optional[str] = None
    nmparticipante: str | None = None
    cpfparticipante: str | None = None


class CarrinhoItemAgrupadoOut(BaseModel):
    carrinho_id: int
    produto_id: int
    campanha_id: Optional[int] = None
    dsobsitcar: Optional[str] = None
    qtitcarrinho: int

    nmproduto: Optional[str] = None
    vrprecoprod: Optional[float] = None
    img: Optional[str] = None


class LojaCarrinhoOut(BaseModel):
    loja_id: int
    organizacao_id: int
    nmloja: str
    dsbairroloja: Optional[str] = None
    urllogoloja: Optional[str] = None
    total_itens: int

class AlterarParticipanteIn(BaseModel):
    nmparticipante: str
    cpfparticipante: str
