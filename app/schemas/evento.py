# app/schemas/evento.py
from datetime import datetime
from typing import Optional
from pydantic import BaseModel


class AtracaoResumoOut(BaseModel):
    atracao_id: int
    nmatracao: str
    urlbanneratracao: Optional[str] = None


class EventoOutBR(BaseModel):
    evento_id: int
    organizacao_id: int
    loja_id: int

    nmtituloevento: str
    dsdescevento: Optional[str] = None
    dspoliticacancelamento: Optional[str] = None

    dtinicioevento: datetime
    dtfimevento: datetime | None = None
    qtcapacidadeevento: int | None = None

    nmlocalevento: Optional[str] = None
    dsendlocevento: Optional[str] = None
    urlbannerevento: Optional[str] = None
    urlaudioevento: Optional[str] = None
    textonarracaoevento: Optional[str] = None
    urlnarracaoevento: Optional[str] = None

    statusevento: str

    nmloja: Optional[str] = None
    nmcidade: Optional[str] = None
    urllogoloja: Optional[str] = None
    total_vendas_loja: int = 0
    atracoes: list[AtracaoResumoOut] = []

class ListaEventoIn(BaseModel):
    cidade_id: int
