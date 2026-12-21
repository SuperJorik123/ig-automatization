"""shared/sides.py — the Right Wing / Left Wing split. Offline, no files
except tmp_path."""

import json
import os

import pytest

from shared import credentials, sides


# ---- env split ------------------------------------------------------------- #

def test_is_side_key():
    for key in ("BRAND_WSWIRE_TG", "TWITTER_X_ACCESS_TOKEN", "IG_GRAPH_A_USER_ID",
                "TELEGRAM_CHAT_ID", "BRANDS", "TG_DATA_DIR", "NEWS_BOT_TOKEN",
                "TELEGRAM_BOT_TOKEN"):
        assert sides.is_side_key(key), key
    for key in ("BRAND_RENDER_BATCH", "BRAND_CRF", "OPENROUTER_API_KEY",
                "APIFY_TOKEN", "TELEGRAM_API_ID", "SIDES"):
        assert not sides.is_side_key(key), key


def test_split_env_keeps_order():
    shared, side = sides.split_env({"OPENROUTER_API_KEY": "k", "BRANDS": "a:en",
                                    "BRAND_RENDER_BATCH": "4", "BRAND_A_TG": "@a"})
    assert list(shared) == ["OPENROUTER_API_KEY", "BRAND_RENDER_BATCH"]
    assert list(side) == ["BRANDS", "BRAND_A_TG"]


def test_shared_violations():
    assert sides.shared_violations({"APIFY_TOKEN": "x", "TELEGRAM_CHAT_ID": "1"}) \
        == ["TELEGRAM_CHAT_ID"]


def test_parse_sides():
    got = sides.parse_sides("right=.env.right:credentials/brands, "
                            "left=.env.left:credentials/brands_left")
    assert got == {"right": (".env.right", "credentials/brands"),
                   "left": (".env.left", "credentials/brands_left")}
    assert sides.parse_sides("") == {}
    with pytest.raises(ValueError):
        sides.parse_sides("right=.env.right")
    with pytest.raises(ValueError):
        sides.parse_sides("a=x:y,a=z:w")


def test_split_cli_writes_two_files(tmp_path):
    src = tmp_path / ".env"
    src.write_text("OPENROUTER_API_KEY=k\nBRANDS=a:en\nTELEGRAM_CHAT_ID=-100\n"
                   "BRAND_RENDER_BATCH=4\n", encoding="utf-8")
    shared_out, side_out = tmp_path / ".env.shared", tmp_path / ".env.right"
    shared, side = sides.split_file(str(src), str(shared_out), str(side_out),
                                    "right")
    assert "OPENROUTER_API_KEY" in shared and "SIDES" in shared
    assert set(side) == {"BRANDS", "TELEGRAM_CHAT_ID", "BOT_SIDE"}
    from dotenv import dotenv_values
    assert dotenv_values(side_out)["BOT_SIDE"] == "right"
    assert dotenv_values(shared_out)["BRAND_RENDER_BATCH"] == "4"
    with pytest.raises(FileExistsError):
        sides.split_file(str(src), str(shared_out), str(side_out), "right")
    sides.split_file(str(src), str(shared_out), str(side_out), "right", force=True)


# ---- credentials dir per process ------------------------------------------ #

def test_default_dir_follows_env(monkeypatch):
    monkeypatch.delenv("CREDENTIALS_DIR", raising=False)
    assert credentials.default_dir() == credentials.ACCOUNTS_DIR
    monkeypatch.setenv("CREDENTIALS_DIR", "credentials/brands_left")
    assert credentials.default_dir() == os.path.join(
        credentials.ROOT_DIR, "credentials/brands_left")


def test_token_refresh_writes_only_own_side(tmp_path, monkeypatch):
    left = tmp_path / "brands_left"
    left.mkdir()
    (left / "pbn.json").write_text(json.dumps(
        {"instagram": {"account": "pbn", "user_id": "1", "access_token": "old"}}),
        encoding="utf-8")
    monkeypatch.setenv("CREDENTIALS_DIR", str(left))
    assert credentials.update_instagram_token("pbn", "new", "2026-12-21")
    doc = json.loads((left / "pbn.json").read_text(encoding="utf-8"))
    assert doc["instagram"]["access_token"] == "new"
    # a right-side account is not in the left dir: no write anywhere
    assert not credentials.update_instagram_token("wswire", "x", "2026-12-21")


