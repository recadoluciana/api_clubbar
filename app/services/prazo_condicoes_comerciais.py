from calendar import monthrange
from datetime import datetime

from fastapi import HTTPException

from app.utils.datetime_utils import FUSO_BRASIL


def fim_prazo_meses(inicio: datetime, meses: int) -> datetime:
    indice = inicio.year * 12 + inicio.month - 1 + meses
    ano, mes = divmod(indice, 12)
    mes += 1
    return inicio.replace(year=ano, month=mes, day=min(inicio.day, monthrange(ano, mes)[1]))


def inicios_condicoes(contratos):
    """Reconstrói o início de cada condição a partir dos instrumentos aceitos."""
    inicios = {'anuidade': None, 'mensalidade': None, 'produtos': None}
    anterior = None
    for contrato in contratos:
        data = contrato.dtaceite
        for nome, valor, prazo in (
            ('anuidade', 'vranuidade', 'prazo_anuidade_meses'),
            ('mensalidade', 'vrmensalidade', 'prazo_mensalidade_meses'),
            ('produtos', 'vrtaxaprod', 'prazo_taxa_produtos_meses'),
        ):
            alterou = anterior is None or getattr(anterior, valor) != getattr(contrato, valor) or getattr(anterior, prazo) != getattr(contrato, prazo)
            if getattr(contrato, f'renova_{"taxa_produtos" if nome == "produtos" else nome}', False):
                alterou = True
            if alterou:
                inicios[nome] = data
        anterior = contrato
    return inicios


def exigir_taxa_produtos_negociada(loja, agora: datetime | None = None) -> None:
    prazo = getattr(loja, 'prazo_taxa_produtos_meses', None)
    if prazo is None:
        return
    inicio = getattr(loja, 'dtinicio_taxa_produtos', None)
    if not isinstance(prazo, int) or prazo < 1 or inicio is None:
        raise HTTPException(409, 'A condição comercial de produtos precisa ser regularizada pelo estabelecimento.')
    atual = agora or datetime.now(FUSO_BRASIL)
    # Datas contratuais são registradas no horário civil de Brasília sem fuso.
    atual = atual.replace(tzinfo=None)
    inicio = inicio.replace(tzinfo=None)
    if atual >= fim_prazo_meses(inicio, prazo):
        raise HTTPException(409, 'As vendas de produtos estão temporariamente indisponíveis enquanto o estabelecimento negocia suas condições comerciais.')


def exigir_condicao_para_itens(loja, itens) -> None:
    if any((item.get('idtipoproduto') or 'P').upper() != 'I' for item in itens):
        exigir_taxa_produtos_negociada(loja)
