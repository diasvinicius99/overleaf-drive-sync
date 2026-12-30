"""Comando publicar_zenodo: nova versao de um registro do Zenodo, em etapas conferidas (v0.1.6).

publicar_zenodo --simular  [NOME]   mostra o que mudaria; so faz leituras
publicar_zenodo --rascunho [NOME]   abre (ou reutiliza) o rascunho da nova versao e imprime o DOI reservado;
                                    se o PDF ja contem esse DOI, envia o PDF e atualiza os metadados
publicar_zenodo --publicar [NOME]   publica o rascunho, depois de conferencia e confirmacao digitada

Fluxo: --rascunho, DOI no .tex, compilacao, --rascunho de novo (envia o PDF), conferencia no site, --publicar.

Secao do .pipeline/projeto.toml (somente record_id e exigido para reservar o DOI):
    [zenodo]
    record_id = 1234567                   ultima versao publicada
    pdf = "04_ESCRITA/Livro.pdf"          relativo a raiz do projeto
    versao = "1.1"
    data = "2026-12-31"                   opcional; padrao: dia da execucao
    descricao = "<p>...</p>"              HTML
    palavras_chave = ["a", "b"]           opcional; sem ela, ficam as da versao anterior
    titulo = "Livro"                      opcional; sem ele, fica o da versao anterior
    referencias = []                      opcional; sem ela, ficam as da versao anterior; [] esvazia o campo
    relacionados = ["10.5281/zenodo.1"]   opcional; DOIs de outros livros (Related works, relacao "references");
                                          sem ela, ficam os da versao anterior; [] esvazia o campo
    timeout = 300                         opcional; segundos de espera no envio do PDF e na publicacao

Lentidao do Zenodo: em 502, 503, 504 ou timeout, leituras, rascunho e metadados sao repetidos ate 3 vezes
(30, 60 e 120 s). A publicacao nunca e repetida: o estado do deposito e consultado a cada 60 s por ate 30 min.

O token vem somente da variavel ZENODO_TOKEN (escopos deposit:write e deposit:actions) e nunca e gravado.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import html
import http.client
import json
import os
import re
import sys
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

from .comandos import Parou, etapa, falha, info, ok, resolver_instancia
from .configuracao import validar_caminho_relativo

BASE = "https://zenodo.org"
AGENTE = "overleaf-drive-sync"
CONFIRMACAO = "PUBLICAR"
TIPO = {"upload_type": "publication", "publication_type": "book"}
RELACAO = {"relation": "references", "resource_type": "publication-book"}    # de [zenodo].relacionados
PADRAO_DOI = re.compile(r"10\.\d{4,9}/\S+")

TIMEOUT = 120                     # s; leituras, rascunho e metadados
TIMEOUT_ENVIO = 300               # s; envio do PDF e publicacao; configuravel em [zenodo].timeout
ESPERAS = (30, 60, 120)           # s; antes de cada nova tentativa
HTTP_TEMPORARIOS = (502, 503, 504)
CONSULTA_INTERVALO = 60           # s; entre consultas ao estado depois de publicacao sem resposta
CONSULTA_LIMITE = 30 * 60         # s


class ErroZenodo(RuntimeError):
    """Resposta de erro da API ou resposta fora do esperado."""


class ErroTemporario(ErroZenodo):
    """Servidor lento (502, 503, 504, timeout ou conexao interrompida): o pedido pode ter sido executado."""


# ---------------------------------------------------------------- cliente
class _Redirecionamento(urllib.request.HTTPRedirectHandler):
    """Nao repassa o token quando o redirecionamento sai do host original."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        novo = super().redirect_request(req, fp, code, msg, headers, newurl)
        if novo is not None and _origem(novo.full_url) != _origem(req.full_url):
            novo.remove_header("Authorization")
        return novo


def _origem(url: str) -> tuple[str, str]:
    partes = urllib.parse.urlsplit(url)
    return partes.scheme, partes.netloc


def _abrir(req: urllib.request.Request, timeout: float) -> bytes:
    abridor = urllib.request.build_opener(_Redirecionamento)
    with abridor.open(req, timeout=timeout) as resposta:
        return resposta.read()


