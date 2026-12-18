import os
import smtplib
from base64 import b64encode
from email.message import EmailMessage
from email.utils import parseaddr
from html import escape
from urllib.parse import quote
import httpx
from fastapi import HTTPException
from app.services.email_templates import template_email_clubbar
from app.services.public_urls import url_api_publica, url_partner_publico, url_site_publico
from app.services.ingresso_qrcode_service import gerar_qr_png


BREVO_API_KEY = os.getenv("BREVO_API_KEY")
BREVO_FROM_EMAIL = os.getenv("BREVO_FROM_EMAIL")
# A marca é escrita oficialmente como Clubbar em todas as comunicações.
# Não usamos uma variável de ambiente aqui para evitar que uma configuração
# antiga volte a alterar a grafia do remetente.
BREVO_FROM_NAME = "Clubbar"
SMTP_HOST = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "").strip()
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "").strip()
SMTP_FROM = os.getenv("SMTP_FROM", "").strip()
SMTP_USE_TLS = os.getenv("SMTP_USE_TLS", "true").strip().lower() in {"1", "true", "yes", "sim"}


def _enviar_email(
    destinatario: str,
    assunto: str,
    html: str,
    anexos: list[dict[str, object]] | None = None,
) -> None:
    if not BREVO_API_KEY:
        raise HTTPException(status_code=500, detail="BREVO_API_KEY não configurada.")
    corpo = {
        "sender": {"name": BREVO_FROM_NAME, "email": BREVO_FROM_EMAIL},
        "to": [{"email": destinatario}],
        "subject": assunto,
        "htmlContent": html,
    }
    if anexos:
        corpo["attachment"] = [
            {
                "name": str(anexo["nome"]),
                "content": b64encode(bytes(anexo["conteudo"])).decode("ascii"),
            }
            for anexo in anexos
        ]

    response = httpx.post(
        "https://api.brevo.com/v3/smtp/email",
        json=corpo,
        headers={
            "accept": "application/json",
            "content-type": "application/json",
            "api-key": BREVO_API_KEY,
        },
        timeout=30,
    )
    if response.status_code >= 400:
        raise HTTPException(status_code=502, detail="Não foi possível enviar o e-mail.")


def _enviar_email_smtp(
    destinatario: str,
    assunto: str,
    html: str,
    anexos: list[dict[str, object]] | None = None,
) -> None:
    """Envia avisos operacionais diretamente pelo servidor de e-mail do Clubbar."""
    if not all([SMTP_HOST, SMTP_USER, SMTP_PASSWORD]):
        _enviar_email(destinatario, assunto, html, anexos)
        return

    _, email_remetente = parseaddr(SMTP_FROM)
    email_remetente = email_remetente or SMTP_USER
    mensagem = EmailMessage()
    mensagem['Subject'] = assunto
    mensagem['From'] = f'Clubbar <{email_remetente}>'
    mensagem['To'] = destinatario
    mensagem.set_content('Este aviso do Clubbar contém uma versão em HTML.')
    mensagem.add_alternative(html, subtype='html')
    for anexo in anexos or []:
        mensagem.add_attachment(
            bytes(anexo["conteudo"]),
            maintype="image",
            subtype="png",
            filename=str(anexo["nome"]),
        )

    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as servidor:
        if SMTP_USE_TLS:
            servidor.starttls()
        servidor.login(SMTP_USER, SMTP_PASSWORD)
        servidor.send_message(mensagem)


def enviar_convite_parceiro(
    destinatario: str,
    nome_responsavel: str,
    nome_organizacao: str,
    senha_inicial: str,
) -> None:
    portal = url_partner_publico()
    conteudo = f"""
    <p>Olá, <b>{nome_responsavel}</b>.</p>
    <p>A organização <b>{nome_organizacao}</b> foi aprovada no Clubbar.</p>
    <p>Acesse <a href="{portal}">{portal}</a> usando:</p>
    <p><b>E-mail:</b> {destinatario}<br><b>Senha inicial:</b> {senha_inicial}</p>
    <p>Depois de entrar, complete a organização, a loja e o onboarding financeiro.</p>
    """
    _enviar_email(
        destinatario,
        "Seu acesso ao Clubbar Partner",
        template_email_clubbar(
            titulo="Bem-vindo ao Clubbar Partner",
            subtitulo="Seu cadastro comercial foi aprovado.",
            conteudo_html=conteudo,
        ),
    )


