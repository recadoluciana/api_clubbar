from unittest.mock import patch

from app.services.email_service import enviar_aviso_retificacao


def test_email_aponta_para_o_portal_e_escapa_os_dados():
    with patch('app.services.email_service.url_site_publico', return_value='https://site.example'), \
         patch('app.services.email_service._enviar_email') as envio:
        enviar_aviso_retificacao('lead@example.com', '<Ana>', 'Bar & Cia', 2)
    destinatario, assunto, html = envio.call_args.args
    assert destinatario == 'lead@example.com'
    assert 'retificação' in assunto.lower()
    assert 'https://site.example/portal-lead.html' in html
    assert '&lt;Ana&gt;' in html
    assert 'Bar &amp; Cia' in html
    assert 'Visualizar e assinar retificação' in html
    assert 'nº 2' in html