class Zenodo:
    def __init__(self, token: str = "", somente_leitura: bool = False, abrir=None,
                 timeout: float = TIMEOUT_ENVIO) -> None:
        self._token = token
        self._timeout_envio = timeout
        self.somente_leitura = somente_leitura
        self._abrir = abrir or _abrir

    def pedir(self, metodo: str, caminho: str, corpo: dict | None = None, dados: bytes | None = None,
              timeout: float = TIMEOUT, esperas: tuple = ESPERAS):
        """Faz o pedido e o repete, depois de cada espera, se o servidor estiver lento."""
        for espera in esperas:
            try:
                return self._pedir(metodo, caminho, corpo, dados, timeout)
            except ErroTemporario as erro:
                self._aguardar(erro, espera)
        return self._pedir(metodo, caminho, corpo, dados, timeout)

    @staticmethod
    def _aguardar(erro: ErroTemporario, espera: float) -> None:
        info(f"{erro}")
        info(f"Zenodo lento: nova tentativa em {espera} s")
        time.sleep(espera)

    def _pedir(self, metodo: str, caminho: str, corpo: dict | None, dados: bytes | None, timeout: float):
        if self.somente_leitura and metodo != "GET":
            raise ErroZenodo(f"{metodo} bloqueado: a simulacao so faz leituras")
        url = caminho if "://" in caminho else BASE + caminho
        if _origem(url) != _origem(BASE):
            raise ErroZenodo(f"endereco fora de {BASE} recusado: {url}")
        cabecalhos = {"User-Agent": AGENTE, "Accept": "application/json"}
        if self._token:
            cabecalhos["Authorization"] = f"Bearer {self._token}"
        if corpo is not None:
            dados = json.dumps(corpo).encode()
            cabecalhos["Content-Type"] = "application/json"
        elif dados is not None:
            cabecalhos["Content-Type"] = "application/octet-stream"
        req = urllib.request.Request(url, data=dados, headers=cabecalhos, method=metodo)
        try:
            resposta = self._abrir(req, timeout)
        except urllib.error.HTTPError as erro:
            onde = f"HTTP {erro.code} em {metodo} {urllib.parse.urlsplit(url).path}"
            if erro.code in HTTP_TEMPORARIOS:
                raise ErroTemporario(onde) from None
            raise ErroZenodo(f"{onde}: {erro.read().decode(errors='replace')[:600]}") from None
        except (OSError, http.client.HTTPException) as erro:
            # URLError com DNS ou conexao recusada: o pedido nao chegou ao servidor
            causa = erro.reason if isinstance(erro, urllib.error.URLError) else erro
            onde = f"{metodo} {urllib.parse.urlsplit(url).path}"
            if isinstance(causa, TimeoutError):
                raise ErroTemporario(f"sem resposta em {timeout:g} s em {onde}") from None
            if isinstance(causa, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError,
                                  http.client.HTTPException)):
                raise ErroTemporario(f"conexao interrompida em {onde}: {causa!r}") from None
            raise ErroZenodo(f"rede indisponivel em {onde}: {erro}") from None
        return json.loads(resposta) if resposta.strip() else {}

    # leituras
    def registro_publico(self, rid: int) -> dict:
        return self.pedir("GET", f"/api/records/{rid}")

    def deposito(self, rid: int, **opcoes) -> dict:
        return self.pedir("GET", f"/api/deposit/depositions/{rid}", **opcoes)

    def _rascunho_de(self, deposito: dict, rid: int) -> dict | None:
        """Rascunho apontado por links.latest_draft na resposta de newversion."""
        achado = re.search(r"/(\d+)/?$", (deposito.get("links") or {}).get("latest_draft") or "")
        if not achado or int(achado.group(1)) == rid:
            return None
        rascunho = self.deposito(int(achado.group(1)))
        return None if rascunho.get("submitted") else rascunho

    def rascunho_aberto(self, rid: int) -> dict | None:
        """Rascunho de nova versao do mesmo conjunto; None se nao houver.

        Na leitura do registro publicado, latest_draft aponta para o proprio registro mesmo com
        rascunho aberto; por isso a busca e feita na listagem, pelo conceptrecid.
        """
        conceito = str(self.deposito(rid).get("conceptrecid") or "")
        if not conceito:
            raise ErroZenodo("o registro nao trouxe o conceptrecid")
        consulta = urllib.parse.urlencode({"q": f"conceptrecid:{conceito}", "all_versions": "true", "size": 100})
        abertos = [d for d in self.pedir("GET", f"/api/deposit/depositions?{consulta}")
                   if str(d.get("conceptrecid")) == conceito and d.get("submitted") is False and d.get("id") != rid]
        if len(abertos) > 1:
            raise ErroZenodo("mais de um rascunho aberto: " + ", ".join(str(d["id"]) for d in abertos))
        return self.deposito(abertos[0]["id"]) if abertos else None

    # escritas
    def nova_versao(self, rid: int) -> dict:
        for espera in (*ESPERAS, None):
            try:
                original = self.pedir("POST", f"/api/deposit/depositions/{rid}/actions/newversion", esperas=())
                break
            except ErroTemporario as erro:
                if espera is None:
                    raise
                self._aguardar(erro, espera)
                rascunho = self.rascunho_aberto(rid)     # o pedido sem resposta pode ter criado o rascunho
                if rascunho:
                    return rascunho
        rascunho = self._rascunho_de(original, rid)
        if rascunho is None:
            raise ErroZenodo("a resposta de newversion nao indicou o rascunho da nova versao")
        return rascunho

    def remover_arquivo(self, rascunho: dict, arquivo: dict) -> None:
        caminho = f"/api/deposit/depositions/{rascunho['id']}/files/{arquivo['id']}"
        try:
            self.pedir("DELETE", caminho, esperas=())
        except ErroTemporario as erro:
            self._aguardar(erro, ESPERAS[0])
            # o pedido sem resposta pode ter removido o arquivo
            if any(a.get("id") == arquivo["id"] for a in self.deposito(rascunho["id"]).get("files") or []):
                self.pedir("DELETE", caminho, esperas=ESPERAS[1:])

    def enviar(self, rascunho: dict, nome: str, conteudo: bytes) -> None:
        resposta = self.pedir("PUT", f"{rascunho['links']['bucket']}/{urllib.parse.quote(nome)}", dados=conteudo,
                              timeout=self._timeout_envio)
        if _md5_remoto(resposta) != hashlib.md5(conteudo).hexdigest():
            raise ErroZenodo("o MD5 do arquivo enviado difere do local")

    def atualizar(self, rascunho: dict, metadados: dict) -> dict:
        return self.pedir("PUT", f"/api/deposit/depositions/{rascunho['id']}", corpo={"metadata": metadados})

    def publicar(self, rascunho: dict) -> dict:
        """Um unico pedido: a publicacao e definitiva e nunca e repetida automaticamente."""
        return self.pedir("POST", f"/api/deposit/depositions/{rascunho['id']}/actions/publish",
                          timeout=self._timeout_envio, esperas=())