def enviar_aviso_retificacao(destinatario: str, nome: str, estabelecimento: str, numero: int) -> None:
    portal = f'{url_site_publico()}/portal-lead.html'
    conteudo = f"""
    <p>Olá, <b>{escape(nome)}</b>.</p>
    <p>A retificação nº {numero} do contrato de <b>{escape(estabelecimento)}</b>
    está disponível para sua revisão e assinatura.</p>
    <p>Acesse o portal, entre com os dados da sua conta e selecione o estabelecimento.
    Em seguida, escolha <b>Visualizar e assinar retificação</b>.</p>
    <p><a href="{escape(portal, quote=True)}" style="display:inline-block;padding:14px 22px;background:#ffc107;color:#000;text-decoration:none;border-radius:10px;font-weight:bold">Acessar o portal Clubbar</a></p>
    """
    _enviar_email(
        destinatario,
        'Retificação de contrato disponível para assinatura',
        template_email_clubbar(
            titulo='Retificação disponível',
            subtitulo='Revise e assine a retificação do seu contrato.',
            conteudo_html=conteudo,
        ),
    )


def enviar_acesso_portal_lead(destinatario: str, nome: str, token: str) -> None:
    site = url_site_publico()
    link = f'{site}/portal-lead.html#acesso={token}'
    conteudo = f'''
    <p>Olá, <b>{nome}</b>.</p>
    <p>Use o botão abaixo para acompanhar sua proposta, conversar com a equipe Clubbar e responder agendamentos.</p>
    <p><a href='{link}' style='display:inline-block;padding:14px 22px;background:#ffc107;color:#000;text-decoration:none;border-radius:10px;font-weight:bold'>Acessar meu atendimento</a></p>
    <p>Este link é pessoal e tem validade de 30 dias.</p>
    '''
    _enviar_email(
        destinatario,
        'Acesso ao seu atendimento Clubbar',
        template_email_clubbar(
            titulo='Seu atendimento Clubbar',
            subtitulo='Acompanhe a conversa com nossa equipe.',
            conteudo_html=conteudo,
        ),
    )


def enviar_dados_portal_lead(destinatario: str, leads: list[dict[str, str]]) -> None:
    itens = "".join(
        f"<li style='margin-bottom:12px'><b>{escape(item['nome'])}</b><br>"
        f"E-mail: {escape(destinatario)}<br>Telefone: {escape(item['telefone'])}</li>"
        for item in leads
    )
    conteudo = f"""
    <p>Estes são os dados de acesso encontrados para o seu e-mail:</p>
    <ul>{itens}</ul>
    <p>Na tela “Acompanhar meu atendimento”, informe o e-mail e o telefone correspondentes ao lead que deseja acessar.</p>
    <p>Se você não solicitou estes dados, ignore esta mensagem.</p>
    """
    _enviar_email(
        destinatario,
        "Seus dados de acesso ao atendimento Clubbar",
        template_email_clubbar(
            titulo="Dados do seu atendimento",
            subtitulo="Acesse o lead correto no Portal Clubbar.",
            conteudo_html=conteudo,
        ),
    )


