"""Comandos de terminal sync_overleaf e patch_overleaf (v0.1.5).

sync_overleaf  [NOME]              publica no Overleaf as saidas novas do Drive, com conferencia em cada etapa
sync_overleaf  --procurar          procura de novo no Drive todas as instancias
patch_overleaf ARQ.py [NOME]       aplica no Overleaf um patch de texto (.tex), simulando antes

Instancia = pasta do Drive com sincronizar.py e .pipeline/projeto.toml. Sem NOME, usa a instancia
da pasta atual ou mostra o menu com as instancias registradas em
~/.config/overleaf_drive_sync/instancias.json (montado na primeira vez por uma busca no Drive).

O token do Overleaf nunca e gravado: vem de OVERLEAF_GIT_TOKEN, do cache de credenciais do git
ou e pedido uma vez, de forma oculta.

Variaveis opcionais: GOOGLE_DRIVE_ROOT (padrao ~/GoogleDrive ou /content/drive/MyDrive),
RCLONE_REMOTE (padrao gdrive:), RCLONE_MOUNT_SERVICE (padrao rclone-gdrive.service),
OVERLEAF_GIT_BASE (padrao https://git.overleaf.com; usado nos testes).
"""
from __future__ import annotations

import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

# Pastas que a busca de instancias nao percorre (backups, arquivo morto, rodadas de modelo, caches).
PULAR = ("00_BACKUP", "00_backup", "99_ARQUIVO", "99_OPERACIONAL", "03_RODADAS", "RODADAS",
         ".git", "node_modules", "__pycache__", ".Trash", "Lixeira")
SISTEMA = {"desktop.ini", "thumbs.db", "ehthumbs.db", ".ds_store"}
SUFIXO_TOML = "/.pipeline/projeto.toml"


class Parou(SystemExit):
    """Interrompe o comando depois de uma etapa com falha."""


# ---------------------------------------------------------------- ambiente
def raiz_drive() -> Path:
    variavel = os.environ.get("GOOGLE_DRIVE_ROOT")
    if variavel:
        return Path(variavel).expanduser()
    for candidato in (Path.home() / "GoogleDrive", Path("/content/drive/MyDrive")):
        if candidato.is_dir():
            return candidato
    return Path.home() / "GoogleDrive"


def remoto() -> str:
    return os.environ.get("RCLONE_REMOTE", "gdrive:")


def servico_montagem() -> str:
    return os.environ.get("RCLONE_MOUNT_SERVICE", "rclone-gdrive.service")


def base_git() -> str:
    return os.environ.get("OVERLEAF_GIT_BASE", "https://git.overleaf.com").rstrip("/")


def arquivo_registro() -> Path:
    return Path.home() / ".config" / "overleaf_drive_sync" / "instancias.json"


# ---------------------------------------------------------------- saida
def etapa(n: int, total: int, texto: str) -> None:
    print(f"[{n}/{total}] {texto}", flush=True)


def ok(texto: str = "") -> None:
    print(f"      OK {texto}".rstrip(), flush=True)


def info(texto: str) -> None:
    print(f"      {texto}", flush=True)


def falha(texto: str, log: str | Path | None = None) -> None:
    print(f"      FALHA: {texto}", flush=True)
    if log and Path(log).exists():
        print("      ultimas linhas do log:")
        for linha in Path(log).read_text(errors="replace").splitlines()[-15:]:
            print(f"        {linha}")
        print(f"      log completo: {log}")
    print("PAROU: nada mais foi feito depois desta etapa.", flush=True)
    raise Parou(1)


