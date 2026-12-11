"""Adaptadores de envio; o chamador deve selecionar destinatários autorizados.

Os provedores são configurados no servidor. Este módulo nunca registra os
tokens de acesso ou os dados de contato nos logs.
"""
import os
import json
import re
from urllib.parse import urlencode, urlsplit

import requests
from app.services.email_service import _enviar_email_smtp
from app.services.email_templates import template_email_clubbar
from html import escape
from app.core.security import criar_jwt
from app.services.public_urls import url_api_publica


class CanalIndisponivel(Exception):
    pass


class FalhaEnvio(Exception):
    def __init__(self, mensagem: str, *, codigo: str = 'NAO_IDENTIFICADO'):
        super().__init__(mensagem)
        self.codigo = codigo


def _codigo_falha_firebase(resposta) -> str:
    """Registra apenas códigos conhecidos, sem copiar mensagens nem tokens."""
    permitidos = {'UNREGISTERED', 'SENDER_ID_MISMATCH', 'THIRD_PARTY_AUTH_ERROR',
                  'INVALID_ARGUMENT', 'UNAVAILABLE', 'QUOTA_EXCEEDED', 'INTERNAL',
                  'NOT_FOUND', 'PERMISSION_DENIED', 'UNAUTHENTICATED'}
    try:
        erro = resposta.json().get('error', {})
        detalhes = erro.get('details', []) if isinstance(erro, dict) else []
        codigos = [d.get('errorCode') for d in detalhes if isinstance(d, dict)]
        if isinstance(erro, dict):
            codigos.append(erro.get('status'))
        return next((codigo for codigo in codigos if codigo in permitidos), 'NAO_IDENTIFICADO')
    except (ValueError, TypeError, AttributeError):
        return 'NAO_IDENTIFICADO'


def enviar_email_promocional(*, destinatario: str, titulo: str, mensagem: str, envio_id: int | None = None, nome_loja: str | None = None, url_banner: str | None = None) -> str:
    """Envia a campanha de marketing pelo provedor transacional do Clubbar."""
    if not destinatario or "@" not in destinatario:
        raise FalhaEnvio("E-mail do destinatário inválido.")
    titulo = " ".join(titulo.split())
    texto = mensagem.strip()
    partes = []
    inicio = 0
    for match in re.finditer(r'https?://[^\s<>"\']+', texto, re.IGNORECASE):
        url = match.group(0).rstrip('.,;:!?)')
        try:
            valido = bool(urlsplit(url).hostname)
        except ValueError:
            valido = False
        if not valido:
            continue
        partes.append(escape(texto[inicio:match.start()]))
        destino = url
        if envio_id is not None:
            token = criar_jwt({'tipo': 'campanha_email_clique', 'envio_id': envio_id, 'url': url})
            destino = f"{url_api_publica()}/campanhas-promocionais/clique-email?{urlencode({'token': token})}"
        partes.append(f'<a href="{escape(destino, quote=True)}">{escape(url)}</a>')
        inicio = match.start() + len(url)
    partes.append(escape(texto[inicio:]))
    mensagem = ''.join(partes).replace("\n", "<br>")
    imagem = f'<img src="{escape(url_api_publica() + url_banner, quote=True)}" alt="Banner da campanha" style="display:block;width:100%;max-width:520px;height:auto;margin:0 0 16px;border:0;">' if url_banner else ''
    try:
        _enviar_email_smtp(
            destinatario,
            titulo,
            template_email_clubbar(
                titulo=escape(titulo),
                conteudo_html=imagem + (f"<p><strong>Estabelecimento: {escape(nome_loja)}</strong></p>" if nome_loja else '') + f"<p>{mensagem}</p>",
                logo_personalizada=f"{url_api_publica()}/static/logo_coruja_clubbar.png",
            ),
        )
    except Exception as exc:
        raise FalhaEnvio("Não foi possível confirmar o envio do e-mail.") from exc
    return destinatario


def verificar_configuracao_push() -> None:
    projeto = os.getenv('FIREBASE_PROJECT_ID', '').strip()
    if not projeto or not re.fullmatch(r'[a-z0-9-]+', projeto):
        raise CanalIndisponivel('Notificações do aplicativo ainda não configuradas.')
    try:
        import google.auth
        from google.oauth2 import service_account
        dados = os.getenv('FIREBASE_SERVICE_ACCOUNT_JSON', '').strip()
        if dados:
            credenciais = service_account.Credentials.from_service_account_info(json.loads(dados))
            if credenciais.project_id != projeto:
                raise ValueError('Projeto da credencial não corresponde ao Firebase.')
        else:
            google.auth.default()
    except Exception as exc:
        raise CanalIndisponivel('Credenciais do Firebase ainda não estão configuradas.') from exc


