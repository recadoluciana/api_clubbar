from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException

REGRA_INICIO_PRAZOS = (
    "Os prazos são contados a partir da contratação ou do início da operação, "
    "o que ocorrer antes."
)


def condicoes_posteriores(prazo_mensalidade, prazo_produtos, *, tipo_venda=None) -> dict[str, str]:
    def mes(prazo):
        return "segundo" if prazo == 1 else f"{prazo + 1}º"

    condicoes = {}
    if prazo_mensalidade is not None:
        faixa_produtos = "entre R$ 190,00 e R$ 390,00, conforme o volume de vendas de produtos"
        faixa_ingressos = "R$ 190,00 ou isenção, conforme o volume de vendas de ingressos"
        faixa = faixa_ingressos if tipo_venda == "INGRESSOS" else faixa_produtos
        mensalidade = f"Mensalidade: {faixa}, a partir do {mes(prazo_mensalidade)} mês."
        if tipo_venda == "AMBOS":
            mensalidade += f" Para parceiros com venda de ingressos: {faixa_ingressos}."
        condicoes["mensalidade"] = mensalidade
    if prazo_produtos is not None:
        condicoes["produtos"] = (
            "Taxa de produtos: de 3% a 6%, conforme o volume de vendas, "
            f"a partir do {mes(prazo_produtos)} mês."
        )
    return condicoes


def condicoes_negociadas(anuidade, mensalidade, taxa_produtos, prazo_anuidade=None,
                         prazo_mensalidade=None, prazo_produtos=None, *, tipo_venda=None,
                         inicio_operacao: date | None = None) -> str:
    def linha(nome, valor, prazo, percentual=False, apos_prazo=None):
        valor = Decimal(str(valor))
        unidade = f"{valor:.2f}%".replace('.', ',') if percentual else f"R$ {valor:.2f}".replace('.', ',')
        inicio = f"{nome}: {unidade}"
        if valor == 0:
            inicio += " (isenção)"
        if prazo is None:
            return inicio + ", sem prazo determinado."
        meses = 'mês' if prazo == 1 else 'meses'
        return (f"{inicio} durante {prazo} {meses}. "
                + (apos_prazo or "Após esse prazo, o valor será negociado entre as partes."))

    data_operacao = (
        inicio_operacao.strftime("%d/%m/%Y") if inicio_operacao
        else "data da primeira venda paga e confirmada no Clubbar"
    )
    posteriores = condicoes_posteriores(prazo_mensalidade, prazo_produtos, tipo_venda=tipo_venda)
    return '\n'.join((
        f"Início de operação: {data_operacao}.",
        REGRA_INICIO_PRAZOS,
        linha('Anuidade', anuidade, prazo_anuidade),
        linha('Mensalidade', mensalidade, prazo_mensalidade, apos_prazo=posteriores.get("mensalidade")),
        linha('Taxa de produtos', taxa_produtos, prazo_produtos, True, posteriores.get("produtos")),
    ))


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
