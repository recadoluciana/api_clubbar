from datetime import date, datetime
import re
from hashlib import sha256
from fastapi import HTTPException
from app.models.cidade import Cidade
from app.models.estado import Estado
from app.models.contratolead import LeadEstabelecimentoContrato
from app.models.contratopadrao import ContratoPadrao
from app.models.leadestabelecimento import LeadEstabelecimento, StatusLeadEstabelecimento
from app.models.leadparceiro import LeadParceiro
from app.models.taxapadrao import TaxaPadrao
from app.services.taxa_service import taxa_padrao_vigente
from app.services.condicoes_comerciais import condicoes_comerciais, condicoes_negociadas
from app.services.prazo_condicoes_comerciais import data_inicio_operacao
from app.utils.documento import normalizar_cpf_cnpj

TITULO_PRE_CONTRATO = "PRÉ-CONTRATO DE PARCERIA COMERCIAL CLUBBAR"


def _valor(valor: object | None, padrao: str = "não informado") -> str:
    texto = str(valor or "").strip()
    return texto or padrao


def _atividade_formatada(valor: str | None) -> str:
    nomes = {
        "BAR": "Bar",
        "CASA_NOTURNA": "Casa Noturna",
        "PRODUTOR_EVENTOS": "Produtor de Eventos",
        "CASA_EVENTOS": "Casa de Eventos",
        "RESTAURANTE": "Restaurante",
        "CONVENIENCIA": "Conveniência",
        "HAMBURGUERIA": "Hamburgueria",
        "PIZZARIA": "Pizzaria",
        "LANCHONETE": "Lanchonete",
    }
    codigo = _valor(valor)
    return nomes.get(codigo, codigo)


def _modalidade_venda_formatada(valor: str | None) -> str:
    nomes = {
        "PRODUTOS": "Venda de produtos",
        "INGRESSOS": "Venda de ingressos",
        "AMBOS": "Venda de produtos e ingressos",
    }
    codigo = _valor(valor)
    return nomes.get(codigo, codigo)


def endereco_contrato(estabelecimento: LeadEstabelecimento, cidade: Cidade | None, estado: Estado | None) -> str:
    complemento = f", {_valor(estabelecimento.complemento)}" if estabelecimento.complemento else ""
    return (
        f"{_valor(estabelecimento.endereco)}, {_valor(estabelecimento.numero)}{complemento}, "
        f"bairro {_valor(estabelecimento.bairro)}, {_valor(getattr(cidade, 'nmcidade', None))}/"
        f"{_valor(getattr(estado, 'sgestado', None))}, CEP {_valor(estabelecimento.cep)}"
    )


def campos_endereco_pendentes(estabelecimento: LeadEstabelecimento) -> list[str]:
    campos = {
        "CEP": len("".join(c for c in (estabelecimento.cep or "") if c.isdigit())) == 8,
        "endereço": bool((estabelecimento.endereco or "").strip()),
        "número": bool((estabelecimento.numero or "").strip()),
        "bairro": bool((estabelecimento.bairro or "").strip()),
        "estado": bool(estabelecimento.estado_id),
        "cidade": bool(estabelecimento.cidade_id),
    }
    return [nome for nome, preenchido in campos.items() if not preenchido]


def contrato_integral_vigente(db, estabelecimento_id: int):
    return db.query(LeadEstabelecimentoContrato).filter(
        LeadEstabelecimentoContrato.leadestabelecimento_id == estabelecimento_id,
        LeadEstabelecimentoContrato.tipoinstrumento.in_(("ORIGINAL", "SUBSTITUICAO")),
        LeadEstabelecimentoContrato.status == "ACEITO",
    ).order_by(
        LeadEstabelecimentoContrato.dtaceite.desc(),
        LeadEstabelecimentoContrato.leadestabelecimentocontrato_id.desc(),
    ).first()