def slug(nome: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", nome)


# ---------------------------------------------------------------- instancias
def eh_instancia(pasta: Path) -> bool:
    return (pasta / "sincronizar.py").is_file() and (pasta / ".pipeline" / "projeto.toml").is_file()


def nome_da_instancia(pasta: Path) -> str:
    try:
        cfg = tomllib.loads((pasta / ".pipeline" / "projeto.toml").read_text(encoding="utf-8"))
        nome = str(cfg.get("projeto", {}).get("nome", "")).strip()
    except (OSError, tomllib.TOMLDecodeError):
        nome = ""
    return (nome or pasta.name).upper()


def salvar_registro(reg: dict[str, str]) -> None:
    arq = arquivo_registro()
    arq.parent.mkdir(parents=True, exist_ok=True)
    arq.write_text(json.dumps(dict(sorted(reg.items())), indent=2, ensure_ascii=False), encoding="utf-8")


def registrar(reg: dict[str, str], pasta: Path) -> str:
    rel = pasta.relative_to(raiz_drive()).as_posix()
    for nome, caminho in reg.items():
        if caminho == rel:
            return nome
    base = nome = nome_da_instancia(pasta)
    i = 2
    while nome in reg:
        nome, i = f"{base}_{i}", i + 1
    reg[nome] = rel
    salvar_registro(reg)
    return nome


def listar_tomls_rclone() -> list[str] | None:
    filtros: list[str] = []
    for pasta in PULAR:
        filtros += ["--exclude", f"**/{pasta}/**"]
    filtros += ["--include", f"**{SUFIXO_TOML}"]
    try:
        r = subprocess.run(["rclone", "lsf", "-R", "--fast-list", "--files-only", *filtros, remoto()],
                           capture_output=True, text=True, timeout=1800)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return r.stdout.splitlines() if r.returncode == 0 else None


def listar_tomls_montagem(drive: Path, profundidade_max: int = 8) -> list[str]:
    achados = []
    for atual, dirs, _ in os.walk(drive):
        atual = Path(atual)
        if eh_instancia(atual):
            achados.append(atual.relative_to(drive).as_posix() + SUFIXO_TOML)
            dirs[:] = []
            continue
        if len(atual.relative_to(drive).parts) >= profundidade_max:
            dirs[:] = []
            continue
        dirs[:] = [d for d in dirs if d not in PULAR and not d.startswith(".")]
    return achados


def procurar_instancias() -> dict[str, str]:
    drive = raiz_drive()
    t0 = time.time()
    info("procurando instancias no Drive pelo rclone (listagem em lote)...")
    tomls = listar_tomls_rclone()
    if tomls is None:
        info(f"rclone indisponivel; percorrendo {drive} pasta a pasta (pode demorar)...")
        tomls = listar_tomls_montagem(drive)
    reg: dict[str, str] = {}
    for linha in sorted(tomls):
        if linha.endswith(SUFIXO_TOML):
            pasta = drive / linha[: -len(SUFIXO_TOML)]
            if eh_instancia(pasta):
                registrar(reg, pasta)
    salvar_registro(reg)
    info(f"{len(reg)} instancias em {time.time() - t0:.0f} s; registro em {arquivo_registro()}")
    return reg


def carregar_registro() -> dict[str, str]:
    arq = arquivo_registro()
    if not arq.is_file():
        return procurar_instancias()
    reg = json.loads(arq.read_text(encoding="utf-8"))
    vivos = {k: v for k, v in reg.items() if eh_instancia(raiz_drive() / v)}
    if vivos != reg:
        salvar_registro(vivos)
    return vivos


def resolver_instancia(nome: str | None) -> tuple[str, Path]:
    drive = raiz_drive()
    reg = carregar_registro()
    if nome:
        alvo = nome.upper()
        for k, v in reg.items():
            if alvo in (k, Path(v).name.upper()):
                return k, drive / v
        falha(f"instancia '{nome}' nao registrada; conhecidas: {', '.join(sorted(reg)) or 'nenhuma'} "
              "(sync_overleaf --procurar atualiza a lista)")
    aqui = Path.cwd().resolve()
    drive_res = drive.resolve()
    for pasta in (aqui, *aqui.parents):
        if pasta == drive_res or drive_res not in pasta.parents:
            break
        if eh_instancia(pasta):
            return registrar(reg, drive / pasta.relative_to(drive_res)), pasta
    if not reg:
        falha("nenhuma instancia encontrada no Drive; crie uma com criar_projeto.py")
    nomes = sorted(reg)
    for i, k in enumerate(nomes, 1):
        info(f"{i}) {k:<28} {reg[k]}")
    resposta = input("      instancia [1]: ").strip() or "1"
    if not resposta.isdigit() or not 1 <= int(resposta) <= len(nomes):
        falha(f"opcao '{resposta}' invalida")
    escolhido = nomes[int(resposta) - 1]
    return escolhido, drive / reg[escolhido]


def carregar(nome: str, raiz: Path) -> dict:
    toml = raiz / ".pipeline" / "projeto.toml"
    if not eh_instancia(raiz):
        falha(f"sincronizar.py ou .pipeline/projeto.toml ausente em {raiz}")
    cfg = tomllib.loads(toml.read_text(encoding="utf-8"))
    pasta_outputs = cfg["drive"]["pasta_outputs"]
    return {
        "nome": nome,
        "raiz": raiz,
        "id": cfg["overleaf"]["project_id"],
        "pasta_outputs": pasta_outputs,
        "local_outputs": raiz_drive() / pasta_outputs,
        "origem": cfg["publicacao"]["origem"],
        "recursivo": bool(cfg.get("sincronizacao", {}).get("recursivo", True)),
    }


# ---------------------------------------------------------------- hashes
def md5(arquivo: Path) -> str:
    h = hashlib.md5()
    with open(arquivo, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def hashes_locais(pasta: Path, recursivo: bool) -> dict[str, str]:
    pasta = Path(pasta)
    if not pasta.is_dir():
        return {}
    arquivos = pasta.rglob("*") if recursivo else pasta.iterdir()
    return {a.relative_to(pasta).as_posix(): md5(a) for a in arquivos
            if a.is_file() and a.name.lower() not in SISTEMA and ".git" not in a.relative_to(pasta).parts}


def hashes_nuvem(pasta_rel: str, recursivo: bool) -> dict[str, str] | None:
    cmd = ["rclone", "lsjson", "--hash", "--files-only", f"{remoto()}{pasta_rel}"]
    if recursivo:
        cmd.insert(2, "-R")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    return {e["Path"]: (e.get("Hashes") or {}).get("md5", "") for e in json.loads(r.stdout)
            if e["Name"].lower() not in SISTEMA}


def comparar(fonte: dict[str, str], alvo: dict[str, str]) -> tuple[list[str], list[str]]:
    novos = sorted(k for k in fonte if k not in alvo)
    mudados = sorted(k for k in fonte if k in alvo and fonte[k] != alvo[k])
    return novos, mudados


# ---------------------------------------------------------------- credencial e git
def obter_token() -> tuple[str, str]:
    token = os.environ.get("OVERLEAF_GIT_TOKEN", "").strip()
    if token:
        return token, "da variavel OVERLEAF_GIT_TOKEN"
    host = base_git().split("://", 1)[-1].split("/", 1)[0]
    pedido = f"protocol=https\nhost={host}\nusername=git\n\n"
    r = subprocess.run(["git", "credential", "fill"], input=pedido, capture_output=True, text=True)
    campos = dict(linha.split("=", 1) for linha in r.stdout.splitlines() if "=" in linha)
    token = campos.get("password", "")
    if r.returncode != 0 or not token:
        token = getpass.getpass("      Token do Overleaf (nao aparece na tela): ").strip()
        campos = {"protocol": "https", "host": host, "username": "git", "password": token}
        origem = "digitado agora"
    else:
        origem = "do cache de credenciais"
    if not token:
        falha("token vazio")
    aprovar = "".join(f"{k}={v}\n" for k, v in campos.items()) + "\n"
    subprocess.run(["git", "credential", "approve"], input=aprovar, capture_output=True, text=True)
    return token, origem


class Askpass:
    """GIT_ASKPASS temporario que le o token do ambiente; o token nunca vai para disco."""

    def __init__(self, token: str) -> None:
        self.dir = tempfile.mkdtemp(prefix="askpass_")
        self.arq = Path(self.dir) / "askpass.sh"
        self.arq.write_text('#!/bin/sh\ncase "$1" in *sername*) echo git ;; '
                            '*) printf "%s\\n" "$OVERLEAF_GIT_TOKEN" ;; esac\n')
        self.arq.chmod(0o700)
        self.env = {**os.environ, "OVERLEAF_GIT_TOKEN": token, "GIT_ASKPASS": str(self.arq),
                    "GIT_TERMINAL_PROMPT": "0"}

    def fechar(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


def git(args: list[str], cwd, env, log=None) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True)
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"$ git {' '.join(args)}\n{r.stdout}{r.stderr}\n")
    return r


def clonar(inst: dict, destino: Path, env, log) -> bool:
    shutil.rmtree(destino, ignore_errors=True)
    r = git(["clone", "-q", f"{base_git()}/{inst['id']}", str(destino)], tempfile.gettempdir(), env, log)
    return r.returncode == 0


def rodar(cmd: list[str], cwd, env, log) -> tuple[int, str]:
    with open(log, "w", encoding="utf-8") as f:
        r = subprocess.run(cmd, cwd=cwd, env=env, stdout=f, stderr=subprocess.STDOUT, text=True)
    return r.returncode, Path(log).read_text(errors="replace")


# ---------------------------------------------------------------- sync_overleaf
def garantir_drive_em_dia(inst: dict) -> dict[str, str]:
    nuvem = hashes_nuvem(inst["pasta_outputs"], inst["recursivo"])
    if nuvem is None:
        info("AVISO: rclone sem acesso ao remoto; conferencia nuvem x montagem pulada")
        return hashes_locais(inst["local_outputs"], inst["recursivo"])
    novos = mudados = []
    for tentativa in (1, 2):
        local = hashes_locais(inst["local_outputs"], inst["recursivo"])
        novos, mudados = comparar(nuvem, local)
        if not novos and not mudados:
            ok(f"{len(nuvem)} arquivos iguais na nuvem e na montagem")
            return local
        if tentativa == 1:
            info(f"montagem desatualizada ({len(novos)} ausentes, {len(mudados)} diferentes); "
                 f"reiniciando {servico_montagem()}")
            os.chdir(tempfile.gettempdir())
            subprocess.run(["systemctl", "--user", "restart", servico_montagem()], capture_output=True)
            for _ in range(30):
                time.sleep(2)
                if inst["local_outputs"].is_dir():
                    break
            info("se o terminal estava dentro do Drive, de 'cd' de novo depois")
    falha("a montagem ainda nao ve as saidas novas; espere o gravador terminar e rode de novo: "
          + ", ".join((novos + mudados)[:6]))
    return {}


def cmd_sync(nome: str | None) -> None:
    total = 7
    nome, raiz = resolver_instancia(nome)
    etapa(1, total, f"instancia {nome}")
    inst = carregar(nome, raiz)
    ok(str(raiz))
    tmp = Path(tempfile.gettempdir())
    logbase = tmp / f"sync_overleaf_{slug(nome)}"

    etapa(2, total, "saidas ja chegaram a montagem do Drive (nuvem x montagem)")
    drive = garantir_drive_em_dia(inst)
    if not drive:
        falha(f"nenhum arquivo em {inst['local_outputs']}")

    etapa(3, total, "credencial do Overleaf")
    token, origem = obter_token()
    ap = Askpass(token)
    ok(origem)
    try:
        etapa(4, total, "o que vai mudar no Overleaf")
        clone = tmp / f"ol_{slug(nome)}_conferencia"
        if not clonar(inst, clone, ap.env, f"{logbase}_git.log"):
            falha("clone do Overleaf falhou (token ou rede)", f"{logbase}_git.log")
        antes = hashes_locais(clone / inst["origem"], inst["recursivo"])
        novos, mudados = comparar(drive, antes)
        if not novos and not mudados:
            ok("Overleaf ja tem todas as saidas; nada a publicar")
            shutil.rmtree(clone, ignore_errors=True)
            return
        for k in novos:
            info(f"NOVO       {k}")
        for k in mudados:
            info(f"ATUALIZAR  {k}")
        ok(f"{len(novos)} novos, {len(mudados)} atualizados")

        etapa(5, total, "simulacao (sincronizar.py --simular)")
        rc, _ = rodar([sys.executable, "sincronizar.py", "--simular"], raiz, ap.env, f"{logbase}_simular.log")
        if rc != 0:
            falha(f"simulacao terminou com codigo {rc}", f"{logbase}_simular.log")
        ok()

        etapa(6, total, "publicacao (sincronizar.py)")
        rc, saida = rodar([sys.executable, "sincronizar.py"], raiz, ap.env, f"{logbase}_publicar.log")
        if rc != 0:
            falha(f"publicacao terminou com codigo {rc}", f"{logbase}_publicar.log")
        ok("commit e push feitos" if "atualizado com sucesso" in saida else "")

        etapa(7, total, "conferencia no Overleaf")
        if not clonar(inst, clone, ap.env, f"{logbase}_git.log"):
            falha("novo clone do Overleaf falhou", f"{logbase}_git.log")
        depois = hashes_locais(clone / inst["origem"], inst["recursivo"])
        faltam = [k for k in novos + mudados if depois.get(k) != drive[k]]
        shutil.rmtree(clone, ignore_errors=True)
        if faltam:
            falha("arquivos ainda diferentes no Overleaf: " + ", ".join(faltam), f"{logbase}_publicar.log")
        ok(f"{len(novos) + len(mudados)} arquivos identicos ao Drive")
    finally:
        ap.fechar()
    print(f"CONCLUIDO. Recompile: https://www.overleaf.com/project/{inst['id']}", flush=True)


# ---------------------------------------------------------------- patch_overleaf
def cmd_patch(arquivo: str, nome: str | None) -> None:
    total = 5
    arq = Path(arquivo).resolve()
    if not arq.is_file():
        falha(f"patch {arq} nao encontrado")
    linhas = arq.read_text(encoding="utf-8").splitlines()
    mensagem = next((l.lstrip("# ").strip() for l in linhas[1:4] if l.startswith("#")), f"Patch {arq.stem}")
    nome, raiz = resolver_instancia(nome)
    inst = carregar(nome, raiz)
    tmp = Path(tempfile.gettempdir())
    logbase = tmp / f"patch_overleaf_{slug(nome)}"
    clone = tmp / f"ol_{slug(nome)}"

    etapa(1, total, f"clone atualizado do Overleaf ({nome})")
    token, origem = obter_token()
    ap = Askpass(token)
    try:
        if not clonar(inst, clone, ap.env, f"{logbase}_git.log"):
            falha("clone do Overleaf falhou (token ou rede)", f"{logbase}_git.log")
        cabeca = git(["log", "-1", "--format=%h %cd", "--date=format:%d/%m %H:%M"], clone, ap.env).stdout.strip()
        ok(f"{cabeca} (credencial {origem})")

        etapa(2, total, f"simulacao do patch {arq.name}")
        rc, saida = rodar([sys.executable, str(arq)], clone, ap.env, f"{logbase}_simular.log")
        for linha in saida.strip().splitlines():
            info(linha)
        if rc != 0 or "SIMULACAO OK" not in saida:
            falha("simulacao nao passou; nada foi gravado", f"{logbase}_simular.log")

        etapa(3, total, "aplicacao")
        rc, saida = rodar([sys.executable, str(arq), "--aplicar"], clone, ap.env, f"{logbase}_aplicar.log")
        if rc != 0 or "APLICADO" not in saida:
            falha("aplicacao falhou", f"{logbase}_aplicar.log")
        for linha in git(["diff", "--stat"], clone, ap.env).stdout.strip().splitlines():
            info(linha)
        ok()

        etapa(4, total, f"commit e push: {mensagem}")
        git(["add", "-A"], clone, ap.env, f"{logbase}_git.log")
        if git(["commit", "-qm", mensagem], clone, ap.env, f"{logbase}_git.log").returncode != 0:
            falha("commit falhou (nenhuma mudanca?)", f"{logbase}_git.log")
        if git(["push", "-q"], clone, ap.env, f"{logbase}_git.log").returncode != 0:
            falha("push recusado (alguem editou o Overleaf agora?); rode de novo", f"{logbase}_git.log")
        ok()

        etapa(5, total, "conferencia no Overleaf")
        git(["fetch", "-q"], clone, ap.env, f"{logbase}_git.log")
        local = git(["rev-parse", "HEAD"], clone, ap.env).stdout.strip()
        remoto_head = git(["rev-parse", "@{u}"], clone, ap.env).stdout.strip()
        if not local or local != remoto_head:
            falha("o Overleaf nao esta no commit enviado", f"{logbase}_git.log")
        ok(f"Overleaf em {local[:7]}")
    finally:
        ap.fechar()
    print(f"CONCLUIDO. Recompile: https://www.overleaf.com/project/{inst['id']}", flush=True)


# ---------------------------------------------------------------- entrada
def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        if not argv or argv[0] not in ("sync", "patch"):
            print(__doc__)
            return 2
        if argv[0] == "sync" and argv[1:2] == ["--procurar"]:
            reg = procurar_instancias()
            for k in sorted(reg):
                info(f"{k:<28} {reg[k]}")
        elif argv[0] == "sync":
            cmd_sync(argv[1] if len(argv) > 1 else None)
        else:
            if len(argv) < 2:
                print("uso: patch_overleaf ARQUIVO_DO_PATCH.py [NOME_DA_INSTANCIA]")
                return 2
            cmd_patch(argv[1], argv[2] if len(argv) > 2 else None)
    except Parou as parada:
        return int(parada.code or 1)
    except KeyboardInterrupt:
        print("\nPAROU: interrompido pelo usuario.")
        return 130
    return 0
