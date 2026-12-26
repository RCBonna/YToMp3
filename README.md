# YToMp3

Aplicativo desktop em Python para Windows que analisa links do YouTube, estima o tamanho do áudio e realiza a extração em MP3 (ou formato original M4A/Opus) com acompanhamento em tempo real.

## Como executar

- **Duplo clique em `YToMp3.bat`** (abre sem janela de console usando `pythonw.exe`).
- Ou pelo terminal:

```powershell
python main.py
```

## Recursos implementados

- **Configuração persistente em `config.json`** (escrita atômica): pasta de saída, pasta temporária, padrão de nome, qualidade padrão, tema (`Sistema / Escuro / Claro`), paralelismo e caminho opcional do FFmpeg.
- **Autodetecção de dependências** (`app/deps.py`): localiza automaticamente `ffmpeg.exe` (PATH e pacotes WinGet), `node.exe` (incluindo instalação persistente do `fnm`) e versão do `yt-dlp`.
- **Análise prévia (*probe*) com cache**: exibe capa, título, canal, duração, estimativa de tamanho por qualidade e seletor *Só este vídeo / Playlist inteira* quando o link contém `list=`.
- **Extração acelerada**: apenas stream de áudio (`bestaudio`), `concurrent_fragment_downloads`, `http_chunk_size`, `-threads 0` no FFmpeg, `-vn -sn -dn` e modo **Original (M4A/Opus)** sem conversão.
- **Fila paralela e histórico**: downloads simultâneos com semáforo separado para conversões pesadas de CPU, cancelamento real via `threading.Event`, retry, ações *Reproduzir* / *Abrir pasta* e notificações do Windows.
- **Atualização do `yt-dlp` com 1 clique** na janela de Configurações.
- **Logs rotativos** em `logs/ytomp3.log`.

## Estrutura

```text
YToMp3/
├── main.py
├── YToMp3.bat
├── config.json
├── assets/
│   └── ytomp3.ico
├── app/
│   ├── config.py
│   ├── deps.py
│   ├── downloader.py
│   ├── logger.py
│   ├── probe.py
│   ├── queue_manager.py
│   ├── utils.py
│   └── ui/
│       ├── main_window.py
│       ├── settings_dialog.py
│       └── theme.py
├── tests/
│   └── test_core.py
└── Docs/
    └── avaliacao_e_melhorias.md
```

## Testes

```powershell
python -m unittest discover -s tests -v
```
