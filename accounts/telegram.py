import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

TELEGRAM_API_URL = "https://api.telegram.org/bot{token}/{method}"


def _sanitize_for_log(value: object) -> str:
    """Neutraliza saltos de línea para evitar log injection."""
    return str(value).replace("\r", "").replace("\n", "")


def teclado_visto(solicitud_id: int) -> list:
    """Teclado en línea con un botón 'Ya lo vi' (TR-75), para confirmar sin tener que
    escribir /visto a mano. El callback_data lleva el id de la solicitud para que el
    webhook sepa exactamente qué reunión confirmar."""
    return [[{"text": "Ya lo vi ✅", "callback_data": f"visto:{solicitud_id}"}]]


def enviar_mensaje_telegram(chat_id: str, texto: str, botones: list | None = None) -> bool:
    """Envía un mensaje por Telegram, con botones en línea opcionales (ver `teclado_visto`).
    Devuelve True si se envió, False si falló (y lo registra en el log)."""
    token = settings.TELEGRAM_BOT_TOKEN
    if not token:
        logger.error("TELEGRAM_BOT_TOKEN no está configurado; no se puede enviar el mensaje.")
        return False
    url = TELEGRAM_API_URL.format(token=token, method="sendMessage")
    payload = {"chat_id": chat_id, "text": texto}
    if botones:
        payload["reply_markup"] = {"inline_keyboard": botones}
    try:
        response = requests.post(url, json=payload, timeout=10)
        response.raise_for_status()
        return True
    except requests.RequestException as exc:
        # No se registra 'exc' completo: el error de requests puede incluir la URL de la
        # llamada, que contiene el token del bot. Solo se guarda el tipo de error.
        logger.warning(
            "No se pudo enviar el mensaje de Telegram a %s (%s).",
            _sanitize_for_log(chat_id),
            type(exc).__name__,
        )
        return False


def responder_callback_telegram(callback_query_id: str, texto: str | None = None) -> bool:
    """Responde a un click de botón en línea (TR-75): quita el 'cargando' del botón y,
    si se pasa texto, muestra un aviso emergente breve en Telegram."""
    token = settings.TELEGRAM_BOT_TOKEN
    if not token:
        logger.error("TELEGRAM_BOT_TOKEN no está configurado; no se puede responder el callback.")
        return False
    url = TELEGRAM_API_URL.format(token=token, method="answerCallbackQuery")
    payload = {"callback_query_id": callback_query_id}
    if texto:
        payload["text"] = texto
    try:
        response = requests.post(url, json=payload, timeout=10)
        response.raise_for_status()
        return True
    except requests.RequestException as exc:
        logger.warning(
            "No se pudo responder el callback de Telegram (%s).",
            type(exc).__name__,
        )
        return False