# ---------------------------------------------------------------- configuracao e PDF
def ler_config(raiz: Path) -> dict:
    cfg = tomllib.loads((raiz / ".pipeline" / "projeto.toml").read_text(encoding="utf-8")).get("zenodo")
    if not cfg:
        falha("secao [zenodo] ausente em .pipeline/projeto.toml")
    rid = cfg.get("record_id")
    if isinstance(rid, bool) or not isinstance(rid, int) or rid <= 0:
        falha("[zenodo].record_id deve ser um inteiro positivo")
    data = str(cfg.get("data") or datetime.date.today().isoformat())
    try:
        if datetime.date.fromisoformat(data).isoformat() != data:
            raise ValueError
    except ValueError:
        falha("[zenodo].data deve estar no formato AAAA-MM-DD")
    pdf = None
    if cfg.get("pdf"):
        try:
            pdf = raiz / validar_caminho_relativo(cfg["pdf"], "[zenodo].pdf")
        except ValueError as erro:
            falha(str(erro))
        if pdf.suffix.lower() != ".pdf":
            falha("[zenodo].pdf deve terminar em .pdf")
    chaves = cfg.get("palavras_chave", [])
    if not isinstance(chaves, list) or not all(isinstance(c, str) and c.strip() for c in chaves):
        falha("[zenodo].palavras_chave deve ser uma lista de textos")
    referencias = cfg.get("referencias")
    if referencias is not None and (not isinstance(referencias, list)
                                    or not all(isinstance(r, str) and r.strip() for r in referencias)):
        falha("[zenodo].referencias deve ser uma lista de textos")
    relacionados = cfg.get("relacionados")
    if relacionados is not None and (not isinstance(relacionados, list) or not all(
            isinstance(d, str) and PADRAO_DOI.fullmatch(d) for d in relacionados)):
        falha("[zenodo].relacionados deve ser uma lista de DOIs, sem https://doi.org/")
    timeout = cfg.get("timeout", TIMEOUT_ENVIO)
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
        falha("[zenodo].timeout deve ser um inteiro positivo, em segundos")
    return {"record_id": rid, "pdf": pdf, "palavras_chave": chaves, "referencias": referencias,
            "relacionados": relacionados, "timeout": timeout,
            "titulo": str(cfg.get("titulo", "")).strip(), "versao": str(cfg.get("versao", "")).strip(),
            "data": data, "data_fixada": bool(cfg.get("data")), "descricao": str(cfg.get("descricao", "")).strip()}


