"""C1: the only code that talks to Telegram's Bot API (docs/docs/MESSAGING_PLAN.md, 架構).

Standard library only: getMe, getUpdates (long polling), sendMessage and a few more over HTTPS."""
import json
import urllib.error
import urllib.request

from django.conf import settings

# Telegram's own limit for one message.
MAX_TEXT = 4096


class TelegramError(Exception):
    def __init__(self, status, description, retry_after=None):
        super().__init__(f"{status} {description}".strip())
        self.status = status
        self.description = description
        self.retry_after = retry_after

    @property
    def unauthorized(self):
        return self.status == 401

    @property
    def undeliverable(self):
        """The chat cannot take messages from this bot (blocked it, never started it, deleted)."""
        return self.status in (400, 403)


class Client:
    def __init__(self, token, base=None, timeout_margin=10):
        self.token = token
        self.base = (base or getattr(settings, "TELEGRAM_API_BASE", "") or "https://api.telegram.org").rstrip("/")
        self.timeout_margin = timeout_margin

    def call(self, method, http_timeout=15, **params):
        request = urllib.request.Request(
            f"{self.base}/bot{self.token}/{method}", data=json.dumps(params).encode(),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=http_timeout) as response:
                body = json.load(response)
        except urllib.error.HTTPError as failure:
            try:
                body = json.load(failure)
            except ValueError:
                body = {}
            retry = (body.get("parameters") or {}).get("retry_after")
            # Never the URL: it carries the token.
            raise TelegramError(failure.code, body.get("description", ""), retry) from None
        except (urllib.error.URLError, TimeoutError, OSError) as failure:
            raise TelegramError(0, f"無法連線到 Telegram：{getattr(failure, 'reason', failure)}") from None
        except ValueError:
            raise TelegramError(0, "Telegram 的回應無法解讀") from None
        if not body.get("ok"):
            raise TelegramError(body.get("error_code", 0), body.get("description", ""),
                                (body.get("parameters") or {}).get("retry_after"))
        return body["result"]

    def get_me(self):
        return self.call("getMe")

    def get_updates(self, offset, timeout):
        return self.call("getUpdates", http_timeout=timeout + self.timeout_margin, offset=offset, timeout=timeout,
                         allowed_updates=["message", "callback_query"])

    def send_message(self, chat_id, text, markup=None):
        params = {"chat_id": chat_id, "text": text[:MAX_TEXT], "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}}
        if markup:
            params["reply_markup"] = markup
        return self.call("sendMessage", **params)

    def edit_message(self, chat_id, message_id, text, markup=None):
        """Replace a message the bot sent; without markup its buttons go."""
        params = {"chat_id": chat_id, "message_id": message_id, "text": text[:MAX_TEXT], "parse_mode": "HTML",
                  "link_preview_options": {"is_disabled": True}}
        if markup:
            params["reply_markup"] = markup
        return self.call("editMessageText", **params)

    def answer_callback(self, callback_id, text=""):
        return self.call("answerCallbackQuery", callback_query_id=callback_id, text=text[:200])

    def get_file(self, file_id):
        return self.call("getFile", file_id=file_id)

    def download(self, file_path, max_bytes):
        """The file's bytes, refusing more than max_bytes. The URL carries the token: never in an error."""
        try:
            with urllib.request.urlopen(f"{self.base}/file/bot{self.token}/{file_path}", timeout=60) as response:
                data = response.read(max_bytes + 1)
        except urllib.error.HTTPError as failure:
            raise TelegramError(failure.code, "無法下載檔案") from None
        except (urllib.error.URLError, TimeoutError, OSError) as failure:
            raise TelegramError(0, f"無法下載檔案：{getattr(failure, 'reason', failure)}") from None
        if len(data) > max_bytes:
            raise TelegramError(413, "檔案太大")
        return data
