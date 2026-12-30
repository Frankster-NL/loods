"""Dutch and English must both be complete."""

import json
import re
import subprocess
from pathlib import Path

from loods import i18n
from loods.model import Mode
from loods.mqtt import discovery

ROOT = Path(__file__).parents[1] / "loods/loods"


def reasons_in_code():
    text = "".join((ROOT / f).read_text() for f in ("controller.py", "engine.py"))
    known = set(i18n.REASONS["en"])
    return known, set(re.findall(r'"([a-z]+(?:_[a-z]+)*)"', text)) & known


def page():
    """The page's own dictionary, read by a real JavaScript engine."""
    src = (ROOT / "static/index.html").read_text()
    body = src[src.index("const T={") : src.index("let lang='en'")]
    js = body + """
    const keys=(o,p='')=>Object.entries(o).flatMap(([k,v])=>v&&typeof v=='object'&&!Array.isArray(v)?keys(v,p+k+'.'):[p+k]);
    console.log(JSON.stringify({nl:keys(T.nl),en:keys(T.en)}))"""
    return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)


def test_both_languages_have_the_same_texts():
    for table in (i18n.MODES, i18n.ENTITIES, i18n.REASONS):
        assert set(table["nl"]) == set(table["en"])
        assert all(table["nl"].values()) and all(table["en"].values())
    assert len(i18n.CSV["nl"]) == len(i18n.CSV["en"])
    assert set(i18n.MODES["nl"]) == {m.value for m in Mode}


def test_page_is_complete_in_both_languages():
    p = page()
    assert sorted(p["nl"]) == sorted(p["en"])
    have = {k[2:] for k in p["nl"] if k.startswith("R.")}
    known, used = reasons_in_code()
    assert known == have and used <= have


def test_entity_ids_do_not_depend_on_language():
    ids = [{k: v["default_entity_id"] for k, v in discovery(x)["cmps"].items()} for x in i18n.LANGS]
    assert ids[0] == ids[1]


def test_language_choice():
    assert i18n.pick("", {"language": "en-GB", "country": "NL"}) == "nl"
    assert i18n.pick("", {"language": "nl"}) == "nl"
    assert i18n.pick("", {"language": "de", "country": "DE"}) == "en"
    assert i18n.pick("en", {"language": "nl"}) == "en"
    assert i18n.pick("", {}, "Europe/Amsterdam") == "nl"
    assert i18n.mode_code("Zon plus minimum") == i18n.mode_code("Sun plus minimum") == "solar_min"
    assert i18n.number(12.5, "nl") == "12,50"
