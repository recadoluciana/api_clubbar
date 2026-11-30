"""Remoção de dados pessoais locais sem apagar o histórico financeiro."""
from sqlalchemy import String, cast, func, or_, select
import re
from fastapi import HTTPException

from app.models.carrinho import Carrinho
from app.models.checkout_asaas import CheckoutAsaas
from app.models.checkout_asaas_item import CheckoutAsaasItem
from app.models.checkout_asaas_pagador import CheckoutAsaasPagador
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.clisenha import CliSenha
from app.models.clienteidentidadesocial import ClienteIdentidadeSocial
from app.models.auditoria import Auditoria
from app.models.coramensagem import CoraMensagem
from app.models.dispositivo_promocao import DispositivoPromocao
from app.models.envio_campanha_promocional import EnvioCampanhaPromocional
from app.models.itcarrinho import ItCarrinho
from app.models.itvenda import ItVenda
from app.models.itvendaparticipantehistorico import ItVendaParticipanteHistorico
from app.models.pedidoentrega import PedidoEntrega
from app.models.reserva_ingresso_participante import ReservaIngressoParticipante
from app.models.reserva_ingresso import ReservaIngresso
from app.models.venda import Venda


def _cpf_normalizado(coluna):
    return func.replace(func.replace(func.replace(coluna, '.', ''), '-', ''), ' ', '')


def _limpar_auditoria(db, cliente):
    cpf = ''.join(c for c in (cliente.nrcpfcliente or '') if c.isdigit())
    email = (cliente.emailcliente or '').strip()
    telefone = ''.join(c for c in (cliente.nrtelcliente or '') if c.isdigit())
    identificadores = [valor for valor in (cpf, email, telefone) if len(valor) >= 8]
    if len(cpf) == 11:
        identificadores.append(f'{cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}')
    termos = identificadores + ([cliente.nmcliente.strip()] if cliente.nmcliente else [])
    termos += [v.strip() for v in (cliente.endcliente, cliente.complcliente) if v and len(v.strip()) >= 5]
    if not termos:
        return
    padrao = re.compile('|'.join(re.escape(v) for v in termos if len(v) >= 4), re.IGNORECASE)

    campos_livres = {'mensagem', 'dsobsitvenda', 'dsobsitcar', 'dsobsitem',
                     'observacaoentrega', 'dadosentrega', 'enderecoentrega',
                     'numeroentrega', 'complementoentrega', 'bairroentrega', 'cepentrega'}

    def limpar(valor, *, registro_proprio=False):
        if isinstance(valor, dict):
            return {k: ('[removido]' if registro_proprio and k.lower() in campos_livres
                        else limpar(v, registro_proprio=registro_proprio)) for k, v in valor.items()}
        if isinstance(valor, list):
            return [limpar(v, registro_proprio=registro_proprio) for v in valor]
        return padrao.sub('[removido]', valor) if isinstance(valor, str) else valor

    filtros = [cast(coluna, String).contains(valor, autoescape=True)
               for coluna in (Auditoria.dados_anteriores, Auditoria.dados_novos)
               for valor in identificadores]
    vendas = select(Venda.venda_id).where(Venda.cliente_id == cliente.cliente_id)
    carrinhos = select(Carrinho.carrinho_id).where(Carrinho.cliente_id == cliente.cliente_id)
    checkouts = select(CheckoutAsaas.checkout_asaas_id).where(CheckoutAsaas.cliente_id == cliente.cliente_id)
    reservas = select(ReservaIngresso.reserva_ingresso_id).where(ReservaIngresso.cliente_id == cliente.cliente_id)
    entidades = (
        ('venda', db.query(Venda.venda_id).filter(Venda.cliente_id == cliente.cliente_id)),
        ('itvenda', db.query(ItVenda.itvenda_id).filter(ItVenda.venda_id.in_(vendas))),
        ('carrinho', db.query(Carrinho.carrinho_id).filter(Carrinho.cliente_id == cliente.cliente_id)),
        ('itcarrinho', db.query(ItCarrinho.itcarrinho_id).filter(ItCarrinho.carrinho_id.in_(carrinhos))),
        ('pedidoentrega', db.query(PedidoEntrega.pedidoentrega_id).filter(PedidoEntrega.venda_id.in_(vendas))),
        ('checkout_asaas', db.query(CheckoutAsaas.checkout_asaas_id).filter(CheckoutAsaas.cliente_id == cliente.cliente_id)),
        ('checkout_mercadopago', db.query(CheckoutMercadoPago.checkout_mercadopago_id).filter(CheckoutMercadoPago.cliente_id == cliente.cliente_id)),
        ('checkout_asaas_item', db.query(CheckoutAsaasItem.checkout_asaas_item_id).filter(CheckoutAsaasItem.checkout_asaas_id.in_(checkouts))),
        ('checkout_asaas_pagador', db.query(CheckoutAsaasPagador.checkout_asaas_pagador_id).filter(CheckoutAsaasPagador.checkout_asaas_id.in_(checkouts))),
        ('reserva_ingresso_participante', db.query(ReservaIngressoParticipante.reserva_ingresso_participante_id).filter(ReservaIngressoParticipante.reserva_ingresso_id.in_(reservas))),
        ('coramensagem', db.query(CoraMensagem.coramensagem_id).filter(CoraMensagem.cliente_id == cliente.cliente_id)),
    )
    proprios = set()
    for tabela, consulta in entidades:
        ids = [str(row[0]) for row in consulta.all()]
        if ids:
            proprios.update((tabela, item_id) for item_id in ids)
            filtros.append((Auditoria.tabela == tabela) & Auditoria.registro_id.in_(ids))
    if not filtros:
        return
    for registro in db.query(Auditoria).filter(or_(*filtros)).yield_per(200):
        proprio = (registro.tabela, registro.registro_id) in proprios
        registro.dados_anteriores = limpar(registro.dados_anteriores, registro_proprio=proprio)
        registro.dados_novos = limpar(registro.dados_novos, registro_proprio=proprio)


