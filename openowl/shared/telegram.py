"""The Telegram side shared by the bots that answer questions: send text and photos, read the owner's messages."""
import threading
import time
from contextlib import contextmanager
from typing import Callable

import httpx

from openowl.shared.config import env


class Bot:
    def __init__(self, token_key: str):
        keys = env()
        self.chat = keys["TG_CHAT_ID"]
        self.api = f"https://api.telegram.org/bot{keys[token_key]}"

    def send(self, text: str) -> int | None:
        r = httpx.post(f"{self.api}/sendMessage", timeout=30, json={
            "chat_id": self.chat, "text": text[:4096], "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}})
        return r.json().get("result", {}).get("message_id") if r.status_code == 200 else None

    def edit(self, message_id: int | None, text: str) -> None:
        """Replace the 'working on it' note with the answer; send a new message if that fails."""
        if message_id:
            r = httpx.post(f"{self.api}/editMessageText", timeout=30, json={
                "chat_id": self.chat, "message_id": message_id, "text": text[:4096], "parse_mode": "HTML",
                "link_preview_options": {"is_disabled": True}})
            if r.status_code == 200:
                return
        self.send(text)

    @contextmanager
    def working(self, note: str):
        """Show at once that the question arrived, and keep "typing..." on until the answer is ready
        (Telegram clears it after 5 seconds; a model swap on the Pi can take a minute)."""
        mid = self.send(f"<i>{note}</i>")
        stop = threading.Event()

        def keep_typing():
            while not stop.is_set():
                try:
                    self.typing()
                except httpx.HTTPError:
                    pass
                stop.wait(4)
        threading.Thread(target=keep_typing, daemon=True).start()
        try:
            yield mid
        finally:
            stop.set()

    def photo(self, image: bytes, caption: str, name: str = "image.jpg", mime: str = "image/jpeg") -> None:
        httpx.post(f"{self.api}/sendPhoto", timeout=60, data={"chat_id": self.chat, "caption": caption[:1024], "parse_mode": "HTML"},
                   files={"photo": (name, image, mime)})

    def typing(self) -> None:
        httpx.post(f"{self.api}/sendChatAction", timeout=10, json={"chat_id": self.chat, "action": "typing"})

    def updates(self, offset: int) -> list[dict]:
        r = httpx.get(f"{self.api}/getUpdates", timeout=60, params={"offset": offset, "timeout": 50, "allowed_updates": '["message"]'})
        return r.json().get("result", []) if r.status_code == 200 else []


def serve(bot: Bot, handle: Callable[[str], None], help_text: str) -> None:
    """Answer the owner's messages forever; everyone else is ignored."""
    offset = 0
    while True:
        try:
            for u in bot.updates(offset):
                offset = u["update_id"] + 1
                msg = u.get("message") or {}
                if str(msg.get("chat", {}).get("id")) != bot.chat or not msg.get("text"):
                    continue
                text = msg["text"].strip()
                if text in ("/start", "/help"):
                    bot.send(help_text)
                else:
                    try:
                        handle(text)
                    except (httpx.HTTPError, KeyError, ValueError, IndexError) as err:
                        print("error:", type(err).__name__, err, flush=True)
                        bot.send("ดึงข้อมูลไม่สำเร็จ ลองใหม่อีกครั้ง")
        except (httpx.HTTPError, KeyError, ValueError) as err:
            print("error:", type(err).__name__, err, flush=True)
            time.sleep(10)
