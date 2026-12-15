"""The deploy files read the way the programs that run them read them, for test_server_docs.py and
test_deploy_route.py: deploy/cake.service as systemd reads it, the Dockerfile as Docker does, docker-compose.yml as a
YAML document, and deploy/Caddyfile and deploy/compose.caddyfile as Caddy's lexer splits them. Neither systemd,
Docker, Compose nor Caddy is needed.

    caddyfile_directives(path) -> the Caddyfile as a list of Directive(tokens, block): a line's tokens split on white
        space (a token that starts with # comments out the rest of the line); a line that ends in { opens the block of
        its directive, a line holding only } closes it. Quotes, heredocs and snippets are not read: neither file has
        any.
    directives(found, *head) -> the directives of a list whose tokens start with head.
    caddyfile() -> the parts SERVER.md describes, read from those directives.
    agentcake_proxies(site) -> {"cloudflare": ..., "others": ...}: the reverse_proxy of each of the two ways AgentCake's
        site passes a request on.
    server_settings() -> {setting: value}: what the home page's "On a server" tab tells the server to set
        (data/api.en.json setup_server.settings).
    minimum_caddies(text) -> {(major, minor, patch)}: each "Caddy X.Y.Z or newer" a text says, or "Caddy X.Y or
        newer" (patch 0), as SERVER.md once wrote it.
"""
import configparser
import itertools
import json
import os
import re
from collections import namedtuple

from cake_server import ROOT, read

UNIT_FILE = os.path.join(ROOT, "deploy", "cake.service")
DOCKERFILE = os.path.join(ROOT, "Dockerfile")
DOCKERIGNORE = os.path.join(ROOT, ".dockerignore")
COMPOSE_FILE = os.path.join(ROOT, "docker-compose.yml")
CADDYFILE = os.path.join(ROOT, "deploy", "Caddyfile")  # AgentCake's sites: Compose's Caddy and the owner's import it
COMPOSE_CADDYFILE = os.path.join(ROOT, "deploy", "compose.caddyfile")  # Compose's Caddy: its global options, the import
API_WORDS = os.path.join(ROOT, "agentcake", "data", "api.en.json")
YAML_KEY = re.compile(r"^([\w.-]+|\"[^\"]*\"|'[^']*'):(?:\s+(.*))?$")
COMMENT = re.compile(r"(^|\s)#.*")  # a comment of YAML and of the Caddyfile: a # at the start or after a space
MINIMUM_CADDY = re.compile(r"\bCaddy (\d+)\.(\d+)(?:\.(\d+))? or newer")


def unit_file():
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str  # systemd keys are case-sensitive
    parser.read(UNIT_FILE, encoding="utf-8")
    return parser


def unit_data_folder():
    """The CAKE_HOME the unit file gives the service."""
    return unit_file()["Service"]["Environment"].partition("CAKE_HOME=")[2].split()[0]


def dockerfile_instructions():
    """The Dockerfile as (INSTRUCTION, arguments): comment lines dropped and continuation lines joined, the way Docker
    reads the file."""
    kept = "\n".join(line for line in read(DOCKERFILE).splitlines() if not line.lstrip().startswith("#"))
    return [(line.strip().partition(" ")[0].upper(), line.strip().partition(" ")[2].strip())
            for line in re.sub(r"\\\n", " ", kept).splitlines() if line.strip()]


def final_stage():
    """The base image and the instructions of the Dockerfile's last stage, with ${ARG} defaults filled in."""
    args, stage, base = {}, [], None
    for instruction, rest in dockerfile_instructions():
        rest = re.sub(r"\$\{(\w+)\}", lambda m: args.get(m.group(1), m.group(0)), rest)
        if instruction == "ARG" and "=" in rest:
            name, _, default = rest.partition("=")
            args[name.strip()] = default.strip()
        elif instruction == "FROM":
            stage, base = [], rest.split()[0]
        stage.append((instruction, rest))
    return base, stage


def instruction_values(stage, name):
    return [rest for instruction, rest in stage if instruction == name]


def yaml_document(text):
    """A YAML file of block mappings and lists, the form docker-compose.yml takes, as dicts, lists and strings. Flow
    collections ([…], {…}) stay strings; anchors and multi-line strings are not read."""
    lines = []
    for raw in text.splitlines():
        line = COMMENT.sub("", raw).rstrip()
        if line.strip() not in ("", "---"):
            lines.append((len(line) - len(line.lstrip()), line.strip()))
    return _yaml_block(lines, 0)[0]


def _yaml_scalar(text):
    text = text.strip()
    return text[1:-1] if len(text) > 1 and text[0] == text[-1] and text[0] in "'\"" else text


def _yaml_block(lines, i):
    """(the mapping or list that starts at lines[i], the index after it)."""
    indent, first = lines[i]
    if first == "-" or first.startswith("- "):
        items = []
        while i < len(lines) and lines[i][0] == indent and (lines[i][1] == "-" or lines[i][1].startswith("- ")):
            rest = lines[i][1][1:].strip()
            if YAML_KEY.match(rest):  # a mapping in the list: read as if it began on a line of its own
                lines[i] = (indent + 2, rest)
                item, i = _yaml_block(lines, i)
            elif rest:
                item, i = _yaml_scalar(rest), i + 1
            else:
                item, i = _yaml_block(lines, i + 1)
            items.append(item)
        return items, i
    mapping = {}
    while i < len(lines) and lines[i][0] == indent:
        key, value = YAML_KEY.match(lines[i][1]).groups()
        nested = i + 1 < len(lines) and (lines[i + 1][0] > indent or lines[i + 1][1].startswith("-"))
        if value:
            mapping[_yaml_scalar(key)], i = _yaml_scalar(value), i + 1
        elif nested:
            mapping[_yaml_scalar(key)], i = _yaml_block(lines, i + 1)
        else:
            mapping[_yaml_scalar(key)], i = None, i + 1
    return mapping, i


