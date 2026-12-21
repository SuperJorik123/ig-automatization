"""shared/sides.py — two news bots, two sides, nothing shared by accident.

Right Wing and Left Wing are two full news bots run from one checkout. Each
reads its own side file (`.env.right` / `.env.left`, named by ENV_FILE) over
one `.env.shared` (the keys both use: OpenRouter, Apify, SMTP, MTProto api
id/hash…), and its own credentials directory (CREDENTIALS_DIR). The point of
the split is that a left account never gets a right clip, so this module holds
the rules that keep them apart:

  * `is_side_key` — what may never sit in `.env.shared` (brand lines,
    destinations, bot token, chat id, data dir…). config.py refuses to start on
    one.
  * `cross_check` — run by a full news bot at startup when `SIDES` is set: no
    brand name or account handle on two sides, no destination owned by the
    other side, no stray BRANDS line, no shared data dir / chat / token.
  * `split_env` + the `--split` CLI — turn today's single `.env` into
    `.env.shared` + `.env.right`.

The sides are declared once, in `.env.shared`:

    SIDES=right=.env.right:credentials/brands,left=.env.left:credentials/brands_left

and each side file names itself: `BOT_SIDE=right`. Pure apart from the CLI.

    py shared/sides.py --split .env [--force]
"""

import os
import sys

# shared/sides.py -> shared/ -> <repo root>
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# BRAND_-prefixed settings that tune the renderer for everyone — not a brand.
RENDER_KNOBS = frozenset({"BRAND_RENDER_BATCH", "BRAND_PRESET", "BRAND_CRF",
                          "BRAND_SHARPEN"})

# One side's own settings: never in .env.shared.
SIDE_KEYS = frozenset({
    "BRANDS", "IG_GRAPH_ACCOUNTS", "TG_DESTINATIONS", "YT_DESTINATIONS",
    "TW_DESTINATIONS", "NEWS_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TG_DATA_DIR",
    # NEWS_BOT_TOKEN falls back to it (config.py): in .env.shared it would
    # hand Right Wing's bot token to a side that left its own blank.
    "TELEGRAM_BOT_TOKEN",
    "CREDENTIALS_DIR", "BUNDLE_ACCOUNTS", "PLAN_DEFAULT_GROUPS", "BOT_TAG",
    "BOT_SIDE", "BOT_MODE", "HEALTHCHECK_URL_NEWSBOT",
})

DEFAULT_DATA_DIR = os.path.join("modules", "telegram", "data")
DEFAULT_CREDENTIALS_DIR = os.path.join("credentials", "brands")


def is_side_key(key: str) -> bool:
    key = key.strip().upper()
    if key in SIDE_KEYS:
        return True
    if key.startswith(("TWITTER_", "IG_GRAPH_")):
        return True
    return key.startswith("BRAND_") and key not in RENDER_KNOBS


def split_env(values: dict) -> tuple:
    """{key: value} -> (shared, side), insertion order kept."""
    shared, side = {}, {}
    for k, v in values.items():
        (side if is_side_key(k) else shared)[k] = v
    return shared, side


def shared_violations(values: dict) -> list:
    return sorted(k for k in values if is_side_key(k))


