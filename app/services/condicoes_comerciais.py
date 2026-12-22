from decimal import Decimal, InvalidOperation

from fastapi import HTTPException


def condicoes_negociadas(anuidade, mensalidade, taxa_produtos, prazo_anuidade=None,
                         prazo_mensalidade=None, prazo_produtos=None, *, tipo_venda=None) -> str:
    def linha(nome, valor, prazo, percentual=False, apos_prazo=None):
        valor = Decimal(str(valor))
        unidade = f"{valor:.2f}%".replace('.', ',') if percentual else f"R$ {valor:.2f}".replace('.', ',')
        inicio = f"{nome}: {unidade}"
        if valor == 0:
            inicio += " (isenção)"
        if prazo is None:
            return inicio + ", sem prazo determinado."
        meses = 'mês' if prazo == 1 else 'meses'
        return (f"{inicio} durante {prazo} {meses} a partir da assinatura. "
                + (apos_prazo or "Após esse prazo, o valor será negociado entre as partes."))

    mensalidade_posterior = None
    if prazo_mensalidade is not None:
        inicio = f"A partir do {prazo_mensalidade + 1}º mês, "
        faixa_produtos = (
            "a mensalidade será negociada entre R$ 190,00 e R$ 390,00 "
            "conforme o volume de vendas de produtos."
        )
        faixa_ingressos = (
            "a mensalidade poderá ser negociada pelo valor mínimo de R$ 190,00 "
            "ou ficar isenta, conforme o volume de vendas de ingressos."
        )
        if tipo_venda == "INGRESSOS":
            mensalidade_posterior = inicio + faixa_ingressos
        else:
            mensalidade_posterior = inicio + faixa_produtos
            if tipo_venda == "AMBOS":
                mensalidade_posterior += " Para parceiros com venda de ingressos, " + faixa_ingressos

    return '\n'.join((linha('Anuidade', anuidade, prazo_anuidade),
                      linha('Mensalidade', mensalidade, prazo_mensalidade, apos_prazo=mensalidade_posterior),
                      linha('Taxa de produtos', taxa_produtos, prazo_produtos, True)))


def condicoes_comerciais(modalidade: str, mensalidade: object | None, *, anuidade_padrao=None, mensalidade_padrao=None) -> tuple[str, Decimal | None]:
    """Valida a modalidade e devolve o texto a ser incluído no contrato."""
    if anuidade_padrao is not None and mensalidade_padrao is not None:
        if modalidade not in ("EXPERIENCIA", "MENSALIDADE"):
            raise HTTPException(422, "Selecione a modalidade comercial do contrato.")
        anuidade = Decimal(str(anuidade_padrao))
        mensal = Decimal(str(mensalidade_padrao))
        if mensalidade is not None:
            try:
                informado = Decimal(str(mensalidade))
                if not informado.is_finite() or informado != mensal:
                    raise ValueError
            except (InvalidOperation, TypeError, ValueError):
                raise HTTPException(422, "A mensalidade informada difere do valor acordado no contrato. Atualize a página e tente novamente.")
        def valor_texto(nome, valor):
            return f"{nome}: isenta" if valor == 0 else f"{nome}: R$ {valor:.2f}".replace('.', ',')
        valores = f"{valor_texto('Anuidade', anuidade)}; {valor_texto('mensalidade', mensal)}."
        if modalidade == "EXPERIENCIA":
            return ("A anuidade e a mensalidade são isentas nos primeiros três meses a partir da assinatura. "
                    f"Após esse período, aplicam-se os valores acordados: {valores}"), mensal
        return f"Valores acordados desde o início da parceria: {valores}", mensal
    if modalidade == "EXPERIENCIA":
        if mensalidade is not None:
            raise HTTPException(422, "A mensalidade será negociada após o período gratuito.")
        texto = (
            "Os primeiros três meses de uso da plataforma são gratuitos, contados a partir da assinatura. "
            "Após esse prazo, a mensalidade será negociada entre as partes conforme o faturamento; "
            "nenhuma cobrança automática será iniciada sem acordo posterior."
        )
        return texto, None
    if modalidade != "MENSALIDADE":
        raise HTTPException(422, "Selecione a modalidade comercial do contrato.")
    try:
        valor = Decimal(str(mensalidade))
        if not valor.is_finite() or valor <= 0 or valor > Decimal("99999999.99") or valor.as_tuple().exponent < -2:
            raise ValueError
    except (InvalidOperation, TypeError, ValueError):
        raise HTTPException(422, "Informe uma mensalidade válida e maior que zero.")
    formatado = f"{valor:.2f}".replace(".", ",")
    return f"A mensalidade negociada desde o início da parceria é de R$ {formatado}.", valor
