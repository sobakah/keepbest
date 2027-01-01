"""The page and the terminal in other languages: the catalogues, which language is chosen, and what stays English."""
from __future__ import annotations

import importlib.util
import json
import re
import threading

import pytest
import test_server

from keepbest import cli, config, desktop, i18n, web

from conftest import REPO, asked, summary
from test_server import _net, _start

share, proxied = test_server.share, test_server.proxied   # its fixtures


def _tool():
    spec = importlib.util.spec_from_file_location("translations", REPO / "tools" / "translations.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _page(srv, language="", **kwargs) -> tuple[str, dict, str]:
    """The page as a browser with *language* gets it: its language, its catalogue, the HTML."""
    page = _net(srv, "GET", "/", headers={"Accept-Language": language}, **kwargs)[1].decode()
    assert "{{" not in page and "@catalogue@" not in page and "@language@" not in page
    data = json.loads(re.search(r'<script[^>]*id="catalogue"[^>]*>(.*?)</script>', page, re.S).group(1))
    assert re.search(r'<html lang="([^"]+)"', page).group(1) == data["language"]
    return data["language"], data["messages"], page


def test_every_text_is_translated():
    """tools/translations.py puts new and changed texts into translations/*.po."""
    assert _tool().problems() == []


def test_the_language_follows_the_setting_then_the_system(monkeypatch):
    for variables, wanted in (
        ({"LANG": "de_DE.UTF-8"}, ["de_DE"]),
        ({"LANG": "en_GB.UTF-8", "LC_MESSAGES": "de_AT.UTF-8"}, ["de_AT"]),
        ({"LANG": "de_DE.UTF-8", "LC_ALL": "C"}, []),
        ({"LANG": "fr_FR.UTF-8", "LANGUAGE": "fr:de"}, ["fr", "de", "fr_FR"]),
    ):
        for name in ("LANG", "LC_ALL", "LC_MESSAGES", "LANGUAGE"):
            monkeypatch.setenv(name, variables.get(name, ""))
        assert i18n.environment() == wanted, variables
    assert i18n.choose("system", ["de_AT"]) == "de"
    assert i18n.choose("en", ["de_DE"]) == "en"
    assert i18n.choose("system", ["fr_FR"]) == "en"            # no French catalogue
    assert i18n.choose("system", ["en_GB"], ["de"]) == "en"    # the first wish comes first


def test_a_thread_keeps_the_language_it_was_started_for():
    i18n.use("de")
    seen = []
    for target in (i18n.bound(lambda: seen.append(i18n.language())), lambda: seen.append(i18n.language())):
        thread = threading.Thread(target=target)
        thread.start()
        thread.join()
    assert seen == ["de", "en"]


def test_an_unknown_language_in_the_config_file_is_reported(config_file):
    config_file({"language": "klingon"})
    merged, warnings = config.load_config(config_file.path)
    assert merged["language"] == "system" and any("language" in w and "klingon" in w for w in warnings)


def test_a_servers_page_has_its_readers_language(proxied, monkeypatch):
    assert _page(proxied)[:2] == ("en", {})
    monkeypatch.setenv("LANG", "en_GB.UTF-8")                  # says nothing about who reads the page
    language, messages, page = _page(proxied, "de-DE,en;q=0.5")
    assert language == "de" and messages["Settings"] == ["Einstellungen"]
    assert _page(proxied, "fr")[0] == "en"
    error = _net(proxied, "POST", "/api/answer", {"id": 99, "value": ""}, headers={"Accept-Language": "de"})
    english = _net(proxied, "POST", "/api/answer", {"id": 99, "value": ""})
    assert error[0].status == english[0].status >= 400
    assert json.loads(error[1])["error"] != json.loads(english[1])["error"]


def test_the_first_visit_decides_a_servers_language(proxied):
    """The flow's texts are made once for every page, so a page in another language would mix two."""
    _net(proxied, "GET", "/api/state", headers={"Accept-Language": "de"})
    assert proxied.visited.is_set() and i18n.language() == "de"     # the flow's thread has the default
    assert _page(proxied, "en")[0] == "de"


def test_the_setting_wins_over_the_browser(proxied):
    proxied.language = "en"
    assert _page(proxied, "de")[0] == "en"


def test_on_this_computer_the_systems_language_comes_first(monkeypatch):
    srv = web._Server(web.WebFront(echo=False), "secret")
    try:
        handler = type("Request", (), {"server": srv, "headers": {"Accept-Language": "de"}})
        assert web._Handler._language(handler) == "de"             # the system says nothing (Windows)
        monkeypatch.setenv("LANG", "en_GB.UTF-8")
        assert web._Handler._language(handler) == "en"
    finally:
        srv.server_close()


def test_the_login_page_is_translated_before_the_login(share):
    srv = _start(share, proxy_key="", password="pw")
    try:
        language, messages, page = _page(srv, "de", key="")
        assert language == "de" and messages and "login.js" in page
        assert _net(srv, "GET", "/static/i18n.js", key="")[0].status == 200
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.fixture
def german(monkeypatch):
    monkeypatch.setenv("LANG", "de_DE.UTF-8")


def test_a_run_in_german(library, run_cli, config_file, german, tmp_path):
    library.photo("a.png", 1)
    library.variant("a.png", "a small.jpg", quality=90)
    library.photo("b.png", 2)
    (library.path / "b copy.png").write_bytes((library.path / "b.png").read_bytes())
    log = tmp_path / "actions.log"
    config_file({"confirm": "always", "log_file": str(log)})
    result = run_cli(library.path, keys=["", "", "", "q"])
    assert result.returncode == 0 and not result.typos, result.stdout + result.stderr
    # The first line is read by programs (run_cli too): the same in every language.
    assert result.stdout.startswith("keepbest is running at http://")
    assert "Zusammenfassung" in result.stdout and "Summary" not in result.stdout
    [start] = asked(result, "StartScreen")
    assert {"Vergleich", "Bildbetrachter"} <= {row.get("label") for row in start["rows"]}
    decision = asked(result, "DecisionScreen")[0]
    assert "Entscheiden" in [heading for heading, _ in decision["menu"]]
    # The steps in the page's header don't depend on the words.
    assert {e.get("step") for e in result.events if e["kind"] == "banner"} >= {"1", "3"}
    assert len(list(library.path.iterdir())) == 2
    assert "exact copy" in log.read_text(encoding="utf-8") and "identisch" not in log.read_text(encoding="utf-8")


def test_the_setting_chooses_english_on_a_german_system(library, run_cli, config_file, german):
    library.photo("a.png", 1)
    config_file({"language": "en"})
    result = run_cli(library.path, "--auto", "--dry-run")
    assert result.returncode == 0 and "Summary" in result.stdout and summary(result)["scanned"] == 1


def test_the_dbus_service_answers_in_english(german, monkeypatch, config_file):
    from keepbest import dbus_service
    monkeypatch.setattr(dbus_service, "serve", lambda: seen.append(i18n.language()) or 0)
    seen = []
    assert cli.main(["--dbus"]) == 0 and seen == ["en"]


def test_the_app_menu_entry_has_every_language(tmp_path):
    entry = desktop.entry_text(["keepbest"], tmp_path / "icon.svg").splitlines()
    for key in ("GenericName", "Comment", "Keywords"):
        assert any(line.startswith(f"{key}=") for line in entry) and any(line.startswith(f"{key}[de]=") for line in entry)
    assert next(line for line in entry if line.startswith("Keywords[de]=")).endswith(";")


def test_a_long_label_keeps_its_space_before_the_file_name(library, run_cli):
    library.photo("a.png", 1)
    library.copy_of("a.png", "a (1).png")
    result = run_cli(library.path, "--auto", env={"LANG": "de_DE.UTF-8", "LC_ALL": ""})
    assert re.search(r"✗ In Papierkorb +a \(1\)\.png", result.stdout), result.stdout
    assert re.search(r"✓ Behalten +a\.png", result.stdout)


def test_the_comparison_names_what_another_program_translates_differently(tmp_path, monkeypatch, capsys):
    """keepbest's own name and a {name} for it are the same; a note "Differs:" allows a difference."""
    tool = _tool()
    head = 'msgid ""\nmsgstr ""\n"Plural-Forms: nplurals=2; plural=(n != 1);\\n"\n\n'
    texts = {"keepbest": 'msgid "Close {name}"\nmsgstr "{name} schließen"\n\nmsgid "Stop"\nmsgstr "Anhalten"\n',
             "lyrembed": 'msgid "Close lyrembed"\nmsgstr "lyrembed schließen"\n\nmsgid "Stop"\nmsgstr "Abbrechen"\n'}
    for name, text in texts.items():
        checkout = "a worktree" if name == "keepbest" else name
        (tmp_path / checkout / name / "translations").mkdir(parents=True)
        (tmp_path / checkout / name / "translations" / "de.po").write_text(head + text, encoding="utf-8")
    package = tmp_path / "a worktree" / "keepbest"
    monkeypatch.setattr(tool, "ROOT", package.parent)
    monkeypatch.setattr(tool, "PACKAGE", package)
    monkeypatch.setattr(tool.i18n, "FOLDER", package / "translations")
    assert tool.differences() == ["de.po: “Stop”\n  keepbest: Anhalten\n  lyrembed: Abbrechen"]
    assert "media-optimizer: no de.po" in capsys.readouterr().out
    path = package / "translations" / "de.po"
    path.write_text(path.read_text("utf-8").replace('msgid "Stop"', '# Differs: on purpose.\nmsgid "Stop"'), "utf-8")
    assert tool.differences() == []
