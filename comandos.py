#!/usr/bin/env python3
"""Ponto de entrada dos comandos sync_overleaf e patch_overleaf.

Uso direto:
    python3 comandos.py sync [NOME]
    python3 comandos.py sync --procurar
    python3 comandos.py patch ARQUIVO_DO_PATCH.py [NOME]

Para criar os atalhos no terminal, execute uma vez: python3 instalar_comandos.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from overleaf_drive_sync.comandos import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
