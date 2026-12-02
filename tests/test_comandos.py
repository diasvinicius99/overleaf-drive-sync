import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

RAIZ_REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ_REPO / "src"))
sys.path.insert(0, str(RAIZ_REPO))

from overleaf_drive_sync import comandos  # noqa: E402
import instalar_comandos  # noqa: E402

PROJECT_ID = "0123456789abcdef01234567"

SINCRONIZAR_FALSO = textwrap.dedent('''\
    import os, shutil, subprocess, sys, tempfile, tomllib
    from pathlib import Path
    if "--simular" in sys.argv:
        print("simulado"); sys.exit(0)
    if os.environ.get("FALHAR_PUBLICACAO"):
        print("erro proposital"); sys.exit(1)
    cfg = tomllib.loads(Path(".pipeline/projeto.toml").read_text())
    origem = cfg["publicacao"]["origem"]
    clone = Path(tempfile.mkdtemp()) / "c"
    subprocess.run(["git", "clone", "-q", os.environ["OVERLEAF_GIT_BASE"] + "/" + cfg["overleaf"]["project_id"],
                    str(clone)], check=True)
    (clone / origem).mkdir(exist_ok=True)
    for f in Path(origem).iterdir():
        if f.is_file():
            shutil.copyfile(f, clone / origem / f.name)
    subprocess.run(["git", "add", "-A"], cwd=clone, check=True)
    subprocess.run(["git", "commit", "-qm", "outputs"], cwd=clone, check=True)
    subprocess.run(["git", "push", "-q"], cwd=clone, check=True)
    print("Overleaf atualizado com sucesso.")
''')

PATCH = textwrap.dedent('''\
    #!/usr/bin/env python3
    # Teste: troca de frase
    import sys
    from pathlib import Path
    t = Path("main.tex").read_text()
    if t.count("frase antiga") != 1:
        print("PAROU"); sys.exit(1)
    if "--aplicar" in sys.argv:
        Path("main.tex").write_text(t.replace("frase antiga", "frase nova")); print("APLICADO")
    else:
        print("SIMULACAO OK")
''')


