# overleaf-drive-sync

[Português](#português) | [English](#english)

## Português

Automação portátil entre Google Drive, outputs científicos e o Git Bridge do Overleaf.

O sistema transfere produtos gerados por pipelines científicos para projetos LaTeX sem cópia manual e sem permitir que um arquivo `.tex` local antigo sobrescreva uma edição mais recente feita no Overleaf.

### Arquitetura

O Overleaf é a fonte oficial do texto. A pasta de outputs é a fonte oficial dos produtos científicos.

Em cada sincronização:

1. o projeto mais recente é clonado do Overleaf;
2. o texto remoto é copiado para a pasta raiz no Drive;
3. todo o conteúdo da pasta de outputs é copiado;
4. somente os outputs são enviados ao Overleaf;
5. commit e push ocorrem apenas quando existem alterações.

### Recursos

- assistente interativo para criação de projetos;
- detecção automática do Google Drive;
- caminhos portáteis entre Linux e Google Colab;
- configuração gerada sem edição manual;
- cópia de arquivos ocultos e subdiretórios;
- comparação por tamanho e SHA-256;
- execução idempotente e modo de simulação;
- token fora do código e do TOML;
- suporte aos Secrets do Google Colab;
- clone Git sempre temporário.

### Requisitos

- Python 3.11 ou superior;
- Git;
- Google Drive montado;
- conta Overleaf com acesso ao Git Bridge;
- token Git do Overleaf.

O programa utiliza somente a biblioteca padrão do Python.

### Instalação

Clone o repositório fora do Drive montado por Rclone:

```bash
git clone https://github.com/diasvinicius99/overleaf-drive-sync.git
cd overleaf-drive-sync
```

### Criar um projeto

```bash
python3 criar_projeto.py
```

O assistente pergunta a raiz do Drive, nome e pasta do projeto, pasta de outputs, arquivo LaTeX principal, identidade Git e URL do Overleaf. A configuração é gerada automaticamente.

Quando o projeto ainda não existe no Overleaf, o assistente:

1. cria a pasta raiz;
2. instala a automação;
3. cria um `main.tex` inicial;
4. gera `CRIAR_PROJETO_OVERLEAF.zip`;
5. aguarda o upload em `New Project → Upload Project`;
6. solicita a URL criada;
7. extrai o `project_id`;
8. remove o ZIP temporário.

Essa é a única inicialização manual obrigatória por projeto.

### Sincronização cotidiana

Na pasta raiz gerada:

```bash
python3 sincronizar.py --simular                    # simulação
python3 sincronizar.py                              # sincronização real
python3 sincronizar.py --somente-copiar             # só copia os outputs para a pasta raiz
python3 sincronizar.py --somente-copiar --simular   # simulação dessa cópia
```

### Comandos de terminal

Em Linux e macOS, três comandos executam o fluxo cotidiano com conferência em cada etapa, sem entrar na pasta do projeto. Para criá-los, execute uma vez, no clone deste repositório:

```bash
python3 instalar_comandos.py
```

O instalador grava um bloco delimitado no `~/.zshrc` ou no `~/.bashrc`; execuções repetidas substituem o bloco.

Publicar no Overleaf as saídas novas, depois que o código terminar de gravá-las:

```bash
sync_overleaf [NOME]
```

As etapas são: escolha da instância; conferência de que a montagem do Drive já mostra as saídas da nuvem (com Rclone, a montagem é reiniciada quando desatualizada); credencial; lista do que muda; simulação; publicação; e conferência, arquivo a arquivo, no Overleaf. Qualquer falha interrompe o comando e mostra o final do log.

Aplicar no Overleaf uma alteração de texto descrita por um patch:

```bash
patch_overleaf ARQUIVO_DO_PATCH.py [NOME]
```

O patch é um script Python executado dentro de um clone novo do Overleaf: sem argumentos, simula e imprime `SIMULACAO OK`; com `--aplicar`, grava e imprime `APLICADO`. A primeira linha de comentário vira a mensagem do commit. O comando simula, aplica, faz commit e push e confere o commit no Overleaf.

Sem `NOME`, os comandos usam a instância da pasta atual ou mostram um menu com as instâncias registradas em `~/.config/overleaf_drive_sync/instancias.json`. O registro é montado na primeira execução por uma busca no Drive (Rclone com `--fast-list` ou, sem Rclone, percurso da montagem), que ignora `00_BACKUP`, `99_ARQUIVO`, `99_OPERACIONAL` e pastas de rodadas. Para refazer a busca:

```bash
sync_overleaf --procurar
```

Variáveis opcionais: `GOOGLE_DRIVE_ROOT`, `RCLONE_REMOTE` (padrão `gdrive:`) e `RCLONE_MOUNT_SERVICE` (padrão `rclone-gdrive.service`).

### Nova versão no Zenodo

```bash
publicar_zenodo --simular  [NOME]   # só leitura: mostra o que mudaria
publicar_zenodo --rascunho [NOME]   # abre ou reutiliza o rascunho e imprime o DOI reservado
publicar_zenodo --publicar [NOME]   # publica, depois de conferência e confirmação digitada
```

O fluxo usa `--rascunho` duas vezes: a primeira reserva o DOI; com o DOI no `.tex` e o PDF compilado, a segunda troca o PDF do rascunho e atualiza versão, data, descrição e tipo (Book). Enquanto o PDF não existir ou não contiver o DOI reservado, nenhum arquivo é enviado. A publicação é definitiva.

A configuração fica em `.pipeline/projeto.toml`. Somente `record_id`, a última versão publicada, é exigido para reservar o DOI; sem `data`, vale o dia da execução; sem `palavras_chave`, `titulo`, `referencias` ou `relacionados`, ficam os da versão anterior (`referencias = []` e `relacionados = []` esvaziam o campo). `relacionados` lista DOIs de outros livros, gravados em Related works com a relação "references":

```toml
[zenodo]
record_id = 1234567
pdf = "04_ESCRITA/Livro.pdf"
versao = "1.1"
data = "2026-12-31"
descricao = "<p>...</p>"
palavras_chave = ["...", "..."]
titulo = "..."
referencias = ["..."]
relacionados = ["10.5281/zenodo.1234567"]
timeout = 300
```

`timeout`, em segundos, vale para o envio do PDF e para a publicação (padrão: 300). Com o Zenodo lento (HTTP 502, 503, 504, timeout ou conexão interrompida), leituras, rascunho e metadados são tentados mais três vezes, após 30, 60 e 120 s. A publicação nunca é repetida: o comando consulta o estado do depósito a cada 60 s por até 30 min e, sem confirmação, para com aviso.

O token é lido somente da variável `ZENODO_TOKEN` (escopos `deposit:write` e `deposit:actions`) e nunca é gravado.

### Token do Overleaf

O token nunca é gravado no código nem em `projeto.toml`. Ele é lido da variável `OVERLEAF_GIT_TOKEN`, do cache de credenciais do Git ou, se não estiver disponível, solicitado de forma oculta.

Não grave tokens em notebooks, URLs, histórico do terminal ou arquivos versionados. Revogue imediatamente qualquer token exposto.

### Google Colab

Crie um Secret chamado `OVERLEAF_GIT_TOKEN` e monte o Drive na primeira célula:

```python
from google.colab import drive
drive.mount("/content/drive")
```

Clone ou atualize este repositório em `/content`, não dentro do Drive. Para executar o assistente e sincronizar uma instância existente:

```python
%run /content/overleaf-drive-sync/criar_projeto.py
%run /content/drive/MyDrive/CAMINHO_DO_PROJETO/sincronizar.py --simular
```

O executável procura o token automaticamente em `google.colab.userdata`.

### Idempotência e segurança

- arquivos idênticos não são regravados;
- somente arquivos novos ou alterados são copiados;
- nenhum commit é criado quando o Overleaf já está atualizado;
- execuções interrompidas são corrigidas na passagem seguinte;
- arquivos antigos não são apagados no modo incremental;
- o clone Git é sempre temporário;
- `.git` nunca é mantido no Google Drive;
- somente `[publicacao].origem` é enviado ao Overleaf;
- metadados do sistema (`desktop.ini`, `Thumbs.db`, `.DS_Store`) são ignorados em qualquer nível;
- o token é entregue ao Git por `GIT_ASKPASS` temporário.

### Estrutura gerada

```text
PASTA_RAIZ/
├── main.tex
├── figuras/
├── sincronizar.py
└── .pipeline/
    ├── projeto.toml
    └── overleaf_drive_sync/
```

### Testes

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

A suíte cobre configuração, caminhos, arquivos ocultos, subdiretórios, SHA-256, idempotência, simulação, preservação do texto remoto, publicação exclusiva dos outputs, Git remoto descartável, geração de projetos e os comandos de terminal.

### Estado

Versão atual: `0.1.6` (alfa). O fluxo completo foi validado em Linux, com Google Drive montado por Rclone, e em Windows, com Google Drive para Desktop, em projetos reais do Overleaf.

No Windows, a raiz do Drive (`G:\Meu Drive`) não é detectada automaticamente; defina-a na sessão antes de executar. Para que o token seja solicitado pela própria rotina, e não por uma janela do Git Credential Manager, defina também `GCM_INTERACTIVE`:

```powershell
$env:GOOGLE_DRIVE_ROOT = "G:\Meu Drive"
$env:GCM_INTERACTIVE = "never"
```

Arquitetura, decisões, histórico de versões e tutorial: [docs/RELATORIO_TECNICO.md](docs/RELATORIO_TECNICO.md).

### Autor

Vinícius José Dias, Programa de Pós-Graduação em Oceanografia (PPGOceano/UFSC).

### Licença

Código distribuído sob a licença MIT. Copyright © 2026 Vinícius José Dias. Ver [`LICENSE`](LICENSE).

## English

Portable automation between Google Drive, scientific outputs and the Overleaf Git Bridge. Commands, options and messages are in Portuguese.

The system moves products generated by scientific pipelines into LaTeX projects without manual copying, and without letting an old local `.tex` file overwrite a newer edit made on Overleaf.

### Architecture

Overleaf is the source of truth for the text. The outputs folder is the source of truth for the scientific products.

On each synchronization:

1. the latest project is cloned from Overleaf;
2. the remote text is copied to the root folder on Drive;
3. the whole outputs folder is copied;
4. only the outputs are pushed to Overleaf;
5. commit and push happen only when something changed.

### Features

- interactive wizard to create projects;
- automatic Google Drive detection;
- portable paths between Linux and Google Colab;
- configuration generated without manual editing;
- copies hidden files and subdirectories;
- comparison by size and SHA-256;
- idempotent runs and dry-run mode;
- token kept out of the code and the TOML;
- support for Google Colab Secrets;
- Git clone always temporary.

### Requirements

- Python 3.11 or later;
- Git;
- mounted Google Drive;
- Overleaf account with Git Bridge access;
- Overleaf Git token.

The program uses only the Python standard library.

### Installation

Clone the repository outside the Rclone-mounted Drive:

```bash
git clone https://github.com/diasvinicius99/overleaf-drive-sync.git
cd overleaf-drive-sync
```

### Creating a project

```bash
python3 criar_projeto.py
```

The wizard asks for the Drive root, project name and folder, outputs folder, main LaTeX file, Git identity and Overleaf URL. The configuration is generated automatically.

When the project does not exist on Overleaf yet, the wizard:

1. creates the root folder;
2. installs the automation;
3. creates an initial `main.tex`;
4. builds `CRIAR_PROJETO_OVERLEAF.zip`;
5. waits for the upload through `New Project → Upload Project`;
6. asks for the new project URL;
7. extracts the `project_id`;
8. removes the temporary ZIP.

This is the only manual setup required per project.

### Everyday synchronization

From the generated root folder:

```bash
python3 sincronizar.py --simular                    # dry run
python3 sincronizar.py                              # real synchronization
python3 sincronizar.py --somente-copiar             # only copy outputs to the root folder
python3 sincronizar.py --somente-copiar --simular   # dry run of that copy
```

### Terminal commands

On Linux and macOS, three commands run the everyday workflow with a check at each step, from any folder. To create them, run once from this repository's clone:

```bash
python3 instalar_comandos.py
```

The installer writes a delimited block to `~/.zshrc` or `~/.bashrc`; repeated runs replace the block.

Publish new outputs to Overleaf once the code has finished writing them:

```bash
sync_overleaf [NAME]
```

The steps are: instance selection; a check that the Drive mount already shows the cloud outputs (with Rclone, a stale mount is restarted); credentials; list of changes; dry run; publication; and a file-by-file check on Overleaf. Any failure stops the command and shows the end of the log.

Apply a text change on Overleaf described by a patch:

```bash
patch_overleaf PATCH_FILE.py [NAME]
```

The patch is a Python script run inside a fresh Overleaf clone: without arguments it simulates and prints `SIMULACAO OK`; with `--aplicar` it writes and prints `APLICADO`. Its first comment line becomes the commit message. The command simulates, applies, commits, pushes and checks the commit on Overleaf.

Without `NAME`, the commands use the instance of the current folder or show a menu of the instances registered in `~/.config/overleaf_drive_sync/instancias.json`. The registry is built on first use by searching the Drive (Rclone with `--fast-list` or, without Rclone, walking the mount), skipping `00_BACKUP`, `99_ARQUIVO`, `99_OPERACIONAL` and model run folders. To search again:

```bash
sync_overleaf --procurar
```

Optional variables: `GOOGLE_DRIVE_ROOT`, `RCLONE_REMOTE` (default `gdrive:`) and `RCLONE_MOUNT_SERVICE` (default `rclone-gdrive.service`).

### New version on Zenodo

```bash
publicar_zenodo --simular  [NAME]   # read-only: shows what would change
publicar_zenodo --rascunho [NAME]   # opens or reuses the draft and prints the reserved DOI
publicar_zenodo --publicar [NAME]   # publishes after checks and a typed confirmation
```

The workflow runs `--rascunho` twice: the first run reserves the DOI; once the DOI is in the `.tex` and the PDF is compiled, the second run replaces the draft PDF and updates version, date, description and type (Book). No file is uploaded while the PDF is missing or does not contain the reserved DOI. Publishing is permanent.

Settings live in `.pipeline/projeto.toml`. Only `record_id`, the latest published version, is needed to reserve the DOI; without `data`, the current day is used; without `palavras_chave`, `titulo`, `referencias` or `relacionados`, the previous ones are kept (`referencias = []` and `relacionados = []` clear the field). `relacionados` lists DOIs of other books, stored under Related works with the "references" relation:

```toml
[zenodo]
record_id = 1234567
pdf = "04_ESCRITA/Livro.pdf"
versao = "1.1"
data = "2026-12-31"
descricao = "<p>...</p>"
palavras_chave = ["...", "..."]
titulo = "..."
referencias = ["..."]
relacionados = ["10.5281/zenodo.1234567"]
timeout = 300
```

`timeout`, in seconds, applies to the PDF upload and to publishing (default: 300). When Zenodo is slow (HTTP 502, 503, 504, timeout or dropped connection), reads, draft and metadata calls are retried up to three times, after 30, 60 and 120 s. Publishing is never retried: the command polls the deposit state every 60 s for up to 30 min and stops with a warning if there is no confirmation.

The token is read only from the `ZENODO_TOKEN` variable (scopes `deposit:write` and `deposit:actions`) and is never stored.

### Overleaf token

The token is never written to the code or to `projeto.toml`. It is read from the `OVERLEAF_GIT_TOKEN` variable, from the Git credential cache or, if unavailable, requested through a hidden prompt.

Do not store tokens in notebooks, URLs, shell history or versioned files. Revoke any exposed token immediately.

### Google Colab

Create a Secret named `OVERLEAF_GIT_TOKEN` and mount the Drive in the first cell:

```python
from google.colab import drive
drive.mount("/content/drive")
```

Clone or update this repository under `/content`, not inside the Drive. To run the wizard and to synchronize an existing instance:

```python
%run /content/overleaf-drive-sync/criar_projeto.py
%run /content/drive/MyDrive/PROJECT_PATH/sincronizar.py --simular
```

The script looks for the token in `google.colab.userdata` automatically.

### Idempotence and safety

- identical files are not rewritten;
- only new or changed files are copied;
- no commit is created when Overleaf is already up to date;
- interrupted runs are fixed on the next pass;
- old files are not deleted in incremental mode;
- the Git clone is always temporary;
- `.git` is never kept on Google Drive;
- only `[publicacao].origem` is sent to Overleaf;
- system metadata (`desktop.ini`, `Thumbs.db`, `.DS_Store`) is ignored at any level;
- the token reaches Git through a temporary `GIT_ASKPASS`.

### Generated layout

```text
ROOT_FOLDER/
├── main.tex
├── figuras/
├── sincronizar.py
└── .pipeline/
    ├── projeto.toml
    └── overleaf_drive_sync/
```

### Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

The suite covers configuration, paths, hidden files, subdirectories, SHA-256, idempotence, dry runs, preservation of the remote text, publication of outputs only, a disposable remote Git, project generation and the terminal commands.

### Status

Current version: `0.1.6` (alpha). The full workflow was validated on Linux, with Google Drive mounted through Rclone, and on Windows, with Google Drive for Desktop, in real Overleaf projects.

On Windows, the Drive root (`G:\Meu Drive`) is not detected automatically; set it in the session before running. To have the token requested by the routine itself, rather than by a Git Credential Manager window, also set `GCM_INTERACTIVE`:

```powershell
$env:GOOGLE_DRIVE_ROOT = "G:\Meu Drive"
$env:GCM_INTERACTIVE = "never"
```

Architecture, decisions, version history and tutorial (in Portuguese): [docs/RELATORIO_TECNICO.md](docs/RELATORIO_TECNICO.md).

### Author

Vinícius José Dias, Graduate Program in Oceanography (PPGOceano/UFSC).

### License

Code released under the MIT license. Copyright © 2026 Vinícius José Dias. See [`LICENSE`](LICENSE).
