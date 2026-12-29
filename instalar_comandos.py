#!/usr/bin/env python3
"""Cria os atalhos sync_overleaf, patch_overleaf e publicar_zenodo no shell (Linux e macOS).

Executar uma vez, a partir do clone do repositorio (fora do Drive montado):
    python3 instalar_comandos.py

O arquivo de inicializacao do shell (~/.zshrc ou ~/.bashrc) recebe um bloco delimitado;
execucoes repetidas substituem o bloco, sem duplicar linhas.
"""
import os
import shutil
import sys
from pathlib import Path

INICIO = "# >>> overleaf-drive-sync comandos >>>"
FIM = "# <<< overleaf-drive-sync comandos <<<"
ALIASES = ("alias sync_overleaf=", "alias patch_overleaf=", "alias publicar_zenodo=")
MARCA_ANTIGA = "# overleaf-drive-sync"


def arquivo_do_shell() -> Path:
    shell = Path(os.environ.get("SHELL", "")).name
    return Path.home() / (".zshrc" if shell == "zsh" else ".bashrc")


def bloco(comandos: Path) -> str:
    alvo = f'python3 "{comandos}"'
    return (f"{INICIO}\n"
            f"alias sync_overleaf='{alvo} sync'\n"
            f"alias patch_overleaf='{alvo} patch'\n"
            f"alias publicar_zenodo='{alvo} zenodo'\n"
            f"{FIM}\n")


def limpar(texto: str) -> str:
    linhas, dentro = [], False
    for linha in texto.splitlines():
        if linha.strip() == INICIO:
            dentro = True
            continue
        if linha.strip() == FIM:
            dentro = False
            continue
        if dentro or linha.startswith(ALIASES) or linha.strip() == MARCA_ANTIGA:
            continue
        linhas.append(linha)
    while linhas and not linhas[-1].strip():
        linhas.pop()
    return "\n".join(linhas) + ("\n" if linhas else "")


def migrar_registro() -> str:
    novo = Path.home() / ".config" / "overleaf_drive_sync" / "instancias.json"
    antigo = Path.home() / ".config" / "overleaf_ferramentas" / "instancias.json"
    if novo.is_file() or not antigo.is_file():
        return "nada a migrar"
    novo.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(antigo, novo)
    return f"registro copiado de {antigo}"


def main() -> int:
    comandos = Path(__file__).resolve().parent / "comandos.py"
    if not comandos.is_file():
        print(f"FALHA: {comandos} nao encontrado")
        return 1
    rc = arquivo_do_shell()
    atual = rc.read_text(encoding="utf-8") if rc.is_file() else ""
    novo = limpar(atual) + "\n" + bloco(comandos)
    rc.write_text(novo, encoding="utf-8")
    print(f"[1/2] atalhos gravados em {rc} (apontam para {comandos})")
    print(f"[2/2] {migrar_registro()}")
    print(f"Abra um terminal novo ou execute: source {rc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