def enviar_confirmacao_cadastro_lead(
    destinatario: str,
    lead: dict,
    estabelecimentos: list[dict],
    token: str | None = None,
) -> None:
    nomes_tipo = {
        "BAR": "Bar",
        "CASA_NOTURNA": "Casa noturna",
        "PRODUTOR_EVENTOS": "Produtor de eventos",
        "CASA_EVENTOS": "Casa de eventos",
        "RESTAURANTE": "Restaurante",
        "CONVENIENCIA": "Conveniência",
        "HAMBURGUERIA": "Hamburgueria",
        "PIZZARIA": "Pizzaria",
        "LANCHONETE": "Lanchonete",
    }
    nomes_venda = {
        "PRODUTOS": "Somente produtos",
        "INGRESSOS": "Somente ingressos",
        "AMBOS": "Produtos e ingressos",
    }

    cards = []
    for indice, item in enumerate(estabelecimentos, start=1):
        endereco = ", ".join(
            parte
            for parte in [
                item.get("endereco"),
                item.get("numero"),
                item.get("bairro"),
                item.get("complemento"),
            ]
            if parte
        )
        localidade = " - ".join(
            parte for parte in [item.get("cidade"), item.get("estado")] if parte
        )
        linhas = [
            ("Nome", item.get("nmestabelecimento")),
            ("Tipo", nomes_tipo.get(item.get("tipo"), item.get("tipo"))),
            ("O que deseja vender", nomes_venda.get(item.get("tipovenda"), item.get("tipovenda"))),
            ("Responsável", item.get("nmresponsavel")),
            ("Telefone do responsável", item.get("telefone_responsavel")),
            ("E-mail do responsável", item.get("email_responsavel")),
            ("CPF/CNPJ", item.get("cpfcnpj")),
            ("CEP", item.get("cep")),
            ("Endereço", endereco or None),
            ("Cidade/Estado", localidade or None),
        ]
        detalhes = "".join(
            f"<b>{escape(rotulo)}:</b> {escape(str(valor))}<br>"
            for rotulo, valor in linhas
            if valor
        )
        cards.append(
            f"<div style='margin:16px 0;padding:16px;border:1px solid #ddd;border-radius:12px'>"
            f"<h3 style='margin-top:0'>Estabelecimento {indice}</h3>{detalhes}</div>"
        )

    organizacao = lead.get("nmorganizacao") or "Não informada"
    link_html = "<p>Para continuar, acesse o portal e solicite um código com o CPF ou CNPJ cadastrado.</p>"
    if token:
        site = url_site_publico()
        link = f"{site}/portal-lead.html#acesso={quote(token)}"
        link_html = (
            "<p>Clique no link abaixo para prosseguir com seu cadastro ou editá-lo:</p>"
            f"<p><a href='{escape(link)}' style='display:inline-block;padding:14px 22px;"
            "background:#ffc107;color:#000;text-decoration:none;border-radius:10px;"
            "font-weight:bold'>Acessar meu cadastro</a></p>"
        )

    conteudo = f"""
    <p>Olá, <b>{escape(str(lead.get('nmresponsavel') or ''))}</b>.</p>
    <p>Seu interesse no Clubbar foi cadastrado com sucesso. Confira os dados enviados:</p>
    <div style='margin:16px 0;padding:16px;background:#f6f6f6;border-radius:12px'>
      <b>Responsável:</b> {escape(str(lead.get('nmresponsavel') or ''))}<br>
      <b>Organização:</b> {escape(str(organizacao))}<br>
      <b>E-mail:</b> {escape(str(lead.get('email') or ''))}<br>
      <b>Telefone:</b> {escape(str(lead.get('telefone') or ''))}
    </div>
    {''.join(cards)}
    {link_html}
    """
    _enviar_email(
        destinatario,
        "Confirmação do seu cadastro no Clubbar",
        template_email_clubbar(
            titulo="Cadastro recebido",
            subtitulo="Conferência e confirmação",
            conteudo_html=conteudo,
        ),
    )


