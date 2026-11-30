from datetime import datetime
from typing import Any

from fastapi.responses import JSONResponse

from app.utils.datetime_utils import FUSO_BRASIL


# Datas sem offset geradas pela API e pela sessão MySQL são horários civis de
# Brasília. Datas com offset explícito devem ser convertidas para esse fuso.
_CAMPOS_DATA_OPERACIONAL = {
    "criado_em",
    "atualizado_em",
    "dtaceite",
    "dtalteracao",
    "dtcancelamento",
    "dtconfirmacao",
    "dtconftranspagvenda",
    "dtcompra",
    "dtconversao",
    "dtcriacao",
    "dtdisponibilizacao",
    "dtentregaitvenda",
    "dtexpiracao",
    "dtexpiraitvenda",
    "dtisencao",
    "dtliberacao",
    "dtmovimento",
    "dtpagamento",
    "dtpreparacao",
    "dtretirada",
    "dtpublicacao",
    "dtultatu",
    "dtultima_mensagem",
    "dtultimaverificacao",
    "dtultimoacesso",
    "dtutilizacao",
    "dtvalidacao",
    "dtvenda",
    "data_compra",
    "data_expiracao",
    "data_validacao",
}


def _data_local_sem_fuso(valor: Any, *, manter_fuso: bool = False) -> Any:
    if isinstance(valor, datetime):
        data = valor
    elif isinstance(valor, str):
        try:
            data = datetime.fromisoformat(valor.replace("Z", "+00:00"))
        except ValueError:
            return valor
    else:
        return valor

    if data.tzinfo is None:
        data = data.replace(tzinfo=FUSO_BRASIL)
    local = data.astimezone(FUSO_BRASIL)
    if not manter_fuso:
        local = local.replace(tzinfo=None)
    return local.isoformat(timespec="seconds")


def datas_operacionais_no_fuso_local(conteudo: Any) -> Any:
    if isinstance(conteudo, list):
        return [datas_operacionais_no_fuso_local(item) for item in conteudo]
    if isinstance(conteudo, tuple):
        return [datas_operacionais_no_fuso_local(item) for item in conteudo]
    if not isinstance(conteudo, dict):
        return conteudo

    convertido = {}
    for chave, valor in conteudo.items():
        if str(chave).lower() in _CAMPOS_DATA_OPERACIONAL and valor is not None:
            # Algumas versões do app interpretam prazos sem offset como UTC.
            # Sempre identificar o fuso dos prazos evita antecipar o vencimento.
            convertido[chave] = _data_local_sem_fuso(
                valor, manter_fuso=str(chave).lower() in {'data_expiracao', 'dtexpiracao'}
            )
        else:
            convertido[chave] = datas_operacionais_no_fuso_local(valor)
    return convertido


class ClubbarJSONResponse(JSONResponse):
    """Entrega datas automáticas no horário brasileiro esperado pelos apps."""

    def render(self, content: Any) -> bytes:
        return super().render(datas_operacionais_no_fuso_local(content))