def contrato_base(db, instrumento):
    while instrumento.contratoorigem_id is not None:
        origem = db.get(LeadEstabelecimentoContrato, instrumento.contratoorigem_id)
        if (origem is None or origem.leadestabelecimento_id != instrumento.leadestabelecimento_id
                or origem.leadestabelecimentocontrato_id >= instrumento.leadestabelecimentocontrato_id):
            raise HTTPException(409, "O instrumento não possui um contrato de origem válido.")
        instrumento = origem
    return instrumento


def _gerar_conteudo(
    estabelecimento: LeadEstabelecimento,
    lead: LeadParceiro,
    cidade: Cidade | None,
    estado: Estado | None,
    versao: str,
    taxa_produtos: float,
    taxa_ingressos: float,
    taxa_minima_ingresso: float,
    modelo: ContratoPadrao,
    nome_contratante: str,
    cpfcnpj_contratante: str,
    modalidade_comercial: str | None = None,
    mensalidade_acordada = None,
    anuidade_padrao = None,
    mensalidade_padrao = None,
    inicio_operacao: date | None = None,
) -> str:
    endereco = endereco_contrato(estabelecimento, cidade, estado)
    responsavel = _valor(estabelecimento.nmresponsavel, lead.nmresponsavel)
    telefone = _valor(estabelecimento.telefone_responsavel, estabelecimento.telefone or lead.telefone)
    email = _valor(estabelecimento.email_responsavel, estabelecimento.email or lead.email)
    valores = {
        "{{VERSAO}}": modelo.versao,
        "{{NOME_ESTABELECIMENTO}}": nome_contratante,
        "{{CPF_CNPJ}}": cpfcnpj_contratante,
        "{{RESPONSAVEL}}": responsavel,
        "{{TELEFONE}}": telefone,
        "{{EMAIL}}": email,
        "{{ENDERECO}}": endereco,
        "{{ATIVIDADE}}": _atividade_formatada(estabelecimento.tipo),
        "{{MODALIDADE_VENDA}}": _modalidade_venda_formatada(
            estabelecimento.tipovenda
        ),
        "{{TAXA_PRODUTOS}}": f"{taxa_produtos:.2f}",
        "{{TAXA_INGRESSOS}}": f"{taxa_ingressos:.2f}",
        "{{TAXA_MINIMA_INGRESSO}}": f"{taxa_minima_ingresso:.2f}",
        "{{TAXA_IMPLANTACAO}}": f"{float(modelo.vrimplantacao):.2f}",
    }
    conteudo = re.sub(
        r"\A(?:TERMO DE PARCERIA COMERCIAL CLUBBAR|CONTRATO DE PARCERIA(?: COMERCIAL)? CLUBBAR)(?=\r?\n|$)",
        TITULO_PRE_CONTRATO,
        modelo.conteudomodelo,
        count=1,
        flags=re.IGNORECASE,
    )
    termos_novos = anuidade_padrao is not None and mensalidade_padrao is not None
    condicoes = condicoes_negociadas(
        anuidade_padrao, mensalidade_padrao, taxa_produtos,
        estabelecimento.prazo_anuidade_meses, estabelecimento.prazo_mensalidade_meses,
        estabelecimento.prazo_taxa_produtos_meses,
        tipo_venda=estabelecimento.tipovenda, inicio_operacao=inicio_operacao,
    ) if termos_novos else None
    if "{{CONDICOES_COMERCIAIS}}" in conteudo:
        percentual_produtos = f"{taxa_produtos:.2f}".rstrip("0").rstrip(".").replace(".", ",")
        regra_produtos = (
            "Não há cobrança de taxa Clubbar sobre vendas de produtos."
            if taxa_produtos == 0 else
            f"A taxa Clubbar sobre vendas de produtos é de {percentual_produtos}%."
        )
        conteudo = conteudo.replace(
            "Não há cobrança de taxa Clubbar sobre vendas de produtos.",
            "" if termos_novos else regra_produtos,
        )
        # Os modelos comerciais já cadastrados trazem a regra padrão por extenso.
        conteudo = conteudo.replace(
            "8% sobre o preço do ingresso, sem valor mínimo.",
            "{{REGRA_TAXA_INGRESSOS}}",
        )
        percentual = f"{taxa_ingressos:.2f}".rstrip("0").rstrip(".").replace(".", ",")
        regra = f"{percentual}% sobre o preço do ingresso"
        if taxa_minima_ingresso:
            minimo = f"{taxa_minima_ingresso:.2f}".replace(".", ",")
            regra += f" ou o mínimo de R$ {minimo} por ingresso, prevalecendo o maior valor."
        else:
            regra += ", sem valor mínimo."
        valores["{{REGRA_TAXA_INGRESSOS}}"] = regra
        if termos_novos:
            valores["{{CONDICOES_COMERCIAIS}}"] = condicoes
        elif modalidade_comercial:
            valores["{{CONDICOES_COMERCIAIS}}"] = condicoes_comerciais(
                modalidade_comercial, mensalidade_acordada,
                anuidade_padrao=anuidade_padrao, mensalidade_padrao=mensalidade_padrao,
            )[0]
    if "{{TAXA_MINIMA_INGRESSO}}" not in conteudo and "{{CONDICOES_COMERCIAIS}}" not in conteudo:
        conteudo += (
            "\n- Regra da taxa de conveniência: {{TAXA_INGRESSOS}}% por ingresso "
            "ou o mínimo de R$ {{TAXA_MINIMA_INGRESSO}}, prevalecendo o maior valor."
        )
    if "{{CONDICOES_COMERCIAIS}}" not in conteudo and termos_novos:
        conteudo = conteudo.replace(
            "- Produtos: {{TAXA_PRODUTOS}}% sobre o valor definido para incidência.",
            "As condições de produtos estão descritas abaixo.",
        )
        conteudo += "\n" + condicoes
    for marcador, valor in valores.items():
        conteudo = conteudo.replace(marcador, valor)
    return conteudo.strip()


