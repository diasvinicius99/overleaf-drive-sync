#!/usr/bin/env python3
"""Ponto de entrada dos comandos sync_overleaf, patch_overleaf e publicar_zenodo.

Uso direto:
    python3 comandos.py sync [NOME]
    python3 comandos.py sync --procurar
    python3 comandos.py patch ARQUIVO_DO_PATCH.py [NOME]
    python3 comandos.py zenodo (--simular | --rascunho | --publicar) [NOME]

Para criar os atalhos no terminal, execute uma vez: python3 instalar_comandos.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from overleaf_drive_sync.comandos import main  # noqa: E402
from overleaf_drive_sync.publicar_zenodo import main as zenodo  # noqa: E402

if __name__ == "__main__":
    sys.exit(zenodo(sys.argv[2:]) if sys.argv[1:2] == ["zenodo"] else main())
