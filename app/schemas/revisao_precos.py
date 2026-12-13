from pydantic import BaseModel, Field


class PrecoRevisadoIn(BaseModel):
    itcarrinho_id: int = Field(gt=0)
    preco_atual: float = Field(ge=0)


class RevisarPrecosIn(BaseModel):
    cliente_id: int = Field(gt=0)
    itens: list[PrecoRevisadoIn] = Field(min_length=1)