def enviar_notificacao_interesse_suporte(
    lead: dict,
    estabelecimentos: list[dict],
    novo_estabelecimento: bool = False,
) -> None:
    """Avisa a equipe quando chega um novo lead ou estabelecimento interessado."""
    tipo = "novo estabelecimento de um lead" if novo_estabelecimento else "novo lead"
    cards = []
    for item in estabelecimentos:
        cards.append(
            f"<li><b>{escape(str(item.get('nmestabelecimento') or ''))}</b>"
            f" — {escape(str(item.get('tipo') or ''))}"
            f" — venda: {escape(str(item.get('tipovenda') or ''))}</li>"
        )
    conteudo = f"""
    <p>Foi cadastrado um <b>{escape(tipo)}</b> no Clubbar.</p>
    <div style='margin:16px 0;padding:16px;background:#f6f6f6;border-radius:12px'>
      <b>Responsável:</b> {escape(str(lead.get('nmresponsavel') or ''))}<br>
      <b>Organização:</b> {escape(str(lead.get('nmorganizacao') or 'Não informada'))}<br>
      <b>E-mail:</b> {escape(str(lead.get('email') or ''))}<br>
      <b>Telefone:</b> {escape(str(lead.get('telefone') or ''))}
    </div>
    <p><b>Estabelecimento(s):</b></p>
    <ul>{''.join(cards)}</ul>
    """
    _enviar_email(
        "suporte@clubbar.com.br",
        "Novo interesse em conhecer o Clubbar",
        template_email_clubbar(
            titulo="Novo interesse no Clubbar",
            subtitulo="Uma pessoa demonstrou interesse em conhecer o aplicativo.",
            conteudo_html=conteudo,
        ),
    )


def enviar_notificacao_cancelamento_parceria_suporte(
    *,
    estabelecimento: str,
    parceiro: str,
    data_hora: str,
    justificativa: str,
    retirada: bool = False,
) -> None:
    """Avisa o suporte sobre a solicitação ou retirada de cancelamento."""
    acao = (
        'retirou o pedido de cancelamento de parceria'
        if retirada
        else 'solicitou o cancelamento de parceria com o Clubbar'
    )
    conteudo = f"""
    <p>O estabelecimento <b>{escape(estabelecimento)}</b> do parceiro
    <b>{escape(parceiro)}</b> {acao}.</p>
    <div style='margin:16px 0;padding:16px;background:#f6f6f6;border-radius:12px'>
      <b>Estabelecimento:</b> {escape(estabelecimento)}<br>
      <b>Parceiro:</b> {escape(parceiro)}<br>
      <b>Data e hora:</b> {escape(data_hora)}<br>
      <b>Motivo informado:</b><br>{escape(justificativa).replace(chr(10), '<br>')}
    </div>
    """
    _enviar_email_smtp(
        'suporte@clubbar.com.br',
        'Pedido de cancelamento de parceria retirado'
        if retirada
        else 'Novo pedido de cancelamento de parceria',
        template_email_clubbar(
            titulo='Atualização de cancelamento de parceria',
            subtitulo='Acompanhe a movimentação informada pelo parceiro.',
            conteudo_html=conteudo,
        ),
    )


def enviar_email_codigo(destinatario: str, codigo: str):
    if not BREVO_API_KEY:
        raise HTTPException(
            status_code=500,
            detail="BREVO_API_KEY não configurada.",
        )

    conteudo_html = f"""
    <p style="font-size:16px;color:#444;">
      Utilize o código abaixo para redefinir sua senha:
    </p>

    <div style="
      margin:35px auto;
      background:#FFC107;
      border-radius:10px;
      padding:20px;
      text-align:center;
      font-size:42px;
      font-weight:bold;
      letter-spacing:8px;
      color:#000;
    ">
      {codigo}
    </div>

    <p style="font-size:15px;color:#555;">
      Este código é válido por <b>15 minutos</b>.
    </p>

    <p style="font-size:15px;color:#555;">
      Volte ao aplicativo Clubbar e digite este código para criar sua nova senha.
    </p>

    <p style="font-size:15px;color:#555;">
      Caso você não tenha solicitado esta recuperação,
      basta ignorar este e-mail.
    </p>
    """

    html = template_email_clubbar(
        titulo="Recuperação de senha",
        subtitulo="Recebemos uma solicitação para redefinir sua senha no Clubbar.",
        conteudo_html=conteudo_html,
    )

    body = {
        "sender": {
            "name": BREVO_FROM_NAME,
            "email": BREVO_FROM_EMAIL,
        },
        "to": [{"email": destinatario}],
        "subject": "Recuperação de senha - Clubbar",
        "htmlContent": html,
    }

    headers = {
        "accept": "application/json",
        "content-type": "application/json",
        "api-key": BREVO_API_KEY,
    }

    response = httpx.post(
        "https://api.brevo.com/v3/smtp/email",
        json=body,
        headers=headers,
        timeout=30,
    )

    print("[BREVO]", response.status_code)
    print(response.text)

    if response.status_code >= 400:
        resposta = response.text.lower()
        if response.status_code == 401 and (
            'unrecognised ip address' in resposta
            or 'unauthorized ip' in resposta
            or 'authorised_ips' in resposta
        ):
            raise HTTPException(
                status_code=503,
                detail=(
                    'O serviço de e-mail está temporariamente indisponível. '
                    'Tente novamente em alguns minutos.'
                ),
            )
        raise HTTPException(
            status_code=502,
            detail='Não foi possível enviar o e-mail de recuperação.',
        )