def garantir_contrato(db, estabelecimento):
    # Serializes automatic creation against concurrent requests for the same establishment.
    estabelecimento = db.query(LeadEstabelecimento).filter(
        LeadEstabelecimento.leadestabelecimento_id == estabelecimento.leadestabelecimento_id
    ).with_for_update().one()
    existente = db.query(LeadEstabelecimentoContrato).filter(
        LeadEstabelecimentoContrato.leadestabelecimento_id == estabelecimento.leadestabelecimento_id
    ).order_by(LeadEstabelecimentoContrato.leadestabelecimentocontrato_id.desc()).first()
    if existente:
        return existente
    if estabelecimento.status in (StatusLeadEstabelecimento.CONVERTIDO, StatusLeadEstabelecimento.ACEITOU_PARCERIA):
        return None
    modelo = db.query(ContratoPadrao).filter(ContratoPadrao.sitcontrato == "ATIVO").order_by(
        ContratoPadrao.contratopadrao_id.desc()).first()
    if not modelo:
        raise HTTPException(422, "Nenhum pré-contrato padrão ativo está disponível.")
    taxa = taxa_padrao_vigente(db)
    estabelecimento.vrtaxaprod = taxa.pctaxaproduto
    estabelecimento.vrtaxaing = taxa.pctaxaingresso
    estabelecimento.vrtaxaminimaingresso = taxa.vrtaxaminimaingresso
    if estabelecimento.vranuidade is None:
        estabelecimento.vranuidade = taxa.vranuidade
    if estabelecimento.vrmensalidade is None:
        estabelecimento.vrmensalidade = taxa.vrmensalidade
    lead = db.get(LeadParceiro, estabelecimento.leadparceiro_id)
    documento = normalizar_cpf_cnpj(estabelecimento.cpfcnpj) or ""
    item = LeadEstabelecimentoContrato(
        leadestabelecimento_id=estabelecimento.leadestabelecimento_id,
        contratopadrao_id=modelo.contratopadrao_id, taxapadrao_id=taxa.taxapadrao_id,
        status="RASCUNHO", versao=modelo.versao,
        vrtaxaprod=estabelecimento.vrtaxaprod, vrtaxaing=estabelecimento.vrtaxaing,
        vrtaxaminimaingresso=estabelecimento.vrtaxaminimaingresso, vrimplantacao=0,
        vranuidade=estabelecimento.vranuidade, vrmensalidade=estabelecimento.vrmensalidade,
        prazo_anuidade_meses=estabelecimento.prazo_anuidade_meses,
        prazo_mensalidade_meses=estabelecimento.prazo_mensalidade_meses,
        prazo_taxa_produtos_meses=estabelecimento.prazo_taxa_produtos_meses,
        cpfcnpjcontratante=documento or None,
        nmrazaosocial=estabelecimento.nmestabelecimento,
        cepcontratante=estabelecimento.cep, enderecocontratante=estabelecimento.endereco,
        numerocontratante=estabelecimento.numero, complementocontratante=estabelecimento.complemento,
        bairrocontratante=estabelecimento.bairro, estado_id_contratante=estabelecimento.estado_id,
        cidade_id_contratante=estabelecimento.cidade_id,
        dtdisponibilizacao=datetime.now(),
    )
    item.conteudocontrato = _gerar_conteudo(
        estabelecimento, lead, db.get(Cidade, estabelecimento.cidade_id),
        db.get(Estado, estabelecimento.estado_id), modelo.versao,
        float(item.vrtaxaprod), float(item.vrtaxaing), float(item.vrtaxaminimaingresso), modelo,
        "[Nome completo ou razão social a preencher]", "[CPF/CNPJ a preencher]",
        anuidade_padrao=item.vranuidade, mensalidade_padrao=item.vrmensalidade,
    )
    item.hashdocumento = sha256(item.conteudocontrato.encode("utf-8")).hexdigest()
    db.add(item)
    db.flush()
    return item


