# Avaliação do Projeto `YToMp3` e Lista de Melhorias

> **Base da análise:** conversa salva em `C:\Temp\HackerAI - AI-Powered Penetration Testing Assistant.html`.  
> **Estado atual de `C:\Dev\YToMp3`:** pasta vazia (nenhum código foi gravado pela sessão anterior).

---

## 1. Avaliação do Que Foi Iniciado na Outra IA

- **Objetivo original:** criar um app desktop reutilizável em Python salvo em `C:\Dev\YToMp3` para baixar vídeos do YouTube e converter em MP3, com:
  - Arquivo `config.json` para caminhos de dependências (`ffmpeg`, pasta de saída, etc.).
  - Campo de entrada para o link do YouTube (ignorando playlist/rádio por padrão).
  - Etapa de verificação prévia (*probe*) para avaliar se o download é possível e estimar tamanho/duração.
  - Indicador de progresso em tempo real (etapa atual e `%` estimado).
  - Launcher `.bat` executando via `pythonw.exe` (sem janela de console).
- **Onde a outra IA parou:** ela apenas inspecionou o ambiente (`yt-dlp 2026.12.12`, `ffmpeg 9.1` via WinGet, `node` para `js_runtimes={'node': {}}`, `tkinter 8.6` e `pythonw.exe`) e leu trechos da API do `yt-dlp`. A primeira checagem falhou/interrompeu e nenhum arquivo do app foi criado.
- **Pontos fortes da abordagem inicial:**
  - Uso da **API Python do `yt-dlp`** em vez de ficar fazendo parse de texto de CLI.
  - Preocupação com `js_runtimes={'node': {}}` (essencial para desafios JS recentes do YouTube).
  - Separação de configurações em JSON e uso de `pythonw.exe` para experiência desktop.
- **Riscos / pontos de atenção identificados:**
  - Dependência de caminho fixo do `ffmpeg` na pasta WinGet (muda a cada atualização do pacote).
  - Múltiplas instalações de Python no PC (risco do `.bat` abrir o Python errado sem `yt-dlp`).
  - Uso de `tkinter` puro com tema padrão antigo (visual datado no Windows 10/11).
  - Falta de separação explícita entre UI, serviços de download/conversão, fila e persistência.
  - Falta de estratégia para não bloquear a interface e para lidar com erros de rede, cancelamento e atualização do `yt-dlp`.

---

## 2. Melhorias de Interface para Windows

- **Visual moderno e nativo (Windows 10/11):**
  - Substituir `tkinter` cru por `CustomTkinter`, `ttkbootstrap` ou `PySide6/Qt` (com suporte a Dark/Light seguindo o tema do Windows e cantos arredondados).
  - Habilitar **DPI awareness** (`ctypes.windll.shcore.SetProcessDpiAwareness`) para não ficar borrado em telas 125%/150%/4K.
  - Usar ícone próprio (`.ico`), nome de janela limpo e `AppUserModelID` para fixar corretamente na barra de tarefas.
- **Produtividade e usabilidade:**
  - Botão **"Colar"** e opção de **detectar automaticamente link do YouTube na área de transferência** ao abrir/focar a janela.
  - Suporte a **arrastar e soltar (drag & drop)** de URLs do navegador para a janela.
  - Prévia imediata após o *probe*: thumbnail, título, canal, duração, qualidade/tamanho estimado e aviso claro quando o link contiver `list=` (perguntar: *só este vídeo* ou *playlist inteira*).
  - **Seletor de qualidade simples** (Baixa / Média / Alta / Melhor VBR ou CBR 128/192/320 kbps) com estimativa de MB.
  - **Progresso rico:** barra de progresso por etapa (*Analisando → Baixando áudio → Convertendo MP3 → Gravando tags*), velocidade (`MB/s`), ETA e botão **Cancelar** real.
  - **Ações pós-conclusão:** botões *"Abrir pasta"*, *"Reproduzir arquivo"* e notificação discreta do Windows (toast) quando terminar.
  - **Fila visual de downloads** com status por item (*Aguardando, Baixando, Convertendo, Concluído, Erro*) e opção de retry.
  - **Menu/tela de Configurações** amigável para editar pasta de saída, padrão de nome do arquivo, qualidade padrão e caminho do `ffmpeg`, salvando no `config.json`.
  - **Histórico** simples dos últimos downloads (com link e botão para localizar o arquivo).
  - **Atalhos de teclado:** `Enter` para analisar/baixar, `Ctrl+V` direto no input, `Esc` para cancelar.

---

## 3. Melhorias de Arquitetura

- **Separação em camadas (evitar script único monolítico):**
  - `app/config.py`: leitura/escrita segura e validação do `config.json` (com valores padrão e migração de versão).
  - `app/deps.py`: detecção automática de `python`, `yt-dlp`, `ffmpeg` (via `PATH` + fallback WinGet/local) e `node`, com botão de diagnóstico.
  - `app/probe.py`: consulta de metadados via API do `yt-dlp` sem baixar mídia.
  - `app/downloader.py`: execução do download e conversão com callbacks de progresso e suporte real a cancelamento.
  - `app/queue_manager.py`: gerenciamento de fila assíncrona, retries e concorrência controlada.
  - `app/ui/`: telas e widgets totalmente desacoplados da lógica de download.
  - `app/logger.py`: log rotativo em arquivo (`logs/ytomp3.log`) para depurar erros sem abrir console.