@unittest.skipIf(os.name == "nt", "comandos de terminal validados em Linux e macOS")
class TestComandos(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "t").mkdir()
        tempdir_anterior = tempfile.tempdir
        tempfile.tempdir = str(self.tmp / "t")
        self.addCleanup(setattr, tempfile, "tempdir", tempdir_anterior)
        self.drive = self.tmp / "drive"
        self.base = self.tmp / "overleaf"
        self.home = self.tmp / "home"
        for p in (self.drive, self.base, self.home):
            p.mkdir()
        self.env = mock.patch.dict(os.environ, {
            "HOME": str(self.home),
            "GOOGLE_DRIVE_ROOT": str(self.drive),
            "OVERLEAF_GIT_BASE": f"file://{self.base}",
            "OVERLEAF_GIT_TOKEN": "token-de-teste",
            "RCLONE_REMOTE": "remoto_inexistente_de_teste:",
            "GIT_AUTHOR_NAME": "Teste", "GIT_AUTHOR_EMAIL": "teste@exemplo.com",
            "GIT_COMMITTER_NAME": "Teste", "GIT_COMMITTER_EMAIL": "teste@exemplo.com",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.cwd = os.getcwd()
        self.addCleanup(os.chdir, self.cwd)
        self.remoto = self.base / PROJECT_ID
        self._criar_overleaf()
        silencio = contextlib.redirect_stdout(io.StringIO())
        silencio.__enter__()
        self.addCleanup(silencio.__exit__, None, None, None)

    # ------------------------------------------------------------ auxiliares
    def _git(self, *args, cwd):
        subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)

    def _criar_overleaf(self):
        subprocess.run(["git", "init", "-q", "--bare", "-b", "master", str(self.remoto)], check=True)
        trabalho = self.tmp / "inicial"
        subprocess.run(["git", "clone", "-q", str(self.remoto), str(trabalho)], check=True, capture_output=True)
        (trabalho / "main.tex").write_text("uma frase antiga\n")
        (trabalho / "figuras").mkdir()
        (trabalho / "figuras" / "fig1.png").write_text("versao 1")
        self._git("add", "-A", cwd=trabalho)
        self._git("commit", "-qm", "inicial", cwd=trabalho)
        self._git("push", "-q", "origin", "HEAD:master", cwd=trabalho)

    def _instancia(self, rel, nome="", project_id=PROJECT_ID):
        raiz = self.drive / rel
        (raiz / ".pipeline").mkdir(parents=True)
        (raiz / "figuras").mkdir()
        (raiz / "sincronizar.py").write_text(SINCRONIZAR_FALSO)
        (raiz / ".pipeline" / "projeto.toml").write_text(textwrap.dedent(f'''\
            [projeto]
            nome = "{nome}"
            [drive]
            pasta_outputs = "{rel}/figuras"
            [overleaf]
            project_id = "{project_id}"
            [sincronizacao]
            recursivo = false
            [publicacao]
            origem = "figuras"
        '''))
        return raiz

    def _main(self, *argv, entrada=""):
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida), mock.patch("builtins.input", return_value=entrada):
            codigo = comandos.main(list(argv))
        return codigo, saida.getvalue()

    def _arquivo_no_overleaf(self, rel):
        destino = self.tmp / "conferir"
        subprocess.run(["git", "clone", "-q", str(self.remoto), str(destino)], check=True, capture_output=True)
        conteudo = (destino / rel).read_text()
        subprocess.run(["rm", "-rf", str(destino)], check=True)
        return conteudo

    # ------------------------------------------------------------ busca e escolha
    def test_procurar_registra_instancias_e_poda_arquivo_morto(self):
        self._instancia("A/ARTIGO", nome="artigo")
        self._instancia("B/TESE")
        self._instancia("B/99_ARQUIVO/ANTIGO")
        codigo, saida = self._main("sync", "--procurar")
        self.assertEqual(codigo, 0)
        reg = comandos.carregar_registro()
        self.assertEqual(reg, {"ARTIGO": "A/ARTIGO", "TESE": "B/TESE"})
        self.assertIn("2 instancias", saida)

    def test_resolver_por_nome_pela_pasta_e_pelo_menu(self):
        a = self._instancia("A/ARTIGO", nome="artigo")
        self._instancia("B/TESE")
        self.assertEqual(comandos.resolver_instancia("artigo")[0], "ARTIGO")
        self.assertEqual(comandos.resolver_instancia("tese")[0], "TESE")
        os.chdir(a / "figuras")
        self.assertEqual(comandos.resolver_instancia(None)[0], "ARTIGO")
        os.chdir(self.tmp)
        with contextlib.redirect_stdout(io.StringIO()), mock.patch("builtins.input", return_value="2"):
            self.assertEqual(comandos.resolver_instancia(None)[0], "TESE")

    def test_instancia_apagada_sai_do_registro(self):
        self._instancia("A/ARTIGO", nome="artigo")
        b = self._instancia("B/TESE")
        comandos.carregar_registro()
        (b / "sincronizar.py").unlink()
        self.assertEqual(set(comandos.carregar_registro()), {"ARTIGO"})

    # ------------------------------------------------------------ sync_overleaf
    def test_sync_publica_confere_e_e_idempotente(self):
        raiz = self._instancia("A/ARTIGO", nome="artigo")
        (raiz / "figuras" / "fig1.png").write_text("versao 2")
        (raiz / "figuras" / "fig2.png").write_text("nova")
        codigo, saida = self._main("sync", "ARTIGO")
        self.assertEqual(codigo, 0, saida)
        self.assertIn("NOVO       fig2.png", saida)
        self.assertIn("ATUALIZAR  fig1.png", saida)
        self.assertIn("2 arquivos identicos ao Drive", saida)
        self.assertEqual(self._arquivo_no_overleaf("figuras/fig1.png"), "versao 2")
        codigo, saida = self._main("sync", "ARTIGO")
        self.assertEqual(codigo, 0)
        self.assertIn("nada a publicar", saida)

    def test_sync_para_quando_a_publicacao_falha(self):
        raiz = self._instancia("A/ARTIGO", nome="artigo")
        (raiz / "figuras" / "fig1.png").write_text("versao 2")
        with mock.patch.dict(os.environ, {"FALHAR_PUBLICACAO": "1"}):
            codigo, saida = self._main("sync", "ARTIGO")
        self.assertEqual(codigo, 1)
        self.assertIn("FALHA: publicacao terminou com codigo 1", saida)
        self.assertNotIn("[7/7]", saida)
        self.assertEqual(self._arquivo_no_overleaf("figuras/fig1.png"), "versao 1")

    # ------------------------------------------------------------ patch_overleaf
    def test_patch_aplica_publica_e_confere(self):
        self._instancia("A/ARTIGO", nome="artigo")
        patch = self.tmp / "patch_frase.py"
        patch.write_text(PATCH)
        codigo, saida = self._main("patch", str(patch), "ARTIGO")
        self.assertEqual(codigo, 0, saida)
        self.assertIn("commit e push: Teste: troca de frase", saida)
        self.assertEqual(self._arquivo_no_overleaf("main.tex"), "uma frase nova\n")

    def test_patch_para_sem_gravar_quando_o_trecho_nao_existe(self):
        self._instancia("A/ARTIGO", nome="artigo")
        patch = self.tmp / "patch_frase.py"
        patch.write_text(PATCH.replace("frase antiga", "frase inexistente"))
        codigo, saida = self._main("patch", str(patch), "ARTIGO")
        self.assertEqual(codigo, 1)
        self.assertIn("simulacao nao passou", saida)
        self.assertEqual(self._arquivo_no_overleaf("main.tex"), "uma frase antiga\n")


class TestInstalarComandos(unittest.TestCase):
    def test_bloco_substitui_atalhos_antigos_sem_duplicar(self):
        antigo = ("export A=1\n\n# overleaf-drive-sync\n"
                  'alias sync_overleaf="python3 ~/bin/x.py sync"\n'
                  'alias patch_overleaf="python3 ~/bin/x.py patch"\n')
        destino = Path("/opt/odst/comandos.py")
        uma = instalar_comandos.limpar(antigo) + "\n" + instalar_comandos.bloco(destino)
        duas = instalar_comandos.limpar(uma) + "\n" + instalar_comandos.bloco(destino)
        self.assertEqual(uma, duas)
        self.assertEqual(uma.count("alias sync_overleaf="), 1)
        self.assertNotIn("~/bin/x.py", uma)
        self.assertTrue(uma.startswith("export A=1\n"))


if __name__ == "__main__":
    unittest.main()
