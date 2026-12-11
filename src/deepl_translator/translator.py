"""DeepL API クライアント（/v2/translate, /v2/glossaries）。"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Callable

import requests

from . import __version__
from .chunker import (
    DEFAULT_MAX_CHARS,
    DEFAULT_MAX_REQUEST_BYTES,
    _split_sentences,
    build_batches,
    split_into_chunks,
)

FREE_URL = "https://api-free.deepl.com/v2/translate"
PRO_URL = "https://api.deepl.com/v2/translate"

SOURCE_LANGS = {"auto": None, "EN": "EN", "DE": "DE"}
TARGET_LANG = "JA"
# 自動付与する context（直前チャンク末尾）の最大文字数
DEFAULT_CONTEXT_CHARS = 1000


class DeepLError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status  # HTTP ステータス（通信エラーなど応答がないときは None）


@dataclass
class TranslationResult:
    chunks: list[str]
    translations: list[str]
    detected_source_langs: list[str]
    billed_characters: int

    @property
    def text(self) -> str:
        return "\n\n".join(self.translations)

    def bilingual(self) -> str:
        return "\n\n".join(f"{s}\n\n{t}\n\n---" for s, t in zip(self.chunks, self.translations))


def get_auth_key() -> str:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass
    key = os.environ.get("DEEPL_AUTH_KEY")
    if not key:
        raise DeepLError("環境変数 DEEPL_AUTH_KEY が設定されていません（.env でも可）")
    return key


def endpoint_for(key: str) -> str:
    return os.environ.get("DEEPL_API_URL") or (FREE_URL if key.endswith(":fx") else PRO_URL)


class DeepLTranslator:
    def __init__(self, auth_key: str | None = None, max_retries: int = 5, timeout: float = 60):
        self.auth_key = auth_key or get_auth_key()
        self.url = endpoint_for(self.auth_key)
        self.max_retries = max_retries
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"DeepL-Auth-Key {self.auth_key}",
                "Content-Type": "application/json",
                "User-Agent": f"deepl-translator/{__version__}",
            }
        )

    def _post(self, body: dict) -> dict:
        return self._request("POST", self.url, body)

    def _api_url(self, path: str) -> str:
        """/v2/translate と同じ階層の API URL（例: glossaries → .../v2/glossaries）。"""
        return self.url.rsplit("/", 1)[0] + "/" + path

    def _request(self, method: str, url: str, body: dict | None = None, *, idempotent: bool = True) -> dict:
        """idempotent=False（用語集の作成など）は、サーバー側で処理済みかもしれない失敗
        （5xx・接続後の通信エラー）を再試行しない。429 と接続タイムアウトは未処理なので再試行する。"""
        delay = 1.0
        for attempt in range(self.max_retries + 1):
            wait = delay
            try:
                resp = self.session.request(method, url, json=body, timeout=self.timeout)
            except requests.RequestException as e:
                if attempt == self.max_retries or not (idempotent or isinstance(e, requests.ConnectTimeout)):
                    raise DeepLError(f"通信エラー: {e}") from e
            else:
                if resp.status_code in (200, 201):
                    return resp.json()
                if resp.status_code == 204:
                    return {}
                # 429: レート制限 / 5xx: 一時障害 → 指数バックオフで再試行
                retryable = (429, 500, 502, 503, 504) if idempotent else (429,)
                if resp.status_code not in retryable or attempt == self.max_retries:
                    raise DeepLError(_error_message(resp), resp.status_code)
                wait = _retry_after(resp) or delay
            time.sleep(wait)
            delay = min(delay * 2, 30)
        raise DeepLError("再試行回数を超えました")

    def translate_texts(self, texts: list[str], source_lang: str | None, **opts) -> list[dict]:
        body = {"text": texts, "target_lang": TARGET_LANG, **opts}
        if source_lang:
            body["source_lang"] = source_lang
        data = self._post(body)
        return data["translations"]

    def translate_document_text(
        self,
        text: str,
        source_lang: str | None = None,
        max_chars: int = DEFAULT_MAX_CHARS,
        max_request_bytes: int = DEFAULT_MAX_REQUEST_BYTES,
        formality: str | None = None,
        context: str | None = None,
        auto_context: bool = True,
        context_chars: int = DEFAULT_CONTEXT_CHARS,
        glossary_id: str | None = None,
        progress: Callable[[int, int], None] | None = None,
    ) -> TranslationResult:
        """auto_context=True なら、直前チャンク末尾の数文を context として各チャンクに付ける。

        DeepL の context はリクエスト単位なので、auto_context 有効時は 1 チャンク = 1 リクエストになる
        （課金文字数は変わらない。context は課金対象外）。
        """
        chunks = split_into_chunks(text, max_chars=max_chars)
        base: dict = {"show_billed_characters": True}
        if formality:
            base["formality"] = formality
        if glossary_id:
            if not source_lang:
                raise DeepLError("用語集を使うには原文言語（-s EN など）の指定が必要です")
            base["glossary_id"] = glossary_id

        # (送信テキスト群, 追加パラメータ) のリスト
        requests_: list[tuple[list[str], dict]] = []
        if auto_context:
            for i, chunk in enumerate(chunks):
                ctx = build_context(context, chunks[i - 1] if i else None, context_chars)
                extra = {**base, **({"context": ctx} if ctx else {})}
                requests_.append(([chunk], extra))
        else:
            extra = {**base, **({"context": context} if context else {})}
            size_params = {"target_lang": TARGET_LANG, "source_lang": source_lang or "", **extra}
            for batch in build_batches(chunks, max_request_bytes=max_request_bytes, extra_params=size_params):
                requests_.append((batch.texts, extra))

        translations: list[str] = []
        detected: list[str] = []
        billed = 0
        for n, (texts, extra) in enumerate(requests_, 1):
            results = self.translate_texts(texts, source_lang, **extra)
            for r in results:
                translations.append(r["text"])
                detected.append(r.get("detected_source_language", ""))
                billed += r.get("billed_characters", 0)
            if progress:
                progress(n, len(requests_))
        return TranslationResult(chunks, translations, detected, billed)

    def usage(self) -> dict:
        return self._request("GET", self._api_url("usage"))

    def create_glossary(self, name: str, source_lang: str, entries: list[tuple[str, str]]) -> str:
        """用語集を作成して glossary_id を返す（/v2/glossaries、TSV 形式）。"""
        body = {
            "name": name,
            "source_lang": source_lang.lower(),
            "target_lang": TARGET_LANG.lower(),
            "entries": entries_to_tsv(entries),
            "entries_format": "tsv",
        }
        try:
            return self._request("POST", self._api_url("glossaries"), body, idempotent=False)["glossary_id"]
        except DeepLError as e:
            if e.status is not None and 400 <= e.status < 500:
                # 4xx は受け付けられていないので、用語集は作られていない
                raise DeepLError(f"用語集の作成に失敗しました: {e}", e.status) from e
            raise DeepLError(
                f"用語集の作成に失敗しました: {e}\n"
                "（作成済みのまま残っている場合があります。DeepL の用語集一覧で確認してください）",
                e.status,
            ) from e

    def delete_glossary(self, glossary_id: str) -> None:
        self._request("DELETE", self._api_url(f"glossaries/{glossary_id}"))


def load_glossary(path) -> list[tuple[str, str]]:
    """用語集 TSV（原語<TAB>訳語<TAB>備考…）を読む。`#` 行と空行は無視。原語の重複はエラー。"""
    from pathlib import Path

    entries: dict[str, str] = {}
    for n, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        cols = [c.strip() for c in raw.split("\t")]
        if len(cols) < 2 or not cols[0] or not cols[1]:
            raise ValueError(f"{path}:{n}: 「原語<TAB>訳語」の形式ではありません: {raw!r}")
        if cols[0] in entries:
            raise ValueError(f"{path}:{n}: 原語が重複しています: {cols[0]!r}")
        entries[cols[0]] = cols[1]
    if not entries:
        raise ValueError(f"{path}: 用語が 1 件もありません")
    return list(entries.items())


def entries_to_tsv(entries: list[tuple[str, str]]) -> str:
    return "\n".join(f"{s}\t{t}" for s, t in entries)


def build_context(user_context: str | None, previous_chunk: str | None, max_chars: int) -> str | None:
    """ユーザー指定の context と、直前チャンク末尾の数文（文の途中から始めない）を結合する。"""
    parts: list[str] = []
    if user_context:
        parts.append(user_context.strip())
    if previous_chunk and max_chars > 0:
        tail: list[str] = []
        length = 0
        for sent in reversed(_split_sentences(previous_chunk.replace("\n\n", " "))):
            if tail and length + len(sent) + 1 > max_chars:
                break
            tail.insert(0, sent)
            length += len(sent) + 1
        joined = " ".join(tail)
        parts.append(joined[-max_chars:])  # 1 文が長すぎる場合の保険
    return "\n\n".join(parts) or None


def _retry_after(resp: requests.Response, max_wait: float = 60) -> float | None:
    """Retry-After ヘッダ（秒数）があればその値を返す（上限 max_wait 秒）。"""
    try:
        sec = float(resp.headers.get("Retry-After", ""))
    except ValueError:
        return None
    return min(sec, max_wait) if sec > 0 else None


def _error_message(resp: requests.Response) -> str:
    hints = {
        403: "認証失敗（キーまたは Free/Pro エンドポイントを確認）",
        413: "リクエストが大きすぎます（max_request_bytes を小さく）",
        429: "リクエストが多すぎます",
        456: "翻訳文字数の上限（クォータ）に達しました",
    }
    try:
        detail = resp.json().get("message", resp.text)
    except ValueError:
        detail = resp.text
    hint = hints.get(resp.status_code, "")
    # 456 は文字数の上限だけでなく、用語集の数の上限（"Too many glossaries"）でも返る
    if resp.status_code == 456 and "glossar" in str(detail).lower():
        hint = "用語集の数が上限に達しています（DeepL の用語集一覧で不要なものを削除してください）"
    return f"DeepL API エラー {resp.status_code}: {hint} {detail}".strip()
