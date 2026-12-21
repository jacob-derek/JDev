# Changelog

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e versionamento
semântico (`MAJOR.MINOR.PATCH`).

## [1.2.0] - 2026-12-14

Robustez, ferramentas novas no terminal e a despedida da sessão.

### Adicionado
- **JSprites** (`tools/JSprites.py`): editor de sprites no terminal. Grade colorida, paletas (pico8,
  gameboy) e cor por hex, lápis/balde/conta-gotas, desfazer, painel de prévia, temas do `jtheme`,
  mouse e teclado. Exporta a matriz de cores em JSON ou Python (`None` = transparente).
- **JShell**: comando `tools` e as ferramentas (`jsprites`, `janalyzer`, `jcava`, `jgrab`...) como
  comandos, com Tab completando opções (`--tema=gru`), valores e só os arquivos certos.
- **JAnalyzer** (`tools/JAnalyzer.py`): linhas, tamanhos e estado do git do projeto.
- **Despedida da sessão** (`jcore/jtxau.py`): ao sair do JWM e voltar pro tty, limpa a tela e mostra um
  resumo (duração, tema, quedas do JDesk/JBar, erros do Xorg, arquivos sem commit, processos que
  sobraram). O `start-jwm` deixa a saída do Xorg em `~/.cache/jdev/xorg-sessao.log`.
- **JToast**, notificações próprias, e a pasta `engineering-study/` com a documentação dos componentes.

### Corrigido (teste de quebra)
- **JSprites**: o salvamento não segue mais symlink plantado nem muda a permissão do arquivo; lote
  grande de teclas/mouse não é descartado; `-s` num arquivo existente avisa antes de sair; a cópia
  de emergência não sobrescreve recuperação anterior; colar texto respeita o limite enquanto chega;
  nos prompts a primeira tecla substitui o texto sugerido; atalhos em maiúscula; `p` mantém a cor
  escolhida; extensão `.PY`; paleta gigante no arquivo é limitada; arrastar rápido faz linha contínua.
- **start-jwm**: o X agora recebe TERM/HUP/INT e fecha junto (antes ficava órfão, sem despedida);
  log do Xorg que não é arquivo comum (pasta, fifo) não impede a sessão; rotação do log em 1 MiB;
  não morre sem `$HOME`; a despedida nunca prende o tty (limite de 10 s).
- **jtxau**: não trava com log em fifo ou enorme (lê só o final), regex linear, escapes do log não
  chegam ao tty, tema inválido cai no embutido, log girado no meio da sessão não perde eventos,
  git fora de repositório não afirma "limpo", detecção de processos sobrando mais precisa, largura
  do painel respeita o terminal.
- **JShell**: Tab com aspa aberta ou espaço escapado, `$HOME/...` sem chaves, `--opcao=valor` e
  `--`; ferramenta gráfica que sai logo não diz "Aberto"; erro de execução antiga não aparece como
  atual; ferramenta com nome repetido ou igual ao de um comando interno é ignorada com aviso.
- Lint (ruff) limpo de novo no CI.

## [1.1.0]

### Adicionado
- **JScreens** (`tools/JScreens.py`): organiza os monitores (`--show`, `--apply`, `--save`).
- Novos temas, fonte maior na JBar e teclado na JBar; JRun abre no monitor do mouse, com lockfile e filtro.
- JShell foca o JCode; som automático (`jdev-audio-fix`); `kmove`.

### Corrigido
- JDesk sem JClass; VGA sozinho em 0x0; `jtheme check`.

## [1.0.0] - 2026-11-07

Primeira versão oficial: estável, bonita e leve.

### Adicionado
- **JWM**: mosaico em árvore estilo Sway (`jtile.py`), com divisões horizontais e verticais,
  troca de janelas de lugar por direção e redimensionamento pela divisória, incluindo o modo
  resize (`Super+R`).
- **JWM**: borda colorida na janela focada, atalhos `Super+B`/`Super+V`/`Super+T` para controlar
  a divisão e `--no-ui` (apelido de `--no-jdesk`) para subir só o gerenciador de janelas.
- **JBar**: barra em pílulas no rodapé, em faixa reservada, que o JWM publica em
  `~/.cache/jwm-state.json` (modo, divisão pendente, título); `Super+Shift+B` mostra e esconde.
- **Temas** (`jcore/jtheme.py`): Tokyo Night, Catppuccin Mocha, Gruvbox Dark, Dawn (claro) e Ashes. O tema vale para
  JWM, JBar, JDesk, JTerm, JCode, JFiles, JShell e JRun, e o tema é opcional: sem ele
  cada programa usa o Tokyo Night embutido.
- **Wallpaper por monitor** (`jwm-layout`): `horizontal.*` e `vertical.*` em `~/.config/jdev/`,
  escolhidos pela orientação real de cada monitor.
- Testes (`tests/`), CI no GitHub Actions e o script `scripts/xephyr-test.sh` para testar o JWM
  num X aninhado, sem arriscar a sessão.