def pdf_contem(conteudo: bytes, doi: str) -> bool:
    """Procura o DOI no PDF, inclusive nos fluxos comprimidos (links do hyperref e metadados)."""
    padrao = re.compile(re.escape(doi.encode()) + rb"(?!\d)")
    if padrao.search(conteudo):
        return True
    for marca in re.finditer(rb"stream\r?\n", conteudo):
        try:
            if padrao.search(zlib.decompressobj().decompress(conteudo[marca.end():])):
                return True
        except zlib.error:
            continue
    return False


def situacao_pdf(cfg: dict, doi: str | None) -> tuple[bytes | None, str]:
    """Conteudo do PDF se estiver pronto para envio; senao None e o motivo."""
    if cfg["pdf"] is None:
        return None, "[zenodo].pdf nao definido no projeto.toml"
    if not cfg["pdf"].is_file():
        return None, f"PDF ainda nao existe: {cfg['pdf'].name}"
    conteudo = cfg["pdf"].read_bytes()
    if not conteudo.startswith(b"%PDF-"):
        return None, f"{cfg['pdf'].name} nao e um PDF"
    if not doi:
        return None, "DOI da nova versao ainda nao reservado"
    if not pdf_contem(conteudo, doi):
        return None, f"{cfg['pdf'].name} nao contem o DOI reservado {doi}"
    return conteudo, f"{cfg['pdf'].name} contem {doi}"


# ---------------------------------------------------------------- metadados e arquivos
def _md5_remoto(arquivo: dict) -> str:
    return str(arquivo.get("checksum", "")).removeprefix("md5:")


def _nome(arquivo: dict) -> str:
    return arquivo.get("filename") or arquivo.get("key") or ""


def desejados(cfg: dict) -> dict:
    campos = {**TIPO, "version": cfg["versao"], "publication_date": cfg["data"], "description": cfg["descricao"]}
    if cfg["palavras_chave"]:
        campos["keywords"] = cfg["palavras_chave"]
    if cfg["titulo"]:
        campos["title"] = cfg["titulo"]
    if cfg.get("referencias") is not None:      # lista vazia e valida: esvazia o campo herdado
        campos["references"] = cfg["referencias"]
    if cfg.get("relacionados") is not None:
        campos["related_identifiers"] = [{"identifier": doi, **RELACAO} for doi in cfg["relacionados"]]
    return campos


def exigir_metadados(cfg: dict) -> None:
    faltam = [k for k in ("versao", "descricao") if not cfg[k]]
    if faltam:
        falha("[zenodo] sem " + " e ".join(faltam) + " no projeto.toml")