- **Concorrência segura:**
  - Nunca executar *probe*, download ou conversão na thread da UI; usar worker threads + `queue.Queue` (ou sinais no Qt) para atualizar a interface com segurança.
  - Cancelamento limpo via `threading.Event` verificado dentro dos `progress_hooks` e encerrando subprocessos `ffmpeg` órfãos.
- **Configuração e resiliência:**
  - Salvar o JSON de forma atômica (escrever em `.tmp` e renomear) para evitar corrupção em fechamento inesperado.
  - Validar se o `ffmpeg` ainda existe ao iniciar (pois pacotes WinGet mudam o nome da pasta ao atualizar).
  - Detectar versão do `yt-dlp` e oferecer ação de **atualizar `yt-dlp` com 1 clique** (fundamental para mudanças do YouTube).
  - Criar pasta temporária de download isolada e só mover o `.mp3` finalizado para a pasta de destino.
  - Sanitizar nomes de arquivo para regras do Windows (caracteres proibidos `\/:*?"<>|`, nomes reservados, limite de tamanho).
  - Tratar erros com mensagens humanas (vídeo privado, removido, idade restrita, sem internet, espaço em disco insuficiente, formato indisponível).
- **Empacotamento e inicialização:**
  - Usar ambiente virtual local (`.venv`) ou caminho explícito do Python no launcher `.bat`/`.pyw` para não depender do Python global do Windows.
  - Opcionalmente gerar executável `.exe` com `PyInstaller` (com `ffmpeg.exe` opcional embutido ou apontado via JSON) para portabilidade.
  - Adicionar testes unitários leves para config, sanitização de nomes, parsing de URLs (incluindo `list=`) e fallback de dependências.

---

## 4. Melhorias de Velocidade de Extração

- **Baixar apenas áudio nativo (nunca vídeo + áudio):**
  - Usar formato `bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio` para evitar desperdício de banda.
- **Aceleração de download no `yt-dlp`:**
  - Habilitar `concurrent_fragment_downloads` (ex.: `4` a `8`) para streams HLS/DASH.
  - Ajustar `http_chunk_size` (ex.: `10 * 1024 * 1024`) para reduzir throttling do YouTube em conexões rápidas.
  - Reaproveitar sessão/conexões e usar `retries` + `fragment_retries` com backoff curto.
  - Desativar downloads desnecessários durante o *probe* (`skip_download=True`, `extract_flat='in_playlist'`, `noplaylist=True` por padrão).
- **Conversão MP3 mais rápida com `ffmpeg`:**
  - Em vez de forçar CBR alto ou filtros lentos, usar VBR LAME com boa relação velocidade/qualidade (`-q:a 4` ≈ ~130–165 kbps para média, `-q:a 2` para alta).
  - Passar `-threads 0` para o `ffmpeg` aproveitar os núcleos da CPU.
  - Usar `-vn` (garantir zero stream de vídeo) e `-sn -dn` (ignorar legendas/dados).
  - Se o usuário só quiser *ouvir* e não exigir estritamente `.mp3`, oferecer modo **"Sem conversão (M4A/Opus original)"** — praticamente instantâneo e sem perda de qualidade.
- **Evitar trabalho redundante:**
  - Cachear o resultado do *probe* (evitar consultar o YouTube duas vezes: uma ao colar e outra ao baixar, reaproveitando `info` ou `--load-info-json`/metadados).
  - Só baixar e embutir thumbnail/metadados ID3 se a opção estiver ativa (reduz I/O e tempo pós-download).
  - Gravar arquivos temporários em SSD local antes de mover (evita lentidão se a pasta final estiver em HD externo, rede ou OneDrive).
- **Paralelismo em fila:**
  - Permitir **downloads em paralelo** (ex.: 2–3 simultâneos) em playlists/filas, enquanto limita a conversão pesada de CPU com um semáforo (ex.: 1–2 conversões simultâneas) para não travar o Windows.
- **Reduzir latência do runtime JS:**
  - Garantir `js_runtimes={'node': {}}` configurado explicitamente (e caminho em cache) para evitar buscas repetidas ou falhas que disparam retentativas lentas.

---

## 5. Ordem Sugerida para Começar

1. Definir estrutura de pastas (`app/`, `Docs/`, `config.json`, launcher).
2. Implementar `config.py`, `deps.py` (com autodetecção de `ffmpeg`/`node`) e `probe.py`.
3. Implementar `downloader.py` com API do `yt-dlp`, hooks de progresso e cancelamento real.
4. Construir a UI Windows moderna (`CustomTkinter` ou `PySide6`) conectada via threads.
5. Adicionar fila, histórico, toast do Windows e atualização do `yt-dlp` com 1 clique.