# ---- cross-side guards ----------------------------------------------------- #

SIDES = {"right": (".env.right", "cr"), "left": (".env.left", "cl")}


def _check(envs, brands, me="left"):
    def load_env(path):
        return envs[os.path.basename(path)]

    def load_brands(path):
        return brands[os.path.basename(path)]
    return sides.cross_check(me, SIDES, load_env, load_brands, root="/repo")


def _base():
    envs = {".env.right": {"TELEGRAM_CHAT_ID": "-1", "NEWS_BOT_TOKEN": "r",
                           "TG_DESTINATIONS": "@WsWire:en", "BRANDS": "wswire:en"},
            ".env.left": {"TELEGRAM_CHAT_ID": "-2", "NEWS_BOT_TOKEN": "l",
                          "TG_DATA_DIR": "modules/telegram/data_left"}}
    brands = {"cr": {"wswire": {"telegram": {"channel": "@WsWire"},
                                "facebook": {"page_id": "111"}}},
              "cl": {"probreakingnews": {"facebook": {"page_id": "222"},
                                         "youtube": {"channel": "pbn"}}}}
    return envs, brands


def test_clean_sides_pass():
    assert _check(*_base()) == []
    assert _check(*_base(), me="right") == []


def test_same_brand_both_sides():
    envs, brands = _base()
    brands["cl"]["wswire"] = {}
    assert any("name:wswire" in p for p in _check(envs, brands))


def test_same_fb_page_different_names():
    envs, brands = _base()
    brands["cl"]["probreakingnews"]["facebook"]["page_id"] = "111"
    assert any("fb:111" in p for p in _check(envs, brands))


def test_destination_owned_by_other_side():
    envs, brands = _base()
    envs[".env.left"]["TG_DESTINATIONS"] = "@WsWire:en"
    assert any("TG_DESTINATIONS" in p and "wswire" in p
               for p in _check(envs, brands))


def test_stray_brands_line():
    envs, brands = _base()
    envs[".env.left"]["BRANDS"] = "probreakingnews:en,wswire:en"
    probs = _check(envs, brands)
    assert len(probs) == 1 and "wswire" in probs[0]


def test_default_data_dir_shared():
    envs, brands = _base()
    envs[".env.left"].pop("TG_DATA_DIR")
    envs[".env.right"]["TG_DATA_DIR"] = "modules/telegram/data"
    assert any("TG_DATA_DIR" in p for p in _check(envs, brands))


def test_same_chat_id():
    envs, brands = _base()
    envs[".env.left"]["TELEGRAM_CHAT_ID"] = "-1"
    assert any("TELEGRAM_CHAT_ID" in p for p in _check(envs, brands))


def test_unknown_me():
    assert "not one of SIDES" in _check(*_base(), me="centre")[0]


def test_same_token_through_fallback():
    envs, brands = _base()
    envs[".env.right"].pop("NEWS_BOT_TOKEN")
    envs[".env.right"]["TELEGRAM_BOT_TOKEN"] = "l"
    assert any("NEWS_BOT_TOKEN" in p for p in _check(envs, brands))


def test_applies():
    sd = {"right": (".env.right", "c"), "left": (".env.left", "d")}
    root = sides.ROOT_DIR
    assert not sides.applies("", os.path.join(root, ".env"), sd)
    assert sides.applies("", os.path.join(root, ".env.left"), sd)
    assert sides.applies("left", os.path.join(root, ".env"), sd)
    assert not sides.applies("left", os.path.join(root, ".env.left"), {})


def test_ig_refresh_writes_the_loaded_env_file():
    from shared import config
    from modules.instagram import graph
    assert graph.ENV_PATH == config.ENV_FILE
