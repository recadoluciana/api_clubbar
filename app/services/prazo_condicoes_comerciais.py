from calendar import monthrange
from datetime import datetime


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