def mesclar(atuais: dict, cfg: dict) -> dict:
    """Preserva os demais campos do rascunho. O DOI fica a cargo da reserva do Zenodo."""
    novos = {k: v for k, v in atuais.items() if k not in ("doi", "prereserve_doi", "image_type")}
    # o Zenodo devolve, mas recusa no envio, datas so com o tipo (sem start nem end)
    datas = [d for d in novos.pop("dates", None) or [] if d.get("start") or d.get("end")]
    if datas:
        novos["dates"] = datas
    return {**novos, **desejados(cfg), "prereserve_doi": True}


def normalizar_publico(meta: dict) -> dict:
    tipo = meta.get("resource_type") or {}
    return {**meta, "upload_type": tipo.get("type"), "publication_type": tipo.get("subtype")}


def _texto(valor) -> str:
    if isinstance(valor, list):
        valor = "; ".join(map(_texto, valor))
    elif isinstance(valor, dict):       # related_identifiers; o Zenodo acrescenta scheme, que nao conta
        valor = " ".join(str(valor.get(k) or "") for k in ("relation", "identifier", "resource_type"))
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(valor or ""))).split())


def diferencas(atuais: dict, cfg: dict) -> list[tuple[str, str, str]]:
    return [(k, _texto(atuais.get(k)), _texto(v)) for k, v in desejados(cfg).items()
            if _texto(atuais.get(k)) != _texto(v)]


def doi_reservado(rascunho: dict) -> str:
    reserva = (rascunho.get("metadata") or {}).get("prereserve_doi")
    doi = reserva.get("doi") if isinstance(reserva, dict) else None
    if not doi:
        raise ErroZenodo("o rascunho nao trouxe o prereserve_doi")
    return doi


def pdfs(arquivos: list[dict]) -> list[dict]:
    return [a for a in arquivos if _nome(a).lower().endswith(".pdf")]


def mostrar_diferencas(atuais: dict, cfg: dict) -> None:
    mudancas = diferencas(atuais, cfg)
    for campo, antes, depois in mudancas:
        info(f"{campo}:")
        info(f"  - {antes or '(vazio)'}")
        info(f"  + {depois or '(NAO DEFINIDO no projeto.toml)'}")
    if not mudancas:
        ok("metadados ja iguais")


# ---------------------------------------------------------------- modos
def ler_token() -> str:
    return os.environ.get("ZENODO_TOKEN", "").strip()


def exigir_token() -> str:
    token = ler_token()
    if not token:
        falha("ZENODO_TOKEN ausente; no zsh: read -s 'ZENODO_TOKEN?Token do Zenodo: ' && export ZENODO_TOKEN")
    return token


def simular(cfg: dict, abrir=None) -> None:
    total = 4
    token = ler_token()
    api = Zenodo(token, somente_leitura=True, abrir=abrir, timeout=cfg["timeout"])
    rid = cfg["record_id"]
    etapa(1, total, f"registro {rid}")
    publico = api.registro_publico(rid)
    meta = normalizar_publico(publico["metadata"])
    ok(f"{meta.get('title')} | versao {meta.get('version')} | {publico.get('doi')}")
    versoes = (meta.get("relations") or {}).get("version") or [{}]
    if versoes[0].get("is_last") is False:
        falha("record_id nao e a ultima versao publicada; atualize o projeto.toml")

    etapa(2, total, "rascunho da nova versao")
    rascunho = None
    if token:
        rascunho = api.rascunho_aberto(rid)
        info(f"REUTILIZAR rascunho {rascunho['id']}, DOI {doi_reservado(rascunho)}" if rascunho
             else "CRIAR rascunho (newversion); o DOI sera reservado pelo Zenodo")
    else:
        info("ZENODO_TOKEN ausente: nao e possivel saber se ja ha rascunho aberto; "
             "--rascunho criaria um ou reutilizaria o existente")

    etapa(3, total, "arquivo")
    doi = doi_reservado(rascunho) if rascunho else None
    conteudo, motivo = situacao_pdf(cfg, doi)
    if conteudo is None:
        info(f"NAO ENVIAR: {motivo}")
        info("--rascunho agora so reservaria o DOI, sem mexer em arquivo nem em metadados")
    else:
        info(motivo)
    atuais = pdfs((rascunho or publico).get("files") or [])
    mantido = False
    for arquivo in atuais:
        igual = conteudo is not None and _md5_remoto(arquivo) == hashlib.md5(conteudo).hexdigest() \
            and _nome(arquivo) == cfg["pdf"].name
        mantido = mantido or igual
        quando = "" if conteudo is not None else " (quando o PDF estiver pronto)"
        info(f"MANTER   {_nome(arquivo)}" if igual else f"REMOVER  {_nome(arquivo)}{quando}")
    if cfg["pdf"] and not mantido:
        info(f"ENVIAR   {cfg['pdf'].name}" + ("" if conteudo is not None else " (quando contiver o DOI)"))

    etapa(4, total, "metadados aplicados junto com o PDF")
    mostrar_diferencas(rascunho["metadata"] if rascunho else meta, cfg)
    print("SIMULACAO: nada foi criado, enviado ou alterado no Zenodo.", flush=True)


