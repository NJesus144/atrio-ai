"""Procura segredos e dados pessoais nos arquivos do repositório, sem mostrar o valor encontrado."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BINARY_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".ico", ".woff2", ".zip", ".parquet"}
# Os códigos de integridade destes arquivos imitam números de conta.
SKIPPED_FILES = {".terraform.lock.hcl", "uv.lock"}
FORBIDDEN_FILES = re.compile(r"(^|/)(\.env(\..+)?|.*\.tfstate(\..+)?|.*\.tfplan|.*\.pem|.*\.key|credentials)$")
PATTERNS = {
    "AWS access key": re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"),
    "AWS account number": re.compile(r"(?<![\d.,/-])\d{12}(?![\d.,/-])|arn:aws[\w-]*:[\w-]*:[\w-]*:\d{12}:"),
    "Anthropic key": re.compile(r"sk-ant-[\w-]{20,}"),
    "OpenAI key": re.compile(r"\bsk-(?!ant-|lf-)[\w-]{20,}"),
    "Langfuse key": re.compile(r"\b[sp]k-lf-[\w-]{20,}"),
    "GitHub token": re.compile(r"\b(gh[pousr]_\w{30,}|github_pat_\w{30,})"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "email": re.compile(r"[\w.+-]+@(?!(?:[\w-]+\.)*(?:example|invalid|test|example\.com|example\.org)\b)[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}", re.I),
}


def list_files():
    output = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout
    return [name for name in output.split("\0") if name and (ROOT / name).is_file()]


def scan(name, text):
    for number, line in enumerate(text.splitlines(), 1):
        for kind, pattern in PATTERNS.items():
            if pattern.search(line):
                yield f"{name}:{number}: {kind}"


def main():
    errors, scanned = [], 0
    for name in list_files():
        path = Path(name)
        if FORBIDDEN_FILES.search(name) and not name.endswith(".example"):
            errors.append(f"{name}: forbidden file")
        if path.suffix.lower() in BINARY_SUFFIXES or path.name in SKIPPED_FILES:
            continue
        scanned += 1
        errors += scan(name, (ROOT / name).read_text(encoding="utf-8", errors="replace"))
    print("\n".join(errors) if errors else f"No secrets in {scanned} text files.")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
