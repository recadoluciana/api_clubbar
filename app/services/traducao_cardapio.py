import json

import httpx
from fastapi import HTTPException

from app.core.config import OPENAI_API_KEY, OPENAI_MODEL
from app.services.cora_ai_service import _texto_da_resposta


async def traduzir_produto(nome: str, descricao: str) -> dict:
    if not OPENAI_API_KEY:
        raise HTTPException(503, 'Tradução automática indisponível. Preencha a tradução manualmente.')
    corpo = {
        'model': OPENAI_MODEL,
        'instructions': ('Translate this Brazilian Portuguese menu item to English. '
                         'Preserve ingredients, quantities, allergens, and proper names; '
                         'never invent details. Keep an empty description empty.'),
        'input': json.dumps({'name': nome, 'description': descricao}, ensure_ascii=False),
        'store': False,
        'max_output_tokens': 500,
        'text': {'format': {'type': 'json_schema', 'name': 'menu_translation',
                 'strict': True, 'schema': {'type': 'object', 'properties': {
                     'name': {'type': 'string'}, 'description': {'type': 'string'}},
                     'required': ['name', 'description'], 'additionalProperties': False}}},
    }
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resposta = await client.post('https://api.openai.com/v1/responses',
                headers={'Authorization': f'Bearer {OPENAI_API_KEY}'}, json=corpo)
        resposta.raise_for_status()
        dados = json.loads(_texto_da_resposta(resposta.json()))
        nome_en = str(dados['name']).strip()
        descricao_en = str(dados['description']).strip() if descricao.strip() else ''
        if not nome_en or len(nome_en) > 200 or len(descricao_en) > 500:
            raise ValueError('Resposta de tradução inválida')
        return {'nmproduto_en': nome_en, 'dsproduto_en': descricao_en}
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(503, 'Não foi possível traduzir. Tente novamente ou preencha em inglês.') from exc
