"""Review tracked names and contents, including tools, fixtures and new file types."""
import hashlib
import ipaddress
import os
from pathlib import Path
import re
import subprocess


def tracked(root):
    listing = subprocess.run(["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True)
    names = listing.stdout.decode("utf-8").split("\0")
    if not names[0] or names.pop() != "":
        raise ValueError("genericity review needs the complete tracked inventory")
    return names


def deployment_terms():
    """Optional additional names from a private newline-delimited deployment inventory."""
    file = os.environ.get("RALLY_DEPLOYMENT_TERMS") or os.environ.get("FH_DEPLOYMENT_TERMS")
    if file is None:
        return ()
    terms = [line.strip() for line in Path(file).read_text().splitlines() if line.strip()]
    if not terms:
        raise ValueError("empty deployment inventory")
    return terms


# Product-specific protocols and their synthetic tests. These exceptions
# waive only the named vocabulary, never the checks on deployment evidence.
_ALLOWED = {
    "README.md": "codex",
    "SPEC.md": "codex",
    "tools/rally_adapters.py": "codex claude openai anthropic",
    "tools/dispatcher/currency.py": "claude",
    "tools/dispatcher/collector.py": "codex chatgpt openai",
    "tools/dispatcher/setup_cli.py": "codex",
    "tests/test_collector.py": "codex chatgpt",
    "docs/collector.md": "codex chatgpt",
    "tools/dispatcher/inventory_discovery.py": "codex claude gemini kimi antigravity agy",
    "tools/dispatcher/instructions.py": "claude codex",  # skill discovery roots
    "docs/instructions.md": "claude codex",
    "docs/peers.md": "codex",
    "tools/dispatcher/native_app.py": "claude anthropic",
    "tools/dispatcher/dashboard.py": "codex claude agy antigravity kimi",
    "tools/dispatcher/dashboard_demo.py": "codex gpt",
    "tools/dispatcher/web/vendor/ghostty-web.js": "gemini",  # URL scheme in upstream regex
    "tools/dispatcher/web/terminal.css": "linear",  # CSS animation timing
    "tools/dispatcher/web/styles.css": "linear",  # CSS gradients and easing
    "tools/dispatcher/routes.py": "codex",
    "tools/dispatcher/README.md": "codex claude",
    "skills/bundled/lane-routing-policies.md": "codex",
    "templates/dispatcher.example.json": "codex",
    "templates/dispatcher.example-cache.json": "codex",
    "tests/test_desk_dispatch.py": "codex",
    "tests/test_placement.py": "codex claude",
    "tools/dispatcher/trust.py": "codex claude",
    "tests/test_permit.py": "codex claude",
    "tests/test_trust.py": "codex claude",
    "templates/rally.example.json": "codex",
    "tests/test_saved_mode.py": "codex claude",
    "tests/test_provider.py": "codex claude gpt",
    "tests/test_profiles.py": "codex",
}
_PRODUCTS = set(("youtube openai chatgpt gpt dropbox linear slack here.now herenow "
                 "agy gemini grok kimi antigravity github qwen opencode anthropic copilot openrouter openclaw discord telegram").split())
_PRODUCTS.update(term for words in _ALLOWED.values() for term in words.split())
_ALLOWED["tests/genericity.py"] = " ".join(_PRODUCTS)
_VENDOR = re.compile(r"(?<![a-z0-9])(?:" + "|".join(map(re.escape, _PRODUCTS)) + r")(?![a-z0-9])", re.I)
_LOCAL = re.compile(
    r"\b[\w.-]+\.ts\.net\b|/(?:root)/"
    r"|[\\/](?:home|users)[\\/](?!(?:operator|sample|fixture)(?![\w.-]))[\w.-]+"
    r"|\b(?:live (?:run|sweep|snapshot)|on\s+this\s+fleet|this\s+fleet's|[0-9]+ observed-only)\b"
    r"|\b(?:auth\.ref|credential[_-]ref|[a-z0-9_]+_(?:token|api_key))\s*[:=]\s*['\"]?[\w./-]+"
    r"|(?:[\x22\x27][a-z0-9][a-z0-9_-]*-(?:live|prod)(?=[\x22\x27])|[a-z]+-\d+(?:\.\d+)*-[a-z]{3,})\b", re.I)
# Match scalar declarations in list items, inline mappings, front-door headers
# and standalone fields. A trailing YAML comment must not hide the value.
_DECLARATION = re.compile(
    r"""(?:^[ \t]*(?:-[ \t]+)?|[{,][ \t]*|<!--[ \t]*)"""
    r"""['"]?(machine|host|hostname|address|operator|coordinator|node|user|pool|account|project|owner)['"]?"""
    r"""[ \t]*([:=])[ \t]*(['"]?)([\w.-]+(?:[ \t]+[\w.-]+){0,2})\3(?=[ \t]*(?:$|[#,}]|-->))""",
    re.M | re.I)
_LIST = re.compile(r"^[ \t]*(?:machines|projects):[ \t]*\[?([\w.-]+(?:,[ \t]*[\w.-]+)*)\]?[ \t]*(?:#|$)",
                   re.M | re.I)
_EXAMPLE = re.compile(r"(?:(?:host|laptop|node|coordinator|coord|operator|pool)-[a-z]|"
                      r"(?:fixture|sample|example)(?:[-_.][\w.-]+)?|[\w.-]+\.invalid|"
                      r"coordinator|operator|reviewer|operations|none)", re.I)
_FIXTURE_VALUES = {"tests/test_placement.py": {"alpha", "beta"}}
_IP = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b|(?<![\w:])(?:[0-9a-f]{0,4}:){2,}[0-9a-f:.]*", re.I)
_DOCUMENTATION = tuple(map(ipaddress.ip_network, ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24",
                                                 "2001:db8::/32")))
_CONTACT = re.compile(r"(?:\b(?:ssh|scp|sftp)\s+[\w.-]+@([\w.-]+)|[\w.+-]+@([\w.-]+\.[a-z]{2,}))\b", re.I)
_INSTANT = re.compile(r"\b20\d\d-\d\d-\d\d(?:\b|T(?=\d\d:))|\b(?:1[6-9]|2[0-9])\d{8}\b|"
                      r"\b(?:date|datetime)\(20\d\d\s*,")


def _address_problem(text):
    for candidate in _IP.findall(text):
        try:
            address = ipaddress.ip_address(candidate.rstrip("."))
        except ValueError:
            continue  # timestamps and section references
        if not any(address in block for block in _DOCUMENTATION):
            return True
    for ssh, email in _CONTACT.findall(text):
        host = (ssh or email).lower()
        if not (host.endswith(".invalid") or host in ("example.com", "example.org", "example.net")):
            return True
    return False


def _concrete_declaration(name, text):
    for field, separator, quote, value in _DECLARATION.findall(text):
        if _EXAMPLE.fullmatch(value) or (field == "address" and _IP.fullmatch(value)):
            continue  # IPs are checked separately throughout the file.
        if name.endswith(".py") and not quote:
            if value in ("str", field) or value.startswith(("args.", "ctx.", "self.", "entry.")) or separator == "=":
                continue  # type annotations, variables and keyword arguments
        if value.lower() in _FIXTURE_VALUES.get(name, ()):
            continue
        return True
    return any(not _EXAMPLE.fullmatch(v.strip()) for group in _LIST.findall(text) for v in group.split(","))


def _deployment_text(name, content):
    # Legal attribution is required by the license. Exempt only the existing
    # copyright line from private-name matching. Changes require fresh review.
    if name == "LICENSE":
        lines = content.splitlines()
        attribution = "c48cd9b5600487e002dfb89881476ca6d8bfce04ee07ebcaf7c27e80e9f7b53f"
        if len(lines) >= 3 and hashlib.sha256(lines[2].encode()).hexdigest() == attribution:
            del lines[2]
        content = "\n".join(lines)
    return name + "\n" + content


def issues(name, content, terms=()):
    problems = []
    if name.split("/")[0] in {"instructions", "plans", "records", ".dispatcher", "dispatcher.json"}:
        problems.append("deployment directory")
    if name.endswith((".pem", ".key")) or Path(name).name in {".env", ".env.local", ".env.production"}:
        problems.append("private file")
    # The CI service's workflow directory is a required path component.
    text = name.removeprefix(".github/workflows/") + "\n" + content
    if "\x00" in text:
        problems.append("binary file requires review")
    private_text = _deployment_text(name, content)
    if any(re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", private_text, re.I)
           for word in terms):
        problems.append("private deployment term")
    if _concrete_declaration(name, text):
        problems.append("concrete deployment declaration")
    # RFC 6598 specifies a network boundary, never a deployed host address.
    addresses = text.replace('"100.64.0.0/10"', "") if name in ("tools/dispatcher/mesh.py", "tests/genericity.py") else text
    if _address_problem(addresses):
        problems.append("concrete network or contact address")
    if _LOCAL.search(text) or re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|gh[pousr]_[a-zA-Z0-9]{30,}", text):
        problems.append("local path, history or credential reference")
    reusable = name == "SPEC.md" or name.startswith(("tools/", "skills/bundled/", "skill/", "book/", "spec/"))
    if reusable and _INSTANT.search(text):
        problems.append("fixed date or epoch in tooling or teaching material")
    if name == "README.md":
        # Only the public clone, CI status image and its workflow link.
        workflow = "MiomboAI/Rally/actions/workflows/conformance-tools.yml"
        status = "MiomboAI/Rally/conformance-tools.yml?branch=main"
        for reference in ("git clone https://github.com/MiomboAI/Rally.git",
                          f'href="https://github.com/{workflow}"',
                          f'src="https://img.shields.io/github/actions/workflow/status/{status}&amp;'):
            text = text.replace(reference, "")
    if set(word.lower() for word in _VENDOR.findall(text)) - set(_ALLOWED.get(name, "").split()):
        problems.append("undeclared product vocabulary")
    return problems