def parse_sides(text: str) -> dict:
    """`right=.env.right:credentials/brands,left=…` -> {name: (env, creds)}."""
    out = {}
    for entry in (text or "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        name, _, rest = entry.partition("=")
        env_file, _, creds = rest.partition(":")
        name, env_file, creds = name.strip(), env_file.strip(), creds.strip()
        if not (name and env_file and creds):
            raise ValueError(f"SIDES entry {entry!r}: expected "
                             f"name=envfile:credentialsdir")
        if name in out:
            raise ValueError(f"SIDES names {name!r} twice")
        out[name] = (env_file, creds)
    return out


def _norm(value) -> str:
    return str(value or "").strip().lstrip("@").lower()


def handles(name: str, doc: dict) -> set:
    """Every account identity a brand document claims, as `kind:value`."""
    out = {f"name:{_norm(name)}"}

    def add(kind, value):
        if _norm(value):
            out.add(f"{kind}:{_norm(value)}")

    tg = doc.get("telegram") or {}
    add("tg", tg.get("channel"))
    yt = doc.get("youtube") or {}
    add("yt", yt.get("channel"))
    add("yth", yt.get("handle"))
    tw = doc.get("twitter") or {}
    if tw:
        add("tw", tw.get("account") or name)
    ig = doc.get("instagram") or {}
    if ig:
        add("ig", ig.get("user_id"))
        add("iga", ig.get("account") or name)
    fb = doc.get("facebook") or {}
    add("fb", fb.get("page_id"))
    return out


def _dest_handles(env: dict) -> list:
    """(kind, handle, var) for each entry of the destination lists."""
    out = []
    for var, kind in (("TG_DESTINATIONS", "tg"), ("YT_DESTINATIONS", "yt"),
                      ("TW_DESTINATIONS", "tw")):
        for entry in (env.get(var) or "").split(","):
            handle = entry.strip().split(":")[0]
            if _norm(handle):
                out.append((kind, _norm(handle), var))
    return out


def _resolve(root: str, path: str, default: str) -> str:
    path = (path or "").strip() or default
    if not os.path.isabs(path):
        path = os.path.join(root, path)
    return os.path.normcase(os.path.normpath(path))


def applies(me: str, env_file: str, sides: dict, root: str = ROOT_DIR) -> bool:
    """Whether this process is one of the sides: it names itself (BOT_SIDE) or
    was started on one of SIDES' env files. A plain .env next to a
    .env.shared is the old single-side setup and is not checked; a .env.left
    that forgot BOT_SIDE IS checked (and refused, naming the missing side)."""
    if not sides:
        return False
    if me:
        return True
    target = os.path.normcase(os.path.normpath(env_file))
    return any(_resolve(root, env, env) == target for env, _ in sides.values())


def cross_check(me: str, sides: dict, load_env, load_brands,
                root: str = ROOT_DIR) -> list:
    """Problems that must stop a bot from starting, one line each. `sides` is
    parse_sides' dict; `load_env(path) -> {key: value}` and
    `load_brands(dir) -> {name: doc}` are injected so tests need no files.
    Another side's files are read only to compare — nothing goes into the
    environment."""
    if me not in sides:
        return [f"BOT_SIDE={me!r} is not one of SIDES ({', '.join(sides)})"]
    problems = []
    envs, brands, owner = {}, {}, {}
    for side, (env_file, creds) in sides.items():
        envs[side] = load_env(_resolve(root, env_file, env_file))
        brands[side] = load_brands(_resolve(root, creds, creds))
        for name, doc in brands[side].items():
            for h in handles(name, doc):
                if h in owner and owner[h][0] != side:
                    problems.append(
                        f"{h} is on both sides: {owner[h][0]} ({owner[h][1]}) "
                        f"and {side} ({name})")
                owner.setdefault(h, (side, name))

    for kind, handle, var in _dest_handles(envs[me]):
        who = owner.get(f"{kind}:{handle}")
        if who and who[0] != me:
            problems.append(f"{var} of {me} names {handle}, which belongs to "
                            f"{who[0]} ({who[1]})")

    mine = {n.lower() for n in brands[me]}
    for entry in (envs[me].get("BRANDS") or "").split(","):
        name = entry.strip().split(":")[0].strip()
        if name and name.lower() not in mine:
            problems.append(f"BRANDS in {me}'s env names {name}, which has no "
                            f"file in {sides[me][1]}")

    for key, resolve in (
            ("TG_DATA_DIR", lambda v: _resolve(root, v, DEFAULT_DATA_DIR)),
            ("TELEGRAM_CHAT_ID", lambda v: (v or "").strip()),
            ("NEWS_BOT_TOKEN", lambda v: (v or "").strip())):
        seen = {}
        for side in sides:
            raw = envs[side].get(key)
            if key == "NEWS_BOT_TOKEN" and not (raw or "").strip():
                raw = envs[side].get("TELEGRAM_BOT_TOKEN")  # config's fallback
            value = resolve(raw)
            if not value:
                continue
            if value in seen:
                problems.append(f"{key} is the same for {seen[value]} and "
                                f"{side}")
            seen.setdefault(value, side)
    return problems


# --------------------------------------------------------------------------- #
# CLI                                                                          #
# --------------------------------------------------------------------------- #

def _write_env(path: str, values: dict) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for k, v in values.items():
            v = "" if v is None else v
            needs_quotes = any(c in v for c in " #'\"") or v != v.strip()
            fh.write(f'{k}="{v}"\n' if needs_quotes and '"' not in v
                     else f"{k}={v}\n")


def split_file(source: str, shared_out: str, side_out: str, side: str,
               force: bool = False) -> tuple:
    """Write `source` as shared_out + side_out. Returns (shared keys, side
    keys). Refuses to overwrite unless force. Adds BOT_SIDE to the side file
    and a SIDES line to the shared one when they're missing."""
    from dotenv import dotenv_values
    for path in (shared_out, side_out):
        if os.path.exists(path) and not force:
            raise FileExistsError(f"{path} exists — pass --force to overwrite")
    values = dict(dotenv_values(source))
    shared, side_vals = split_env(values)
    side_vals.setdefault("BOT_SIDE", side)
    shared.setdefault(
        "SIDES", "right=.env.right:credentials/brands,"
                 "left=.env.left:credentials/brands_left")
    _write_env(shared_out, shared)
    _write_env(side_out, side_vals)
    return list(shared), list(side_vals)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) >= 2 and argv[0] == "--split":
        src = argv[1]
        if not os.path.isabs(src):
            src = os.path.join(ROOT_DIR, src)
        try:
            shared, side = split_file(
                src, os.path.join(ROOT_DIR, ".env.shared"),
                os.path.join(ROOT_DIR, ".env.right"), "right",
                force="--force" in argv)
        except FileExistsError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f".env.shared: {len(shared)} key(s): {', '.join(shared)}")
        print(f".env.right:  {len(side)} key(s): {', '.join(side)}")
        print("The source file is left untouched.")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