def compose_file():
    return yaml_document(read(COMPOSE_FILE))


def mounts(service):
    """{where in the container: what is mounted there} of a Compose service's volumes, in the short form
    (source:target[:mode]) or the long one (a mapping with source and target)."""
    found = {}
    for entry in service.get("volumes") or []:
        if isinstance(entry, dict):
            found[entry["target"]] = entry.get("source")
        else:
            source, target = entry.split(":")[:2]
            found[target] = source
    return found


Directive = namedtuple("Directive", "tokens block")


def caddyfile_directives(path=CADDYFILE, text=None):
    """The directives of the Caddyfile at path, or of text."""
    top = []
    open_blocks = [top]
    for number, line in enumerate((read(path) if text is None else text).splitlines(), 1):
        tokens = list(itertools.takewhile(lambda token: not token.startswith("#"), line.split()))
        if not tokens:
            continue
        if tokens == ["}"]:
            if len(open_blocks) == 1:
                raise ValueError(f"line {number}: }} closes no block")
            open_blocks.pop()
            continue
        opens = tokens[-1] == "{"
        head = tuple(tokens[:-1] if opens else tokens)
        if "{" in head or "}" in head:
            raise ValueError(f"line {number}: a brace inside a line")
        directive = Directive(head, [] if opens else None)
        open_blocks[-1].append(directive)
        if opens:
            open_blocks.append(directive.block)
    if len(open_blocks) != 1:
        raise ValueError("a block is never closed")
    return top


def directives(found, *head):
    return [d for d in found if d.tokens[:len(head)] == head]


BYTE_UNITS = {"": 1, "B": 1, "KB": 10 ** 3, "MB": 10 ** 6, "KIB": 2 ** 10, "MIB": 2 ** 20}  # go-humanize's ParseBytes


def caddy_bytes(value):
    """A size as the Caddyfile reads it (go-humanize's ParseBytes): 1MB is 10**6 bytes, 1MiB is 2**20."""
    number, unit = re.fullmatch(r"(\d+)\s*([A-Za-z]*)", value).groups()
    return int(number) * BYTE_UNITS[unit.upper()]


def _lines(found, depth=0):
    """The directives as the text of their lines, blocks indented: a block's text without comments."""
    for directive in found:
        yield "\t" * depth + " ".join(directive.tokens)
        yield from _lines(directive.block or [], depth + 1)


def agentcake_proxies(site):
    """The reverse_proxy of each way AgentCake's site passes a request on, in its `handle @matcher` block: "cloudflare",
    in the `handle @cloudflare` block, for a request from Cloudflare's ranges, and "others", in the `handle` without a
    matcher, for any other."""
    (outer,) = [h for h in directives(site.block, "handle") if len(h.tokens) == 2]
    inner = directives(outer.block, "handle")
    found = {}
    for name, handles in (("cloudflare", [h for h in inner if h.tokens == ("handle", "@cloudflare")]),
                          ("others", [h for h in inner if len(h.tokens) == 1])):
        (handle,) = handles
        (found[name],) = directives(handle.block, "reverse_proxy")
    return found


def _header_up(proxy):
    """{name: value, or None for a header it removes} of a reverse_proxy's header_up lines."""
    headers = {}
    for directive in directives(proxy.block or [], "header_up"):
        name, value = directive.tokens[1], " ".join(directive.tokens[2:])
        headers.update({name[1:]: None} if name.startswith("-") else {name: value})
    return headers


def caddyfile():
    """deploy/Caddyfile, the parts SERVER.md describes: its site's address, the paths it forwards, where to, its
    header_up lines for a request from anywhere but Cloudflare's ranges (headers) and for one from them
    (cloudflare_headers), the @cloudflare matcher's lines ({name: arguments}), and whether the site answers 404 to
    everything else; and the global options of Compose's own Caddy (deploy/compose.caddyfile), as text. AgentCake's
    file has no global options: a Caddy that also serves the owner's own sites imports it."""
    site = next(d for d in caddyfile_directives() if d.tokens != ())
    handles = directives(site.block, "handle")
    (outer,) = [h for h in handles if len(h.tokens) == 2]
    proxies = agentcake_proxies(site)
    forwarded = list(next(d for d in site.block if d.tokens[:2] == (outer.tokens[1], "path")).tokens[2:])
    (cloudflare,) = [d for d in site.block if d.tokens == ("@cloudflare",)]
    compose = [d for d in caddyfile_directives(COMPOSE_CADDYFILE) if d.tokens == ()] if os.path.isfile(
        COMPOSE_CADDYFILE) else []
    return {"global": "\n".join(_lines(compose)), "site": site.tokens[0], "forwarded": forwarded,
            "upstream": proxies["others"].tokens[1], "headers": _header_up(proxies["others"]),
            "cloudflare_headers": _header_up(proxies["cloudflare"]),
            "cloudflare": {d.tokens[0]: d.tokens[1:] for d in cloudflare.block or []},
            "answers_404": any(directives(h.block, "respond", "404") for h in [site] + [h for h in handles
                                                                                      if len(h.tokens) == 1])}


def minimum_caddies(text):
    return {tuple(int(part or 0) for part in found) for found in MINIMUM_CADDY.findall(text)}


def server_settings():
    with open(API_WORDS, encoding="utf-8") as f:
        lines = json.load(f)["setup_server"]["settings"]
    settings = {}
    for line in lines:
        words = line.split()
        if words[1:3] == ["config", "set"]:
            settings[words[3]] = words[4]
    return settings
