"""Bounded requests for the existing shop origin and publisher identities."""
import json
import re
from datetime import datetime
from urllib.error import HTTPError
from urllib.request import Request

from core import ROOT, ServerOperationError, read_json
from i18n import get_language
from package_format import safe_id


def t(zh, en):
    return en if get_language() == "en" else zh


def local_time(value):
    if not value:
        return "—"
    if not isinstance(value, str):
        return "—"
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if instant.tzinfo is not None:
            return instant.astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        pass
    return value[:40]


def request(service, route, *, data=None, headers=None, method=None, limit=256 * 1024, binary=False):
    if not service.base:
        raise RuntimeError(t("商店服务地址尚未配置。", "The shop service is not configured."))
    if not route.startswith("/ce2/v1/") or ".." in route or "#" in route:
        raise ValueError(t("服务接口无效。", "Invalid service route."))
    fields = {"Accept": "application/octet-stream" if binary else "application/json", **(headers or {})}
    raw = None
    if data is not None:
        fields["Content-Type"] = "application/json"
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    operation = Request(service.base + route, data=raw, headers=fields,
                        method=method or ("POST" if raw is not None else "GET"))
    try:
        with service.opener.open(operation, timeout=12) as response:
            body = response.read(limit + 1)
    except HTTPError as exc:
        raise ServerOperationError(t("服务请求失败（HTTP {code}）。", "Service request failed (HTTP {code}).").format(code=exc.code), exc.code) from None
    if len(body) > limit:
        raise ValueError(t("服务数据超过大小限制。", "The response exceeds the size limit."))
    return body if binary else json.loads(body)


def publisher_keys(path=None):
    try:
        keys = read_json(path or ROOT / "publisher-keys.json")
    except (OSError, ValueError):
        return {}
    return {name: token for name, token in keys.items()
            if isinstance(name, str) and safe_id(name) and isinstance(token, str)
            and re.fullmatch("[a-f0-9]{64}", token)} if isinstance(keys, dict) else {}


def message_id(value):
    if not isinstance(value, str) or re.fullmatch("[a-f0-9]{32}", value) is None:
        raise ValueError(t("反馈编号无效。", "Invalid feedback ID."))
    return value


def shop_identity(app):
    """Capture one account and its bearer together for the current shop."""
    client = getattr(app, "accounts", None)
    service = app.service
    if client is None:
        return None
    account, headers = client.authorization_for(service)
    if not account or account["role"] not in {"developer", "admin"}:
        return None
    return {"account": account, "headers": headers, "service": service, "client": client}


def identity_current(identity):
    client = identity.get("client")
    if client is None:
        return True
    expected = identity["account"]
    account, headers = client.authorization_for(identity["service"], role=expected["role"],
                                                account_id=expected["account_id"])
    return account == expected and headers.get("Authorization") == identity["headers"].get("Authorization")


def _require_current(identity):
    if not identity_current(identity):
        raise RuntimeError(t("账号会话已变化，请重新打开此窗口。", "The account session changed. Reopen this window."))


def _reject_unauthorized(identity, error):
    if error.status == 401 and identity.get("client") is not None:
        identity["client"].reject_headers(identity["service"], identity["headers"])


def identity_request(identity, route, **options):
    _require_current(identity)
    try:
        return request(identity["service"], route, headers=identity["headers"], **options)
    except ServerOperationError as error:
        _reject_unauthorized(identity, error)
        raise


def author_choices(identity, selected=""):
    if identity is None:
        return ()
    account = identity["account"]
    authors = list(account["authors"])
    if account["role"] == "admin":
        authors.insert(0, selected or (account["name"] if safe_id(account["name"]) else "admin"))
    return tuple(dict.fromkeys(authors))


def can_upload_as(identity, author):
    if identity is None:
        return False
    account = identity["account"]
    if account["role"] == "admin":
        return True
    # A newly upgraded developer owns no legacy author yet. The service may
    # bind their actual account name to a new work after checking ownership.
    return author.casefold() in {value.casefold() for value in [account["name"], *account["authors"]]}


def author_request(identity, ident, author, changes=None):
    _require_current(identity)
    try:
        return identity["service"].author_mod(ident, author, changes=changes, auth=identity["headers"])
    except ServerOperationError as error:
        _reject_unauthorized(identity, error)
        raise


def upload_request(identity, path, sha256, tags):
    _require_current(identity)
    try:
        return identity["service"].upload_mod(path, None, sha256, tags=tags, auth=identity["headers"])
    except ServerOperationError as error:
        _reject_unauthorized(identity, error)
        raise


def message_identities(app):
    """Secrets remain in memory and are sent only to their configured existing service."""
    choices = []
    if getattr(app, "accounts", None) is not None:
        identity = shop_identity(app)
        if identity is None:
            return choices
        if identity["account"]["role"] == "admin":
            return [{**identity, "label": t("社区维护者（全部反馈）", "Community maintainer (all feedback)")}]
        for author in identity["account"]["authors"]:
            choices.append({**identity, "label": author,
                            "headers": {**identity["headers"], "X-CE2-Author": author}})
        return choices
    admin = app.shop_admin
    if admin is not None and app.service.base.rstrip("/") == admin.service.base.rstrip("/"):
        choices.append({"label": t("社区维护者（全部反馈）", "Community maintainer (all feedback)"),
                        "headers": {"X-CE2-Shop-Admin": admin.token}, "service": admin.service})
    for author, token in sorted(publisher_keys(getattr(app, "publisher_keys_path", None)).items()):
        choices.append({"label": author, "headers": {"X-CE2-Author": author, "X-CE2-Publisher": token},
                        "service": app.service})
    return choices