def remover_dados_historicos(db, cliente):
    cliente_id = cliente.cliente_id
    vendas = select(Venda.venda_id).where(Venda.cliente_id == cliente_id)
    carrinhos = select(Carrinho.carrinho_id).where(Carrinho.cliente_id == cliente_id)
    checkouts = select(CheckoutAsaas.checkout_asaas_id).where(CheckoutAsaas.cliente_id == cliente_id)

    # Não apagar o endereço necessário a uma entrega ainda em andamento.
    entrega_aberta = db.query(PedidoEntrega.pedidoentrega_id).filter(
        PedidoEntrega.venda_id.in_(vendas),
        PedidoEntrega.situacaopedido.in_(['AGUARDANDO_ACEITE', 'ACEITO', 'EM_ROTA']),
    ).first()
    if entrega_aberta:
        raise HTTPException(status_code=409, detail='Aguarde a conclusão da entrega em andamento para excluir sua conta.')

    # Uma confirmação tardia poderia recriar itens após a exclusão ou depender
    # dos dados de entrega removidos. É necessário resolver o pagamento antes.
    for modelo, estados in (
        (CheckoutMercadoPago, ['CREATING', 'PENDING', 'IN_PROCESS', 'ACTIVE', 'APPROVED']),
        (CheckoutAsaas, ['ACTIVE', 'PENDING', 'RECEIVED', 'CONFIRMED']),
    ):
        if db.query(modelo).filter(modelo.cliente_id == cliente_id,
                modelo.venda_id.is_(None), modelo.status.in_(estados)).first():
            raise HTTPException(status_code=409, detail='Há um pagamento pendente. Aguarde a conclusão ou procure o suporte antes de excluir sua conta.')

    # Observações livres podem conter informações pessoais.
    db.query(ItVenda).filter(ItVenda.venda_id.in_(vendas)).update(
        {ItVenda.dsobsitvenda: None}, synchronize_session=False)
    db.query(ItCarrinho).filter(ItCarrinho.carrinho_id.in_(carrinhos)).update(
        {ItCarrinho.dsobsitcar: None}, synchronize_session=False)
    db.query(CheckoutAsaasItem).filter(CheckoutAsaasItem.checkout_asaas_id.in_(checkouts)).update(
        {CheckoutAsaasItem.dsobsitem: None}, synchronize_session=False)
    db.query(PedidoEntrega).filter(PedidoEntrega.venda_id.in_(vendas)).update({
        PedidoEntrega.cepentrega: '00000000', PedidoEntrega.enderecoentrega: 'Dados removidos',
        PedidoEntrega.numeroentrega: '-', PedidoEntrega.complementoentrega: None,
        PedidoEntrega.bairroentrega: 'Dados removidos', PedidoEntrega.observacaoentrega: None,
    }, synchronize_session=False)
    for modelo in (CheckoutAsaas, CheckoutMercadoPago):
        db.query(modelo).filter(modelo.cliente_id == cliente_id).update(
            {modelo.dadosentrega: None}, synchronize_session=False)

    cpf = ''.join(c for c in (cliente.nrcpfcliente or '') if c.isdigit())
    email = (cliente.emailcliente or '').strip().lower()
    nome = (cliente.nmcliente or '').strip().lower()
    if nome:
        # Registros antigos podem conter o nome, mas não o CPF.
        for modelo, pertence in (
            (ItVenda, ItVenda.venda_id.in_(vendas)),
            (ItCarrinho, ItCarrinho.carrinho_id.in_(carrinhos)),
            (CheckoutAsaasItem, CheckoutAsaasItem.checkout_asaas_id.in_(checkouts)),
        ):
            db.query(modelo).filter(pertence, func.lower(func.trim(modelo.nmparticipante)) == nome,
                or_(modelo.cpfparticipante.is_(None), modelo.cpfparticipante == '')).update(
                {modelo.nmparticipante: None, modelo.cpfparticipante: None}, synchronize_session=False)
    if cpf:
        # O CPF identifica o titular sem apagar os dados dos demais participantes.
        for modelo in (ItVenda, ItCarrinho, CheckoutAsaasItem):
            db.query(modelo).filter(_cpf_normalizado(modelo.cpfparticipante) == cpf).update(
                {modelo.nmparticipante: None, modelo.cpfparticipante: None}, synchronize_session=False)
        db.query(ReservaIngressoParticipante).filter(
            _cpf_normalizado(ReservaIngressoParticipante.cpfparticipante) == cpf
        ).update({ReservaIngressoParticipante.nmparticipante: 'Pessoa removida',
                  ReservaIngressoParticipante.cpfparticipante: ''}, synchronize_session=False)
        historico = ItVendaParticipanteHistorico
        db.query(historico).filter(_cpf_normalizado(historico.cpfparticipanteanterior) == cpf).update(
            {historico.nmparticipanteanterior: None, historico.cpfparticipanteanterior: None}, synchronize_session=False)
        db.query(historico).filter(_cpf_normalizado(historico.cpfparticipantenovo) == cpf).update(
            {historico.nmparticipantenovo: 'Pessoa removida', historico.cpfparticipantenovo: ''}, synchronize_session=False)

    pagador = CheckoutAsaasPagador
    identificadores = []
    if cpf:
        identificadores.append(_cpf_normalizado(pagador.cpf_cnpj) == cpf)
    if email:
        identificadores.append(func.lower(func.trim(pagador.email)) == email)
    if identificadores:
        db.query(pagador).filter(or_(*identificadores)).update({
            pagador.nome: None, pagador.cpf_cnpj: None, pagador.email: None,
            pagador.telefone: None, pagador.endereco: None, pagador.numero: None,
            pagador.complemento: None, pagador.bairro: None, pagador.cep: None,
            pagador.cidade: None, pagador.uf: None, pagador.asaas_customer_id: None,
        }, synchronize_session=False)

    dispositivos = select(DispositivoPromocao.id).where(DispositivoPromocao.cliente_id == cliente_id)
    db.query(EnvioCampanhaPromocional).filter(EnvioCampanhaPromocional.dispositivo_id.in_(dispositivos)).update(
        {EnvioCampanhaPromocional.dispositivo_id: None}, synchronize_session=False)
    db.query(DispositivoPromocao).filter(DispositivoPromocao.cliente_id == cliente_id).delete(synchronize_session=False)
    db.query(CliSenha).filter(CliSenha.cliente_id == cliente_id).delete(synchronize_session=False)
    _limpar_auditoria(db, cliente)
    db.query(CoraMensagem).filter(CoraMensagem.cliente_id == cliente_id).delete(synchronize_session=False)
    db.query(ClienteIdentidadeSocial).filter(ClienteIdentidadeSocial.cliente_id == cliente_id).delete(synchronize_session=False)
    db.query(Auditoria).filter(
        func.lower(Auditoria.ator_tipo) == 'cliente', Auditoria.ator_id == str(cliente_id),
    ).update({Auditoria.ator_nome: 'Conta excluída', Auditoria.ator_email: None,
              Auditoria.dados_anteriores: None, Auditoria.dados_novos: None}, synchronize_session=False)
    db.query(Auditoria).filter(
        Auditoria.tabela == 'cliente', Auditoria.registro_id == str(cliente_id)
    ).update({Auditoria.dados_anteriores: None, Auditoria.dados_novos: None}, synchronize_session=False)