def rascunhar(cfg: dict, abrir=None) -> None:
    total = 4
    api = Zenodo(exigir_token(), abrir=abrir, timeout=cfg["timeout"])
    rid = cfg["record_id"]
    etapa(1, total, f"rascunho da nova versao do registro {rid}")
    rascunho = api.rascunho_aberto(rid)
    if rascunho:
        ok(f"rascunho {rascunho['id']} reutilizado")
    else:
        rascunho = api.nova_versao(rid)
        ok(f"rascunho {rascunho['id']} criado")
    doi = doi_reservado(rascunho)
    print(f"DOI reservado: {doi}", flush=True)

    etapa(2, total, "PDF local")
    conteudo, motivo = situacao_pdf(cfg, doi)
    if conteudo is None:
        info(motivo)
        print("DOI reservado; nenhum arquivo enviado. Ponha o DOI no .tex, compile e rode --rascunho de novo.",
              flush=True)
        return
    exigir_metadados(cfg)
    ok(motivo)

    etapa(3, total, "arquivo do rascunho")
    md5 = hashlib.md5(conteudo).hexdigest()
    presente = False
    for arquivo in pdfs(rascunho.get("files") or []):
        if _nome(arquivo) == cfg["pdf"].name and _md5_remoto(arquivo) == md5:
            presente = True
            continue
        api.remover_arquivo(rascunho, arquivo)
        info(f"removido  {_nome(arquivo)}")
    if presente:
        ok("PDF identico ja estava no rascunho")
    else:
        api.enviar(rascunho, cfg["pdf"].name, conteudo)
        ok(f"enviado {cfg['pdf'].name} ({len(conteudo)} bytes, MD5 conferido)")

    etapa(4, total, "metadados")
    mostrar_diferencas(rascunho["metadata"], cfg)
    api.atualizar(rascunho, mesclar(rascunho["metadata"], cfg))
    final = api.deposito(rascunho["id"])
    if doi_reservado(final) != doi:
        falha(f"o DOI reservado mudou para {doi_reservado(final)}; nao publique")
    problemas = conferir(final, cfg, md5)
    if problemas:
        falha("rascunho diferente do esperado: " + "; ".join(problemas))
    ok("rascunho conferido")
    print(f"DOI reservado: {doi}\nConfira antes de publicar: {BASE}/uploads/{rascunho['id']}", flush=True)


def conferir(rascunho: dict, cfg: dict, md5: str) -> list[str]:
    arquivos = pdfs(rascunho.get("files") or [])
    problemas = []
    if [(_nome(a), _md5_remoto(a)) for a in arquivos] != [(cfg["pdf"].name, md5)]:
        problemas.append("o PDF do rascunho nao e exatamente o PDF local")
    for campo, _, _ in diferencas(rascunho["metadata"], cfg):
        if campo != "publication_date" or cfg["data_fixada"]:
            problemas.append(f"campo {campo} difere do projeto.toml")
    return problemas


