import os
from urllib.parse import urljoin, urlsplit


_AMBIENTES_DESENVOLVIMENTO = {"dev", "development"}


def ambiente_desenvolvimento() -> bool:
    ambiente = os.getenv("APP_ENV", "development").strip().lower()
    return ambiente in _AMBIENTES_DESENVOLVIMENTO


def url_site_publico() -> str:
    if ambiente_desenvolvimento():
        return "https://clubbarsite-desenvolvimento.up.railway.app"
    return "https://clubbar.com.br"


def url_partner_publico() -> str:
    if ambiente_desenvolvimento():
        return "https://clubbarpartner-desenvolvimento.up.railway.app"
    return "https://partner.clubbar.com.br"


def url_logo_email() -> str:
    return f"{url_site_publico()}/assets/images/logo.png"


def url_api_publica() -> str:
    """URL estável usada em links que serão recebidos fora do aplicativo."""
    configurada = os.getenv("PUBLIC_API_BASE_URL", "").strip().rstrip("/")
    if configurada:
        return configurada
    if ambiente_desenvolvimento():
        return "https://apiclubbar-desenvolvimento.up.railway.app"
    return "https://api.clubbar.com.br"


def url_foto_produto(base_url: str, caminho: str | None) -> str:
    caminho = (caminho or "").strip()
    if not caminho:
        return ""
    try:
        url = urljoin(f"{base_url}/", caminho)
        partes = urlsplit(url)
    except ValueError:
        return ""
    return url if partes.scheme in {"http", "https"} and partes.netloc else ""