def atualizar_contrato_pendente(db, estabelecimento: LeadEstabelecimento):
    contratos = (
        db.query(LeadEstabelecimentoContrato)
        .filter(
            LeadEstabelecimentoContrato.leadestabelecimento_id
            == estabelecimento.leadestabelecimento_id,
            LeadEstabelecimentoContrato.status.in_(("RASCUNHO", "ENVIADO")),
        )
        .order_by(LeadEstabelecimentoContrato.leadestabelecimentocontrato_id.desc())
        .all()
    )
    contrato = next(
        (
            item
            for item in contratos
            if (item.tipoinstrumento or "ORIGINAL") == "ORIGINAL"
        ),
        None,
    )
    if contrato is None:
        return None

    modelo = db.get(ContratoPadrao, contrato.contratopadrao_id)
    lead = db.get(LeadParceiro, estabelecimento.leadparceiro_id)
    if modelo is None or lead is None:
        raise HTTPException(
            409,
            "Não foi possível atualizar o contrato pendente com os novos dados.",
        )

    # Enquanto o instrumento estiver pendente, as condições comerciais do
    # estabelecimento são a fonte de verdade do contrato que será assinado.
    contrato.vrtaxaprod = estabelecimento.vrtaxaprod
    contrato.vrtaxaing = estabelecimento.vrtaxaing
    contrato.vrtaxaminimaingresso = estabelecimento.vrtaxaminimaingresso
    contrato.vranuidade = estabelecimento.vranuidade
    contrato.vrmensalidade = estabelecimento.vrmensalidade
    contrato.prazo_anuidade_meses = estabelecimento.prazo_anuidade_meses
    contrato.prazo_mensalidade_meses = estabelecimento.prazo_mensalidade_meses
    contrato.prazo_taxa_produtos_meses = estabelecimento.prazo_taxa_produtos_meses
    if contrato.modalidade_comercial and contrato.vranuidade is not None and contrato.vrmensalidade is not None:
        contrato.mensalidade_acordada = contrato.vrmensalidade

    nome_contratante = (
        contrato.nmrazaosocial
        or "[Nome completo ou razão social a preencher]"
    )
    cpfcnpj_contratante = (
        contrato.cpfcnpjcontratante
        or "[CPF/CNPJ a preencher]"
    )
    contrato.conteudocontrato = _gerar_conteudo(
        estabelecimento,
        lead,
        db.get(Cidade, estabelecimento.cidade_id),
        db.get(Estado, estabelecimento.estado_id),
        contrato.versao,
        float(contrato.vrtaxaprod),
        float(contrato.vrtaxaing),
        float(contrato.vrtaxaminimaingresso),
        modelo,
        nome_contratante,
        cpfcnpj_contratante,
        contrato.modalidade_comercial, contrato.mensalidade_acordada,
        anuidade_padrao=contrato.vranuidade, mensalidade_padrao=contrato.vrmensalidade,
        inicio_operacao=data_inicio_operacao(db, estabelecimento.leadestabelecimento_id),
    )
    contrato.cepcontratante = estabelecimento.cep
    contrato.enderecocontratante = estabelecimento.endereco
    contrato.numerocontratante = estabelecimento.numero
    contrato.complementocontratante = estabelecimento.complemento
    contrato.bairrocontratante = estabelecimento.bairro
    contrato.estado_id_contratante = estabelecimento.estado_id
    contrato.cidade_id_contratante = estabelecimento.cidade_id
    contrato.hashdocumento = sha256(
        contrato.conteudocontrato.encode("utf-8")
    ).hexdigest()
    return contrato