def aguardar_publicacao(api: Zenodo, rid: int) -> dict:
    """Depois de publicacao sem resposta, consulta o estado do deposito ate done ou o fim do prazo."""
    minutos = CONSULTA_LIMITE // 60
    info(f"a publicacao pode ter sido aceita; consulta do estado a cada {CONSULTA_INTERVALO} s por ate {minutos} min")
    estado = None
    inicio = time.monotonic()
    while time.monotonic() - inicio < CONSULTA_LIMITE:
        time.sleep(CONSULTA_INTERVALO)
        try:
            deposito = api.deposito(rid, timeout=CONSULTA_INTERVALO, esperas=())
        except ErroTemporario as erro:
            info(f"estado nao lido: {erro}")
            continue
        estado = deposito.get("state")
        info(f"estado: {estado}")
        if estado == "done":
            return deposito
        if estado == "error":
            break
    falha(f"publicacao nao confirmada; ultimo estado lido: {estado or 'nenhum'}. O pedido nao foi repetido. "
          f"Confira {BASE}/uploads/{rid} e rode --simular antes de decidir por novo --publicar")


def publicar(cfg: dict, abrir=None) -> None:
    total = 3
    api = Zenodo(exigir_token(), abrir=abrir, timeout=cfg["timeout"])
    exigir_metadados(cfg)
    etapa(1, total, "conferencia do rascunho")
    rascunho = api.rascunho_aberto(cfg["record_id"])
    if rascunho is None:
        falha("nao ha rascunho aberto; rode --rascunho antes")
    doi = doi_reservado(rascunho)
    conteudo, motivo = situacao_pdf(cfg, doi)
    if conteudo is None:
        falha(motivo)
    problemas = conferir(rascunho, cfg, hashlib.md5(conteudo).hexdigest())
    if problemas:
        falha("; ".join(problemas) + "; rode --rascunho de novo")
    meta = rascunho["metadata"]
    info(f"titulo : {meta.get('title')}")
    info(f"versao : {meta.get('version')} | data: {meta.get('publication_date')} | tipo: Book")
    for arquivo in rascunho.get("files") or []:
        info(f"arquivo: {_nome(arquivo)}")
    ok(doi)

    etapa(2, total, "confirmacao (a publicacao no Zenodo e definitiva)")
    if not sys.stdin.isatty():
        falha("a confirmacao precisa ser digitada em um terminal")
    if input(f"      digite {CONFIRMACAO} para publicar {doi}: ").strip() != CONFIRMACAO:
        falha("confirmacao nao recebida")

    etapa(3, total, "publicacao")
    try:
        publicado = api.publicar(rascunho)
    except ErroTemporario as erro:
        info(f"{erro}")
        aguardar_publicacao(api, rascunho["id"])
    else:
        if not publicado.get("submitted"):
            falha("o Zenodo nao confirmou a publicacao; confira no site")
    ok(f"{BASE}/records/{rascunho['id']} | DOI {doi}")
    print(f"CONCLUIDO. DOI: https://doi.org/{doi}\n"
          f"Para a proxima versao, use record_id = {rascunho['id']} no projeto.toml.", flush=True)


# ---------------------------------------------------------------- entrada
def main(argv: list[str] | None = None, abrir=None) -> int:
    parser = argparse.ArgumentParser(prog="publicar_zenodo", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    modo = parser.add_mutually_exclusive_group(required=True)
    modo.add_argument("--simular", dest="acao", action="store_const", const=simular)
    modo.add_argument("--rascunho", dest="acao", action="store_const", const=rascunhar)
    modo.add_argument("--publicar", dest="acao", action="store_const", const=publicar)
    parser.add_argument("nome", nargs="?", help="instancia; padrao: a da pasta atual")
    args = parser.parse_args(argv)
    try:
        nome, raiz = resolver_instancia(args.nome)
        print(f"instancia {nome}: {raiz}", flush=True)
        args.acao(ler_config(raiz), abrir=abrir)
    except Parou as parada:
        return int(parada.code or 1)
    except (ErroZenodo, OSError, tomllib.TOMLDecodeError) as erro:
        print(f"      FALHA: {erro}\nPAROU: confira o estado com --simular.", flush=True)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nPAROU: interrompido pelo usuario.")
        return 130
    return 0