def enviar_ingressos_confirmados(
    *,
    destinatario: str,
    nome_cliente: str,
    ingressos: list[dict[str, str]],
) -> None:
    """Entrega os links individuais de QR Code depois da confirmação da venda.

    O QR não é anexado como imagem: cada botão abre uma página pública protegida
    pelo token aleatório do próprio ingresso. Assim o cliente também consegue
    recuperar o ingresso pelo e-mail sem depender de instalar o aplicativo.
    """
    if not destinatario or not ingressos:
        return

    anexos: list[dict[str, object]] = []
    cartoes = "".join(
        f"""
        <div style='margin:16px 0;padding:18px;border:1px solid #e4e4e4;border-radius:12px'>
          <p style='margin:0 0 8px;font-size:18px'><b>{escape(item['evento'])}</b></p>
          <p style='margin:0 0 4px;color:#444'><b>Participante:</b> {escape(item['participante'])}</p>
          <p style='margin:0 0 4px;color:#444'><b>Data:</b> {escape(item['data_evento'])}</p>
          <p style='margin:0 0 14px;color:#444'><b>Local:</b> {escape(item['local'])}</p>
          {f"<p style='margin:0 0 14px;color:#b05b00;font-weight:bold'>{escape(item.get('aviso_entrada', ''))}</p>" if item.get('aviso_entrada') else ''}
          <img src='{escape(item['qr_url'], quote=True)}' width='260' height='260' alt='QR Code do ingresso' style='display:block;width:260px;max-width:100%;height:auto;margin:12px auto;background:#fff'>
          <a href='{escape(item['link'], quote=True)}' style='display:inline-block;padding:12px 18px;background:#16954a;color:#fff;text-decoration:none;border-radius:8px;font-weight:bold'>Abrir QR Code do ingresso</a>
        </div>
        """
        for indice, item in enumerate(ingressos, start=1)
    )
    for indice, item in enumerate(ingressos, start=1):
        anexos.append(
            {
                "nome": f"ingresso-clubbar-{indice}.png",
                "conteudo": gerar_qr_png(item["dados_qr"]),
            }
        )
    conteudo = f"""
    <p>Olá, <b>{escape(nome_cliente or 'cliente')}</b>.</p>
    <p>Seu pagamento/resgate foi confirmado. Apresente o QR Code abaixo na entrada do evento.</p>
    {cartoes}
    <p style='color:#666;font-size:14px'>O QR Code já está nesta mensagem e também foi anexado como imagem PNG. Salve-o no seu celular antes de sair de casa para apresentá-lo mesmo sem internet.</p>
    <p style='color:#666;font-size:14px'>Cada ingresso é pessoal. Não o encaminhe para pessoas que não devam usá-lo.</p>
    """
    _enviar_email_smtp(
        destinatario,
        "Seus ingressos Clubbar estão prontos",
        template_email_clubbar(
            titulo="Ingresso confirmado",
            subtitulo="Seu QR Code já está disponível.",
            conteudo_html=conteudo,
            logo_personalizada=f"{url_api_publica()}/static/logo_coruja_clubbar.png",
            largura_logo=150,
        ),
        anexos,
    )