def preencher_contrato_portal(db, lead_id, contrato_id, documento, nome):
    registro = db.query(LeadEstabelecimentoContrato, LeadEstabelecimento).join(LeadEstabelecimento).filter(
        LeadEstabelecimentoContrato.leadestabelecimentocontrato_id == contrato_id,
        LeadEstabelecimento.leadparceiro_id == lead_id,
    ).with_for_update().first()
    if not registro:
        raise HTTPException(404, "Contrato não encontrado.")
    item, estabelecimento = registro
    if item.status != "RASCUNHO":
        raise HTTPException(409, "Este contrato já foi finalizado e não pode ser alterado pelo portal.")
    documento = "".join(c for c in documento if c.isdigit())
    nome = nome.strip()
    if len(documento) not in (11, 14) or len(nome) < 2:
        raise HTTPException(422, "Informe CPF/CNPJ e nome completo ou razão social.")
    if "{{CONDICOES_COMERCIAIS}}" in item.conteudocontrato:
        if item.vranuidade is None or item.vrmensalidade is None:
            taxa = db.get(TaxaPadrao, item.taxapadrao_id) if item.taxapadrao_id else None
            taxa = taxa or taxa_padrao_vigente(db)
            for campo in ('vranuidade', 'vrmensalidade'):
                if getattr(item, campo) is None:
                    negociado = getattr(estabelecimento, campo)
                    setattr(item, campo, negociado if negociado is not None else getattr(taxa, campo))
        texto_plano = condicoes_negociadas(
            item.vranuidade, item.vrmensalidade, item.vrtaxaprod,
            item.prazo_anuidade_meses, item.prazo_mensalidade_meses,
            item.prazo_taxa_produtos_meses, tipo_venda=estabelecimento.tipovenda,
            inicio_operacao=data_inicio_operacao(db, estabelecimento.leadestabelecimento_id),
        )
        item.modalidade_comercial = 'NEGOCIADA'
        item.mensalidade_acordada = item.vrmensalidade
        item.conteudocontrato = item.conteudocontrato.replace(
            "Não há cobrança de taxa Clubbar sobre vendas de produtos. ", "",
        ).replace("{{CONDICOES_COMERCIAIS}}", texto_plano)
    # Replace only the draft identity, preserving its original clauses and negotiated values.
    import re
    replacements = {
        "[Nome completo ou razão social a preencher]": nome,
        "[CPF/CNPJ a preencher]": documento,
    }
    pattern = "|".join(re.escape(value) for value in replacements)
    item.conteudocontrato = re.sub(pattern, lambda match: replacements[match.group()], item.conteudocontrato)
    item.nmrazaosocial = nome
    item.cpfcnpjcontratante = documento
    item.tipopessoa = "PJ" if len(documento) == 14 else "PF"
    item.status = "ENVIADO"
    item.hashdocumento = sha256(item.conteudocontrato.encode("utf-8")).hexdigest()
    db.commit()
    db.refresh(item)
    return item
