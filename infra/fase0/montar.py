"""Monta os pacotes das Lambdas. O mesmo código gera sempre o mesmo arquivo."""

import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

AQUI = Path(__file__).parent


def montar(nome):
    origem = AQUI / "lambdas" / nome
    with tempfile.TemporaryDirectory() as pasta:
        destino = Path(pasta)
        requisitos = origem / "requirements.txt"
        if requisitos.exists():
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "--quiet", "--no-deps",
                 "--no-compile", "--require-hashes", "--only-binary=:all:",
                 "--platform", "manylinux_2_28_x86_64", "--python-version", "3.13",
                 "--target", str(destino), "-r", str(requisitos)],
                check=True,
            )
        for arquivo in (origem / "app.py", AQUI / "lambdas/comum/sonda.py"):
            (destino / arquivo.name).write_bytes(arquivo.read_bytes())
        saida = AQUI / "pacotes" / f"{nome}.zip"
        saida.parent.mkdir(exist_ok=True)
        with zipfile.ZipFile(saida, "w", zipfile.ZIP_DEFLATED) as pacote:
            for arquivo in sorted(p for p in destino.rglob("*") if p.is_file()):
                info = zipfile.ZipInfo(str(arquivo.relative_to(destino)), (2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                pacote.writestr(info, arquivo.read_bytes())
        print(f"{nome}: {saida.stat().st_size / 1e6:.1f} MB")


for lambda_ in ("sql", "visita"):
    montar(lambda_)