def enviar_produtos_confirmados(
    *,
    destinatario: str,
    nome_cliente: str,
    produtos: list[dict[str, str]],
) -> None:
    """Envia os QR Codes individuais para retirada de produtos confirmados."""
    if not destinatario or not produtos:
        return

    anexos: list[dict[str, object]] = []
    def cartao(item: dict[str, str]) -> str:
        foto = item.get('foto_url', '')
        descricao = item.get('descricao', '')
        validade = item.get('validade', '')
        foto_html = (
            f"<img src='{escape(foto, quote=True)}' alt='Foto do produto' "
            "style='display:block;max-width:220px;max-height:180px;width:auto;height:auto;margin:0 auto 12px'>"
            if foto else ""
        )
        descricao_html = f"<p style='color:#444'>{escape(descricao)}</p>" if descricao else ""
        validade_html = f"<p>Válido até: {escape(validade)}</p>" if validade else ""
        quantidade = escape(str(item.get('quantidade') or '1'))
        return f"""
        <div style='margin:16px 0;padding:18px;border:1px solid #e4e4e4;border-radius:12px'>
          {foto_html}
          <p style='margin:0 0 8px;font-size:18px'><b>{escape(item['produto'])}</b></p>
          <p style='margin:0 0 14px;color:#444'>{escape(item['loja'])}</p>
          {descricao_html}
          <p>Quantidade: {quantidade}</p>
          {validade_html}
          <img src='{escape(item['qr_url'], quote=True)}' width='260' height='260' alt='QR Code para retirada do produto' style='display:block;width:260px;max-width:100%;height:auto;margin:12px auto;background:#fff'>
        </div>
        """

    cartoes = "".join(
        cartao(item)
        for item in produtos
    )
    for indice, item in enumerate(produtos, start=1):
        anexos.append(
            {
                "nome": f"produto-clubbar-{indice}.png",
                "conteudo": gerar_qr_png(item["dados_qr"]),
            }
        )

    conteudo = f"""
    <p style='text-align:justify'>Olá, <b>{escape(nome_cliente or 'cliente')}</b>.</p>
    <p style='text-align:justify'>Seu pagamento/resgate foi confirmado. Apresente o QR Code correspondente ao produto no momento da retirada.</p>
    {cartoes}
    <p style='color:#666;font-size:14px;text-align:justify'>Cada QR Code já está nesta mensagem e também foi anexado como imagem PNG. Salve-o no seu celular para apresentar na retirada, mesmo sem internet.</p>
    <p style='color:#666;font-size:14px;text-align:justify'>Após a retirada, o QR Code deixa de ser válido.</p>
    """
    _enviar_email_smtp(
        destinatario,
        "Seus produtos Clubbar estão prontos para retirada",
        template_email_clubbar(
            titulo="",
            conteudo_html=conteudo,
            logo_personalizada=f"{url_api_publica()}/static/logo_coruja_clubbar.png",
            largura_logo=150,
            assinatura_extra="Sua balada começa aqui.",
        ),
        anexos,
    )


def enviar_confirmacao_email_cliente(destinatario: str, codigo: str) -> None:
    assunto = "Confirme seu e-mail no Clubbar"
    html = template_email_clubbar(
        titulo=assunto,
        subtitulo="Use o código abaixo no aplicativo Clubbar.",
        conteudo_html=f"<p>Seu código de confirmação é <strong>{escape(codigo)}</strong>.</p>"
        "<p>Ele é válido por 10 minutos. Se você não solicitou o código, ignore este e-mail.</p>",
    )
    _enviar_email(destinatario, assunto, html)


def enviar_codigo_acesso_portal(destinatario: str, codigo: str) -> None:
    html = template_email_clubbar(
        titulo="Código de acesso ao Clubbar",
        subtitulo="Use o código para entrar no portal do parceiro.",
        conteudo_html=f"<p>Seu código de acesso é <strong>{escape(codigo)}</strong>.</p>"
        "<p>Ele é válido por 10 minutos e pode ser usado uma vez. "
        "Se você não solicitou o acesso, ignore este e-mail.</p>",
    )
    _enviar_email(destinatario, "Código de acesso ao Clubbar", html)
