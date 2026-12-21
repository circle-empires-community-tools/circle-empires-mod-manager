"""Configuration sync coordinator. Store and subscription writes stay on Tk's thread."""
from copy import deepcopy
from contextlib import contextmanager
import time
from urllib.parse import urlencode

from account_client import AccountError
from core import put_json, read_json
from manager_subscriptions import controller
from profile_sync import SyncState
from shop_client import t


FIELDS = ("profiles", "members", "profile_order", "dependency_exclusions")


class ManagerSync:
    def __init__(self, app):
        self.app = app
        self.store = app.store
        self.model = SyncState(self.store.root)
        self.journal = self.store.root / "profile-sync-projection.json"
        self.busy = False
        self.last_input = None
        self.next_check = 0
        self.pending = []
        self.notice = ""
        self.package_checks = set()
        if self.journal.is_file():
            projection = read_json(self.journal)
            self._finish_projection(projection)

    @property
    def subscriptions(self):
        return controller(self.app).state

    def _view(self):
        return deepcopy({**{key: self.store.state.get(key, {}) for key in FIELDS},
                         "selected": self.store.state["selected"]})

    def _finish_projection(self, record):
        ctl = controller(self.app)
        if self._view() != record["profiles"] or ctl.state.data != record["subscriptions"]:
            ctl._invalidate(preserve_check=True)
            if self._view() != record["profiles"]:
                self.store._commit_state({**self.store.state, **record["profiles"]})
            if ctl.state.data != record["subscriptions"]:
                ctl.state.commit(record["subscriptions"])
        self.model.data = record["model"]
        self.model._save(force=True)
        self.journal.unlink(missing_ok=True)

    def _project(self, view, subscriptions):
        record = {"profiles": view, "subscriptions": subscriptions, "model": self.model.data}
        put_json(self.journal, record)
        self._finish_projection(record)

    @contextmanager
    def _projection(self):
        before = deepcopy(self.model.data)
        self.model.defer_writes = True
        try:
            yield
        except BaseException:
            self.model.data = before
            raise
        finally:
            self.model.defer_writes = False

    def _activate(self, ident):
        previous = self.model.data.get("bound")
        if previous == ident:
            return
        if not previous:
            # Existing local workspace is offered only on first account use.
            self.model.data["bound"] = ident
            self.model._save()
            return
        self.capture()
        with self._projection():
            views = self.model.data.setdefault("views", {})
            views[previous] = {"profiles": self._view(), "subscriptions": deepcopy(self.subscriptions.data)}
            saved = views.pop(ident, None)
            if saved is None:
                name = t("默认", "Default")
                saved = {"profiles": {"profiles": {name: {}}, "selected": name,
                                       "members": {}, "profile_order": {}, "dependency_exclusions": {}},
                         "subscriptions": {"schema": 1, "mods": {}, "auto_update": True}}
                self.model.data.setdefault("first_pull", {})[ident] = name
            self.model.data["bound"] = ident
            self._project(saved["profiles"], saved["subscriptions"])
        self.last_input = None
        self.pending = []
        self.app.refresh()

    def _inventory(self):
        return {key: pair[0]["sha256"] for key, pair in self.store.packages.items()}

    def protected_members(self):
        ident = self.model.data.get("bound")
        if not ident:
            return set()
        names = {value: key for key, value in self.model.profile_ids(ident).items()}
        return {(names[row["profile_id"]], row["id"]) for row in self.pending if row["profile_id"] in names}

    def capture(self):
        if self.journal.is_file():
            self._finish_projection(read_json(self.journal))
        ident = self.model.data.get("bound")
        if not ident:
            return False
        view = self._view()
        view.pop("selected")
        placeholder = self.model.data.get("first_pull", {}).get(ident)
        subs = deepcopy(self.subscriptions.data)
        empty = self._empty_profile(view, placeholder)
        if empty:
            for field in FIELDS:
                view[field].pop(placeholder, None)
        include_settings = not placeholder or subs.get("auto_update") is False
        snapshot = (ident, view, subs, self._inventory(), include_settings)
        if self.last_input == snapshot:
            return False
        self.model.capture(*snapshot[:-1], include_settings=include_settings)
        self.last_input = snapshot
        return True

    def poll(self, force=False):
        account = self.app.accounts.account
        if self.journal.is_file():
            self._finish_projection(read_json(self.journal))
        if account is None:
            self.capture()
            return
        ident = account["account_id"]
        self._activate(ident)
        first = self.model.data.get("first_pull", {}).get(ident)
        dirty = self.capture()
        if self.busy or (not force and not dirty and time.monotonic() < self.next_check):
            return
        self.busy = True
        self.next_check = time.monotonic() + 45
        self.app.later(lambda: self.app.accounts.get_config(ident),
                       lambda doc: self._pulled(ident, doc, first), self._failed)

    def _current(self, ident):
        account = self.app.accounts.account
        return bool(account and account["account_id"] == ident and self.model.data.get("bound") == ident)

    @staticmethod
    def _empty_profile(view, name):
        return bool(name and name in view["profiles"] and not any(view[k].get(name) for k in FIELDS))

    def _materialize(self, ident, *, remove_placeholder=None):
        view = self._view()
        if self._empty_profile(view, remove_placeholder) and remove_placeholder not in self.model.profile_ids(ident):
            for field in FIELDS:
                view[field].pop(remove_placeholder, None)
        view, subs, self.pending = self.model.materialize(ident, view, self.subscriptions.data, self._inventory())
        if not view["profiles"]:
            name = t("默认", "Default")
            view["profiles"][name] = {}
        if view["selected"] not in view["profiles"]:
            view["selected"] = next(iter(view["profiles"]))
        changed = self._view() != view or self.subscriptions.data != subs
        self._project(view, subs)
        if changed:
            self.app.refresh()
        self.last_input = None
        held = len(self.model.held_conflicts(ident))
        self.notice = t("云端配置已读取。", "Cloud configuration received.")
        if held:
            self.notice += t(f" 有 {held} 项冲突待处理。", f" {held} conflicts need review.")
        if self.pending:
            self.notice += t(f" {len(self.pending)} 个配方引用待取得。", f" {len(self.pending)} package references are pending.")

    def _pulled(self, ident, document, first):
        try:
            if not self._current(ident):
                return
            # Capture edits made during the read before applying the server view.
            self.capture()
            with self._projection():
                self.model.merge(ident, document)
                self.model.data.get("first_pull", {}).pop(ident, None)
                self._materialize(ident, remove_placeholder=first)
            self.capture()
            self._request_missing(ident)
            self._send(ident)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            self._failed(str(exc))
        finally:
            if not self._current(ident):
                self.busy = False

    def _send(self, ident):
        changes = self.model.batch(ident)
        if not changes["changes"]:
            self.busy = False
            return

        def work():
            try:
                return False, self.app.accounts.post_config(changes, ident)
            except AccountError as exc:
                if exc.status == 409 and "conflicts" in exc.details:
                    return True, exc.details
                raise

        self.app.later(work, lambda result: self._posted(ident, result), self._failed)

    def _posted(self, ident, result):
        self.busy = False
        if not self._current(ident):
            return
        try:
            self.capture()
            conflict, document = result
            with self._projection():
                if conflict:
                    self.model.conflict(ident, document)
                else:
                    self.model.accept(ident, document)
                self._materialize(ident)
            # Re-read after a rejected batch; do not replay it.
            self.next_check = time.monotonic() + (3 if conflict else 8)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            self._failed(str(exc))

    def resolve(self, key, keep_local):
        account = self.app.accounts.account
        if not account or self.busy:
            raise ValueError(t("同步正在运行或尚未登录。", "Sync is busy or you are signed out."))
        ident = account["account_id"]
        self.capture()
        with self._projection():
            self.model.resolve_conflict(ident, key, keep_local=keep_local)
            self._materialize(ident)
        self.next_check = 0

    def _request_missing(self, ident):
        subs = self.subscriptions
        if not subs.data["auto_update"] or self.package_checks:
            return
        wanted = []
        desired = [*self.pending, *({"id": key, "version": item.get("version"), "sha256": item.get("sha256")}
                                    for key, item in subs.mods.items())]
        for row in desired:
            mod, number, sha = row["id"], row["version"], row["sha256"]
            intent = subs.mods.get(mod)
            if not number or (mod, number) in self.store.packages or not intent or not intent["auto_update"]:
                continue
            if not (intent.get("subscribed") or intent["direct"] or intent["required_by"]):
                continue
            ref = (mod, number, sha)
            if ref not in wanted:
                wanted.append(ref)
            if len(wanted) >= 8:
                break

        def fetch(ref):
            mod, number, sha = ref
            route = "/ce2/v1/shop/packages?" + urlencode({"id": mod, "version": number, "limit": 1})
            rows = self.app.service.json(route, limit=1024 * 1024).get("packages", [])
            return next((row for row in rows if row["id"] == mod and row["version"] == number
                         and (not sha or row["sha256"] == sha)), None)

        def completed(ref, installed=False):
            self.package_checks.discard(ref)
            if installed and self._current(ident):
                self.next_check = 0

        def found(ref, row):
            current = self.subscriptions.mods.get(ref[0])
            matching = any((item["id"], item["version"], item["sha256"]) == ref for item in self.pending)
            matching = matching or bool(current and (ref[0], current.get("version"), current.get("sha256")) == ref)
            if not row or not matching or not self._current(ident) or not current or not self.subscriptions.enabled(ref[0]):
                completed(ref)
                return
            self.app.download_mod(row, lambda: completed(ref, True), lambda _: completed(ref))

        for ref in wanted:
            self.package_checks.add(ref)
            self.app.later(lambda ref=ref: fetch(ref), lambda row, ref=ref: found(ref, row),
                           lambda _, ref=ref: completed(ref))

    def _failed(self, _message):
        self.busy = False
        self.next_check = time.monotonic() + 45
        self.notice = t("暂时无法同步；本机修改已保留。", "Sync unavailable; local edits are retained.")
        self.app.update_account_button()
