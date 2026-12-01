"""Conservative evidence redaction. Raw subprocess bytes are never persisted."""

import re
import unicodedata


def sanitize(value, paths=()):
    text = str(value)
    text = re.sub(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)", "", text)
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    text = "".join(c for c in text if c in "\n\t" or not unicodedata.category(c).startswith("C"))
    for path in sorted((str(p) for p in paths if p), key=len, reverse=True):
        text = text.replace(path, "<path>")
        text = text.replace(path.replace("\\", "/"), "<path>")
    text = re.sub(r"(?i)\bBearer\s+\S+", "******", text)
    text = re.sub(
        r"(?i)((?:[\"']?)(?:access[_-]?token|refresh[_-]?token|api[_-]?key|"
        r"password|secret|authorization|signature|sig)(?:[\"']?)\s*[:=]\s*)"
        r"(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s,;&}]+)", r"\1<redacted>", text)
    text = re.sub(r"https?://[^\s<>\"']+", "<url>", text, flags=re.I)
    text = re.sub(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", "<id>", text, flags=re.I)
    text = re.sub(r"\b[A-Za-z0-9_-]{24,}(?:\.[A-Za-z0-9_-]+)*\b", "<opaque>", text)
    text = re.sub(r"(?i)(?:[a-z]:[\\/]|\\\\)[^\s\"'<>]+", "<path>", text)
    text = re.sub(r"(?<![\w:])/(?:[^\s/\"'<>]+/)*[^\s\"'<>]+", "<path>", text)
    return text


def sanitize_tree(value, paths=()):
    if isinstance(value, dict):
        # This helper is for trusted report/adapter schemas, not arbitrary output keys.
        return {k: sanitize_tree(v, paths) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize_tree(v, paths) for v in value]
    return sanitize(value, paths) if isinstance(value, str) else value
