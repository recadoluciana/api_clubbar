from datetime import datetime, time, timedelta


def hora_programacao(valor):
    """Aceita horários time ou timedelta retornados por drivers MySQL."""
    if valor is None or isinstance(valor, time):
        return valor
    if isinstance(valor, timedelta) and timedelta(0) <= valor < timedelta(days=1):
        segundos, micros = divmod(valor // timedelta(microseconds=1), 1_000_000)
        horas, segundos = divmod(segundos, 3600)
        minutos, segundos = divmod(segundos, 60)
        return time(int(horas), int(minutos), int(segundos), int(micros))
    raise ValueError('Horário de programação inválido.')


def programacao_vigente(item, agora: datetime) -> bool:
    if item.sitprogramacao != 'ATIVA':
        return False
    inicio, fim = hora_programacao(item.hrinicio), hora_programacao(item.hrfim)
    if item.dtinicio is not None and item.dtfim is not None and inicio is not None and fim is not None:
        if not datetime.combine(item.dtinicio, inicio) <= agora <= datetime.combine(item.dtfim, fim):
            return False
    else:
        # Programações legadas podem não ter datas ou horários completos.
        if item.dtinicio and agora.date() < item.dtinicio:
            return False
        if item.dtfim and agora.date() > item.dtfim:
            return False
        if inicio and fim and fim < inicio:
            if not (agora.time() >= inicio or agora.time() <= fim):
                return False
        elif (inicio and agora.time() < inicio) or (fim and agora.time() > fim):
            return False
    if item.diasemana:
        dia = agora.date()
        if inicio and fim and fim < inicio and agora.time() <= fim:
            dia -= timedelta(days=1)
        if item.diasemana != dia.isoweekday():
            return False
    return True
