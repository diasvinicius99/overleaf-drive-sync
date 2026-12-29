import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from overleaf_drive_sync import comandos, publicar_zenodo as pz  # noqa: E402

RID, NOVO = 100, 200
DOI = f"10.5281/zenodo.{NOVO}"
TOKEN = "segredo-de-teste"


def pdf_com(texto: str, comprimido: bool = True) -> bytes:
    corpo = texto.encode()
    return b"%PDF-1.5\n1 0 obj\nstream\n" + (zlib.compress(corpo) if comprimido else corpo) + b"\nendstream\n"


class ServidorFalso:
    """Imita em memoria a parte da API usada pelo comando."""

    def __init__(self):
        self.pedidos = []
        self.rascunho = None
        self.extras = []
        self.publicado = {
            "id": RID, "submitted": True, "conceptrecid": "99",
            "links": {"latest_draft": f"{pz.BASE}/api/deposit/depositions/{RID}"},   # como na API real
            "metadata": {"title": "Livro", "version": "1.0", "publication_date": "2026-07-12",
                         "description": "<p>antiga</p>", "upload_type": "lesson", "language": "por",
                         "doi": f"10.5281/zenodo.{RID}", "creators": [{"name": "Dias, V."}]},
            "files": [{"id": "f1", "filename": "antigo.pdf", "checksum": "aaa"},
                      {"id": "f2", "filename": "dados.csv", "checksum": "bbb"}]}

    def criar(self):
        meta = json.loads(json.dumps(self.publicado["metadata"]))
        meta["prereserve_doi"] = {"doi": DOI, "recid": NOVO}
        self.rascunho = {"id": NOVO, "submitted": False, "conceptrecid": "99", "metadata": meta,
                         "files": [dict(f) for f in self.publicado["files"]],
                         "links": {"bucket": f"{pz.BASE}/api/files/balde"}}

    def __call__(self, req):
        metodo, caminho = req.get_method(), req.full_url.removeprefix(pz.BASE)
        self.pedidos.append((metodo, caminho))
        dep = "/api/deposit/depositions"
        if (metodo, caminho) == ("GET", f"/api/records/{RID}"):
            meta = {**self.publicado["metadata"], "resource_type": {"type": "lesson"}}
            r = {"id": RID, "doi": meta["doi"], "metadata": meta,
                 "files": [{"key": f["filename"], "checksum": "md5:" + f["checksum"]} for f in self.publicado["files"]]}
        elif metodo == "GET" and caminho.startswith(f"{dep}?"):
            alheio = {"id": 300, "submitted": False, "conceptrecid": "298"}
            r = [d for d in (self.publicado, self.rascunho, alheio, *self.extras) if d]
        elif (metodo, caminho) == ("GET", f"{dep}/{RID}"):
            r = self.publicado
        elif (metodo, caminho) == ("GET", f"{dep}/{NOVO}"):
            r = self.rascunho
        elif (metodo, caminho) == ("POST", f"{dep}/{RID}/actions/newversion"):
            self.criar()
            r = {**self.publicado, "links": {"latest_draft": f"{pz.BASE}{dep}/{NOVO}"}}
        elif metodo == "DELETE" and caminho.startswith(f"{dep}/{NOVO}/files/"):
            alvo = caminho.rsplit("/", 1)[1]
            self.rascunho["files"] = [f for f in self.rascunho["files"] if f["id"] != alvo]
            return b""
        elif metodo == "PUT" and caminho.startswith("/api/files/balde/"):
            soma = hashlib.md5(req.data).hexdigest()
            nome = caminho.rsplit("/", 1)[1]
            self.rascunho["files"].append({"id": "n1", "filename": nome, "checksum": soma})
            r = {"key": nome, "checksum": "md5:" + soma}
        elif (metodo, caminho) == ("PUT", f"{dep}/{NOVO}"):
            self.enviado = json.loads(req.data)["metadata"]
            self.rascunho["metadata"] = {**self.enviado, "prereserve_doi": {"doi": DOI, "recid": NOVO}}
            r = self.rascunho
        elif (metodo, caminho) == ("POST", f"{dep}/{NOVO}/actions/publish"):
            self.rascunho["submitted"] = True
            r = self.rascunho
        else:
            raise urllib.error.HTTPError(req.full_url, 404, "nao encontrado", {}, io.BytesIO(b"rota desconhecida"))
        return json.dumps(r).encode()

    def escritas(self):
        return [p for p in self.pedidos if p[0] != "GET"]


