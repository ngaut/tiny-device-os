"""Carry a short spoken exchange across Cloud workers in the authenticated badge's RAM."""
import base64
import hmac
import json
from cryptography.fernet import Fernet, InvalidToken

MAX_TOKEN = 8192
MAX_TURNS = 4
EXCERPT_CHARS = 240


def _cipher(ctx, device):
    secret = ctx["cfg"]["server"].get("admin_token")
    if not secret or not device or "app_dir" not in ctx:
        return None
    key = hmac.digest(secret.encode(), ("jarvis/dialogue/v1/" + device).encode(), "sha256")
    return Fernet(base64.urlsafe_b64encode(key))


def dialogue(messages):
    """Yield spoken messages and completed clarification answers in conversation order."""
    questions = set()
    for msg in messages:
        role, text = msg.get("role"), msg.get("content")
        if role == "assistant":
            questions = {call["id"] for call in msg.get("tool_calls", [])
                         if call.get("function", {}).get("name") == "badge_ask"}
        elif role in ("user", "system"):
            questions.clear()
        elif role == "tool" and msg.get("tool_call_id") in questions:
            questions.remove(msg["tool_call_id"])
            try:
                result = json.loads(text)
            except (TypeError, ValueError):
                continue
            answers = result.get("answers") if isinstance(result, dict) else None
            if isinstance(answers, list):
                for answer in answers:
                    value = json.dumps(answer, ensure_ascii=False, separators=(",", ":"))
                    yield {"role": "user", "content": "Badge answer: " + value}
        if role in ("user", "assistant") and isinstance(text, str) and text.strip():
            yield {"role": role, "content": text}


def checkpoint(ctx, sess, messages):
    cipher = _cipher(ctx, sess.device)
    if not cipher:
        return None
    excerpt = [[msg["role"], msg["content"][:EXCERPT_CHARS]] for msg in dialogue(messages)]
    if not excerpt:
        return None
    recent = ctx.setdefault("recent_dialogue", [])
    recent.append(excerpt)
    del recent[:-MAX_TURNS]
    seq = ctx["dialogue_seq"] = ctx.get("dialogue_seq", 0) + 1
    while True:
        raw = json.dumps([seq, recent], ensure_ascii=False, separators=(",", ":")).encode()
        token = cipher.encrypt(raw).decode("ascii")
        if len(token) <= MAX_TOKEN:
            return token
        if len(recent) > 1:
            del recent[0]
        else:
            # A long single exchange must still fit the transport. Keep its request and newest answers.
            del excerpt[1]


def restore(ctx, device, token):
    if not isinstance(token, str) or not 0 < len(token) <= MAX_TOKEN:
        return
    cipher = _cipher(ctx, device)
    if not cipher:
        return
    try:
        seq, turns = json.loads(cipher.decrypt(token.encode("ascii")))
        if type(seq) is not int or seq <= ctx.get("dialogue_seq", 0):
            return
        if not isinstance(turns, list) or not 0 < len(turns) <= MAX_TURNS:
            return
        history = []
        for turn in turns:
            if not isinstance(turn, list) or not turn:
                return
            for role, text in turn:
                if role not in ("user", "assistant") or not isinstance(text, str) or len(text) > EXCERPT_CHARS:
                    return
                history.append({"role": role, "content": text})
    except (InvalidToken, TypeError, ValueError):
        return
    ctx.update(dialogue_seq=seq, recent_dialogue=turns, history=history)
