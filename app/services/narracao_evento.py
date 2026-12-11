"""Texto da apresentação falada, compartilhado pelo Partner e pelo Client."""

import asyncio
import base64
import io
import hashlib
import json
import wave
from datetime import datetime
from zoneinfo import ZoneInfo

import websockets

from app.core.config import OPENAI_API_KEY


_DIAS = ('segunda-feira', 'terça-feira', 'quarta-feira', 'quinta-feira', 'sexta-feira', 'sábado', 'domingo')
_MESES = ('janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho',
          'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro')


def texto_narracao_evento(evento, nome_loja: str | None = None) -> str:
    titulo = (evento.nmtituloevento or '').strip()
    inicio = evento.dtinicioevento
    local = (evento.nmlocalevento or nome_loja or '').strip()
    partes = [f'Vem aí {titulo}!' if titulo else 'Vem aí um evento especial!']
    if isinstance(inicio, datetime):
        if inicio.tzinfo is not None:
            inicio = inicio.astimezone(ZoneInfo('America/Sao_Paulo'))
        hora = f'{inicio.hour} horas'
        if inicio.minute:
            hora += f' e {inicio.minute} minutos'
        partes.append(f'{_DIAS[inicio.weekday()]}, {inicio.day} de {_MESES[inicio.month - 1]}, às {hora}.')
    if local:
        partes.append(f'Local: {local}.')
    partes.append('Venha curtir com a gente! Clubbar, sua diversão começa aqui.')
    return ' '.join(partes)


def hash_narracao(texto: str) -> str:
    return hashlib.sha256(texto.encode('utf-8')).hexdigest()


def url_narracao_atual(evento, nome_loja: str | None = None) -> str | None:
    texto = texto_narracao_evento(evento, nome_loja)
    if getattr(evento, 'hashnarracaoevento', None) != hash_narracao(texto):
        return None
    return getattr(evento, 'urlnarracaoevento', None)


async def gerar_audio_narracao(texto: str) -> bytes:
    """Gera WAV pelo Realtime; a chave permanece no servidor."""
    if not OPENAI_API_KEY:
        raise RuntimeError('A geração de narração não está configurada.')
    audio = bytearray()
    concluido = False
    url = 'wss://api.openai.com/v1/realtime?model=gpt-realtime-2.1-mini'
    # A chamada do Partner expira em 30 segundos.
    async with asyncio.timeout(25):
        async with websockets.connect(
            url, additional_headers={'Authorization': f'Bearer {OPENAI_API_KEY}'},
            max_size=4 * 1024 * 1024,
        ) as conexao:
            await conexao.send(json.dumps({
                'type': 'session.update',
                'session': {'type': 'realtime', 'output_modalities': ['audio'],
                            'audio': {'output': {'format': {'type': 'audio/pcm', 'rate': 24000},
                                                 'voice': 'marin'}}},
            }))
            while True:
                resposta = json.loads(await conexao.recv())
                if resposta['type'] == 'error':
                    raise RuntimeError('Não foi possível configurar a voz.')
                if resposta['type'] == 'session.updated':
                    break
            await conexao.send(json.dumps({
                'type': 'response.create',
                'response': {'output_modalities': ['audio'],
                             'instructions': 'Leia em português brasileiro, de forma animada e natural, exatamente o texto a seguir, sem acrescentar ou alterar informações: ' + texto},
            }))
            async for mensagem in conexao:
                resposta = json.loads(mensagem)
                if resposta['type'] == 'response.output_audio.delta':
                    audio.extend(base64.b64decode(resposta['delta'], validate=True))
                    if len(audio) > 5 * 1024 * 1024:
                        raise RuntimeError('A narração ultrapassou o tamanho permitido.')
                elif resposta['type'] == 'error':
                    raise RuntimeError('Não foi possível gerar a narração.')
                elif resposta['type'] == 'response.done':
                    if resposta.get('response', {}).get('status') != 'completed':
                        raise RuntimeError('A narração não foi concluída.')
                    concluido = True
                    break
    if not concluido or not audio:
        raise RuntimeError('A narração retornou sem áudio.')
    saida = io.BytesIO()
    with wave.open(saida, 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24000)
        wav.writeframes(audio)
    return saida.getvalue()