class TestPublicarZenodo(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        self.raiz = tmp / "drive" / "livro"
        (self.raiz / ".pipeline").mkdir(parents=True)
        (self.raiz / "sincronizar.py").write_text("")
        self.toml = self.raiz / ".pipeline" / "projeto.toml"
        self.escrever_toml()
        for p in (mock.patch.dict(os.environ, {"HOME": str(tmp), "USERPROFILE": str(tmp), "ZENODO_TOKEN": TOKEN,
                                               "GOOGLE_DRIVE_ROOT": str(tmp / "drive")}),
                  mock.patch("socket.socket.connect", side_effect=AssertionError("teste tentou usar a rede"))):
            p.start()
            self.addCleanup(p.stop)
        comandos.salvar_registro({"LIVRO": "livro"})
        self.zenodo = ServidorFalso()
        self.pdf = self.raiz / "livro.pdf"

    def escrever_toml(self, zenodo=None):
        zenodo = zenodo or (f'record_id = {RID}\npdf = "livro.pdf"\nversao = "1.1"\ndata = "2026-12-30"\n'
                            'descricao = "<p>nova</p>"\n')
        self.toml.write_text(f'[projeto]\nnome = "livro"\n\n[zenodo]\n{zenodo}', encoding="utf-8")

    def rodar(self, modo):
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            codigo = pz.main([modo, "livro"], abrir=self.zenodo)
        self.assertNotIn(TOKEN, saida.getvalue())
        return codigo, saida.getvalue()

    # simulacao
    def test_simular_so_le_e_mostra_mudancas(self):
        codigo, saida = self.rodar("--simular")
        self.assertEqual(codigo, 0)
        self.assertEqual(self.zenodo.escritas(), [])
        for trecho in ("CRIAR rascunho", "NAO ENVIAR", "- 1.0", "+ 1.1", "+ book", "SIMULACAO"):
            self.assertIn(trecho, saida)

    def test_simular_sem_token_usa_o_registro_publico(self):
        with mock.patch.dict(os.environ, {"ZENODO_TOKEN": ""}):
            codigo, saida = self.rodar("--simular")
        self.assertEqual(codigo, 0)
        self.assertEqual(self.zenodo.pedidos, [("GET", f"/api/records/{RID}")])
        self.assertIn("ZENODO_TOKEN ausente", saida)

    def test_cliente_de_simulacao_bloqueia_escrita(self):
        with self.assertRaises(pz.ErroZenodo):
            pz.Zenodo(TOKEN, somente_leitura=True, abrir=self.zenodo).nova_versao(RID)
        self.assertEqual(self.zenodo.pedidos, [])

    # rascunho
    def test_rascunho_sem_pdf_so_reserva_doi(self):
        codigo, saida = self.rodar("--rascunho")
        self.assertEqual(codigo, 0)
        self.assertIn(f"DOI reservado: {DOI}", saida)
        self.assertEqual([m for m, _ in self.zenodo.escritas()], ["POST"])

    def test_rascunho_com_pdf_sem_doi_nao_envia(self):
        self.pdf.write_bytes(pdf_com(f"https://doi.org/10.5281/zenodo.{RID}"))
        self.assertEqual(self.rodar("--rascunho")[0], 0)
        self.assertEqual([m for m, _ in self.zenodo.escritas()], ["POST"])

    def test_rascunho_so_precisa_de_record_id_para_reservar(self):
        self.escrever_toml(f"record_id = {RID}\n")
        self.assertEqual(self.rodar("--rascunho")[0], 0)

    def test_rascunho_completo_e_idempotente(self):
        self.rodar("--rascunho")
        self.pdf.write_bytes(pdf_com(f"https://doi.org/{DOI}"))
        codigo, saida = self.rodar("--rascunho")
        self.assertEqual(codigo, 0, saida)
        self.assertIn("reutilizado", saida)
        self.assertEqual(sorted(f["filename"] for f in self.zenodo.rascunho["files"]), ["dados.csv", "livro.pdf"])
        meta = self.zenodo.enviado
        self.assertEqual((meta["upload_type"], meta["publication_type"], meta["version"], meta["publication_date"],
                          meta["description"]), ("publication", "book", "1.1", "2026-12-30", "<p>nova</p>"))
        self.assertEqual((meta["language"], meta["title"]), ("por", "Livro"))
        self.assertNotIn("doi", meta)
        self.assertIs(meta["prereserve_doi"], True)

        antes = len(self.zenodo.escritas())
        self.assertEqual(self.rodar("--rascunho")[0], 0)
        self.assertEqual(self.zenodo.escritas()[antes:], [("PUT", f"/api/deposit/depositions/{NOVO}")])
        self.assertEqual(sum("newversion" in c for _, c in self.zenodo.pedidos), 1)

    def test_rascunho_sem_descricao_para_antes_de_remover(self):
        self.escrever_toml(f'record_id = {RID}\npdf = "livro.pdf"\nversao = "1.1"\n')
        self.pdf.write_bytes(pdf_com(DOI))
        self.assertEqual(self.rodar("--rascunho")[0], 1)
        self.assertEqual([m for m, _ in self.zenodo.escritas()], ["POST"])

    def test_sem_token_nao_ha_pedido(self):
        with mock.patch.dict(os.environ, {"ZENODO_TOKEN": ""}):
            for modo in ("--rascunho", "--publicar"):
                self.assertEqual(self.rodar(modo)[0], 1)
        self.assertEqual(self.zenodo.pedidos, [])

    def test_simular_mostra_rascunho_ja_aberto(self):
        self.zenodo.criar()
        saida = self.rodar("--simular")[1]
        self.assertIn(f"REUTILIZAR rascunho {NOVO}", saida)
        self.assertEqual(self.zenodo.escritas(), [])

    def test_dois_rascunhos_abertos_interrompem(self):
        self.zenodo.criar()
        self.zenodo.extras = [{"id": 201, "submitted": False, "conceptrecid": "99"}]
        codigo, saida = self.rodar("--rascunho")
        self.assertEqual(codigo, 1)
        self.assertIn("mais de um rascunho", saida)
        self.assertEqual(self.zenodo.escritas(), [])

    def test_descarta_somente_datas_vazias(self):
        cfg = {"versao": "1.1", "data": "2026-12-30", "descricao": "d", "palavras_chave": [], "titulo": ""}
        cheia = {"type": "created", "start": "2025-06-01"}
        self.assertEqual(pz.mesclar({"dates": [{"type": "created"}, cheia]}, cfg)["dates"], [cheia])
        self.assertNotIn("dates", pz.mesclar({"dates": [{"type": "created"}]}, cfg))

    def test_titulo_configurado(self):
        self.toml.write_text(self.toml.read_text(encoding="utf-8") + 'titulo = "Livro novo"\n', encoding="utf-8")
        self.assertIn("+ Livro novo", self.rodar("--simular")[1])
        self.preparar()
        self.assertEqual(self.zenodo.enviado["title"], "Livro novo")

    def test_palavras_chave_configuradas_ou_herdadas(self):
        self.zenodo.publicado["metadata"]["keywords"] = ["errada"]
        self.preparar()
        self.assertEqual(self.zenodo.enviado["keywords"], ["errada"])
        self.toml.write_text(self.toml.read_text(encoding="utf-8") + 'palavras_chave = ["a", "b"]\n', encoding="utf-8")
        self.assertIn("+ a; b", self.rodar("--simular")[1])
        self.assertEqual(self.publicar(pz.CONFIRMACAO)[0], 1)      # rascunho ainda com as antigas
        self.assertEqual(self.rodar("--rascunho")[0], 0)
        self.assertEqual(self.zenodo.enviado["keywords"], ["a", "b"])

    def test_referencias_configuradas_esvaziadas_ou_herdadas(self):
        base = self.toml.read_text(encoding="utf-8")
        self.pdf.write_bytes(pdf_com(DOI))
        for linha, esperado in (("", ["AUTOR. Obra antiga."]), ("referencias = []\n", []),
                                ('referencias = ["A. Um.", "B. Dois."]\n', ["A. Um.", "B. Dois."])):
            with self.subTest(linha=linha):
                self.zenodo = ServidorFalso()
                self.zenodo.publicado["metadata"]["references"] = ["AUTOR. Obra antiga."]
                self.toml.write_text(base + linha, encoding="utf-8")
                codigo, saida = self.rodar("--rascunho")
                self.assertEqual(codigo, 0, saida)
                self.assertEqual(self.zenodo.enviado["references"], esperado)
                self.assertEqual("references:" in saida, bool(linha))

    # publicacao
    def preparar(self):
        self.zenodo.criar()
        self.pdf.write_bytes(pdf_com(DOI))
        self.assertEqual(self.rodar("--rascunho")[0], 0)

    def publicar(self, resposta, tty=True):
        with mock.patch("builtins.input", return_value=resposta), \
                mock.patch.object(pz.sys, "stdin", mock.Mock(isatty=lambda: tty)):
            return self.rodar("--publicar")

    def publicou(self):
        return any(c.endswith("/actions/publish") for _, c in self.zenodo.pedidos)

    def test_publicar_com_confirmacao(self):
        self.preparar()
        codigo, saida = self.publicar(pz.CONFIRMACAO)
        self.assertEqual(codigo, 0, saida)
        self.assertTrue(self.publicou())
        self.assertIn(f"record_id = {NOVO}", saida)

    def test_publicar_recusa_sem_confirmacao_ou_sem_terminal(self):
        self.preparar()
        for resposta, tty in (("sim", True), ("", True), (pz.CONFIRMACAO, False)):
            self.assertEqual(self.publicar(resposta, tty)[0], 1)
        self.assertFalse(self.publicou())

    def test_publicar_recusa_pdf_alterado_ou_rascunho_incompleto(self):
        self.preparar()
        self.pdf.write_bytes(pdf_com(DOI + " alterado"))
        self.assertEqual(self.publicar(pz.CONFIRMACAO)[0], 1)
        self.zenodo.criar()
        self.assertEqual(self.publicar(pz.CONFIRMACAO)[0], 1)
        self.assertFalse(self.publicou())

    def test_publicar_sem_rascunho(self):
        self.assertEqual(self.publicar(pz.CONFIRMACAO)[0], 1)
        self.assertFalse(self.publicou())

    # partes
    def test_pdf_contem_distingue_doi_mais_longo(self):
        for comprimido in (True, False):
            self.assertTrue(pz.pdf_contem(pdf_com(f"({DOI})", comprimido), DOI))
            self.assertFalse(pz.pdf_contem(pdf_com(f"({DOI}7)", comprimido), DOI))

    def test_token_nao_sai_do_zenodo(self):
        api = pz.Zenodo(TOKEN, abrir=self.zenodo)
        with self.assertRaises(pz.ErroZenodo):
            api.pedir("GET", "https://exemplo.org/api")
        self.assertEqual(self.zenodo.pedidos, [])
        req = urllib.request.Request(pz.BASE + "/a", headers={"Authorization": "Bearer x"})
        redir = pz._Redirecionamento()
        fora = redir.redirect_request(req, None, 302, "", {}, "https://exemplo.org/b")
        dentro = redir.redirect_request(req, None, 302, "", {}, pz.BASE + "/b")
        self.assertFalse(fora.has_header("Authorization"))
        self.assertTrue(dentro.has_header("Authorization"))

    def test_configuracao_invalida(self):
        for texto in ('record_id = "100"\n', 'record_id = 100\ndata = "30/12/2026"\n',
                      'record_id = 100\npdf = "../fora.pdf"\n', 'record_id = 100\npalavras_chave = "a"\n',
                      'record_id = 100\nreferencias = "a"\n', 'record_id = 100\nreferencias = [""]\n'):
            self.escrever_toml(texto)
            self.assertEqual(self.rodar("--simular")[0], 1)
        self.assertEqual(self.zenodo.pedidos, [])

    def test_erro_http_vira_falha_legivel(self):
        self.escrever_toml("record_id = 999\n")
        codigo, saida = self.rodar("--rascunho")
        self.assertEqual(codigo, 1)
        self.assertIn("HTTP 404", saida)


if __name__ == "__main__":
    unittest.main()