def enviar_whatsapp_promocional(*, telefone: str, mensagem: str) -> str:
    """Envia por um modelo aprovado com uma variável no corpo: {{1}}.

    O número e a aprovação do modelo pertencem à conta WhatsApp Business
    configurada pela Clubbar. O texto é fornecido como parâmetro do modelo.
    """
    phone_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    token = os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip()
    template = os.getenv("WHATSAPP_PROMO_TEMPLATE", "").strip()
    versao = os.getenv("WHATSAPP_GRAPH_VERSION", "").strip()
    idioma = os.getenv("WHATSAPP_PROMO_TEMPLATE_LANGUAGE", "pt_BR").strip()
    if not phone_id or not token or not template or not versao:
        raise CanalIndisponivel("WhatsApp Business ainda não configurado.")
    numero = re.sub(r"\D", "", telefone)
    if len(numero) in (10, 11):
        numero = "55" + numero
    if not 12 <= len(numero) <= 15:
        raise FalhaEnvio("Número de telefone inválido.")
    if not re.fullmatch(r"v\d+\.\d+", versao) or not re.fullmatch(r"\d+", phone_id):
        raise CanalIndisponivel("Configuração do WhatsApp Business inválida.")
    mensagem = " ".join(mensagem.split())
    if not mensagem or len(mensagem) > 1024:
        raise FalhaEnvio("A mensagem deve conter entre 1 e 1024 caracteres.")
    payload = {
        "messaging_product": "whatsapp",
        "to": numero,
        "type": "template",
        "template": {
            "name": template,
            "language": {"code": idioma},
            "components": [{"type": "body", "parameters": [{"type": "text", "text": mensagem}]}],
        },
    }
    try:
        resposta = requests.post(
            f"https://graph.facebook.com/{versao}/{phone_id}/messages",
            headers={"Authorization": f"Bearer {token}"}, json=payload, timeout=15,
        )
        if not resposta.ok:
            raise FalhaEnvio("O WhatsApp não aceitou a mensagem.")
        dados = resposta.json()
        mensagens = dados.get("messages") or []
        if not mensagens or not mensagens[0].get("id"):
            raise FalhaEnvio("O WhatsApp não retornou confirmação de envio.")
        return str(mensagens[0]["id"])
    except (requests.RequestException, ValueError) as exc:
        raise FalhaEnvio("Não foi possível confirmar o envio ao WhatsApp.") from exc


def enviar_push_promocional(*, token_dispositivo: str, titulo: str, mensagem: str, plataforma: str | None = None, envio_id: int | None = None, nome_loja: str | None = None, url_banner: str | None = None) -> str:
    projeto = os.getenv("FIREBASE_PROJECT_ID", "").strip()
    if not projeto:
        raise CanalIndisponivel("Notificações do aplicativo ainda não configuradas.")
    if not re.fullmatch(r"[a-z0-9-]+", projeto):
        raise CanalIndisponivel("Configuração do Firebase inválida.")
    try:
        import google.auth
        from google.auth.transport.requests import Request

        escopos = ["https://www.googleapis.com/auth/firebase.messaging"]
        credencial_json = os.getenv('FIREBASE_SERVICE_ACCOUNT_JSON', '').strip()
        if credencial_json:
            from google.oauth2 import service_account
            credenciais = service_account.Credentials.from_service_account_info(json.loads(credencial_json), scopes=escopos)
        else:
            credenciais, _ = google.auth.default(scopes=escopos)
        credenciais.refresh(Request())
        message = {"token": token_dispositivo, "notification": {"title": titulo, "body": f"{nome_loja}: {mensagem}" if nome_loja else mensagem}}
        if envio_id is not None:
            message['data'] = {'campanha_envio_id': str(envio_id)}
        if url_banner:
            imagem = url_api_publica() + url_banner
            message.setdefault('data', {})['url_banner'] = imagem
            message['android'] = {'notification': {'image': imagem}}
        if plataforma == 'ios':
            message['apns'] = {
                'headers': {'apns-push-type': 'alert', 'apns-priority': '10', 'apns-topic': 'br.com.clubbar.cliente'},
                'payload': {'aps': {'sound': 'default'}},
            }
            if url_banner:
                message['apns']['payload']['aps']['mutable-content'] = 1
                message['apns']['fcm_options'] = {'image': imagem}
        resposta = requests.post(
            f"https://fcm.googleapis.com/v1/projects/{projeto}/messages:send",
            headers={"Authorization": f"Bearer {credenciais.token}"},
            json={"message": message},
            timeout=15,
        )
        if not resposta.ok:
            raise FalhaEnvio("O Firebase não aceitou a notificação.", codigo=_codigo_falha_firebase(resposta))
        identificador = resposta.json().get("name")
        if not identificador:
            raise FalhaEnvio("O Firebase não retornou confirmação de envio.")
        return str(identificador)
    except FalhaEnvio:
        raise
    except Exception as exc:
        raise FalhaEnvio("Não foi possível confirmar o envio da notificação.") from exc
