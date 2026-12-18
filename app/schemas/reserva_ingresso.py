from decimal import Decimal
from pydantic import BaseModel, Field, field_validator


class ReservaIngressoCreate(BaseModel):
    cliente_id: int
    lote_id: int
    lotepreco_id: int
    beneficio_id: int | None = None
    tipo_beneficio: str | None = None
    quantidade: int = Field(ge=1, le=5)


class ItemReservaIngressoCreate(BaseModel):
    lote_id: int
    lotepreco_id: int
    beneficio_id: int | None = None
    tipo_beneficio: str | None = None
    quantidade: int = Field(ge=1, le=5)


class ReservaIngressoGrupoCreate(BaseModel):
    cliente_id: int
    itens: list[ItemReservaIngressoCreate] = Field(min_length=1, max_length=5)


class ParticipanteReservaIn(BaseModel):
    nome: str = Field(min_length=3, max_length=150)
    cpf: str
    beneficio_id: int | None = None

    @field_validator("cpf")
    @classmethod
    def normalizar_cpf(cls, value: str) -> str:
        cpf = "".join(char for char in value if char.isdigit())
        if len(cpf) != 11:
            raise ValueError("CPF deve possuir 11 dígitos")
        return cpf


class ParticipantesReservaUpdate(BaseModel):
    participantes: list[ParticipanteReservaIn]


class PagamentoReservaIn(BaseModel):
    cliente_id: int
    parcelas: int = Field(default=1, ge=1, le=12)
    card_token: str | None = None
    payment_method_id: str | None = None
    issuer_id: str | None = None
    payer_email: str | None = None
    payer_document: str | None = None
    device_id: str | None = None
    usar_cartao_global: bool = False
    cartao_salvo_id: str | None = Field(default=None, pattern=r'^[A-Za-z0-9_-]{1,128}$')
    usar_cartao_salvo: bool = False
    valor_total_confirmado: Decimal | None = Field(default=None, gt=0, decimal_places=2)

