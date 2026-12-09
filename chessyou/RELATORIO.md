# Relatório Stockfish para o ChessYou!

Este pacote adiciona um comando novo, sem alterar a interface Textual atual.
O arquivo `relatorio.py` deve ficar dentro do pacote `chessyou/`, ao lado de
`analise.py`, `motor.py`, `app.py`, `formato.py` e `tabuleiro.py`.

## Dependências

- Python 3.10 ou mais recente (o código usa anotações modernas de tipo).
- `python-chess` (`pip install chess`).
- Stockfish instalado no sistema e acessível pelo `PATH`, ou informado por `--stockfish`.

No Linux Mint/Ubuntu:

```bash
sudo apt install stockfish
python -m pip install chess
```

No Void Linux:

```bash
sudo xbps-install -S stockfish
python -m pip install chess
```

## Primeiro teste

Execute a partir da pasta-raiz do projeto (a pasta que contém `chessyou/`):

```bash
python -m chessyou.relatorio /caminho/para/chess_com_games_2026-11-28.pgn \
  --jogador Pepper_uwu --max-jogos 2 --saida teste-stockfish.md
```

Se o Stockfish não estiver no `PATH`, informe o executável:

```bash
python -m chessyou.relatorio partidas.pgn \
  --stockfish /usr/bin/stockfish --jogador Pepper_uwu
```

## Analisar o arquivo inteiro

```bash
python -m chessyou.relatorio /caminho/para/chess_com_games_2026-11-28.pgn \
  --jogador Pepper_uwu
```

Por padrão, o relatório é salvo ao lado do PGN com o sufixo `.analise.md`.

## Como o processamento foi dividido

1. **Triagem:** Stockfish avalia, em profundidade menor, as posições necessárias para medir todos os lances do jogador escolhido. Cada posição é pesquisada uma única vez.
2. **Seleção:** entram na lista candidatos que ultrapassam `--limiar-pct` ou `--limiar-cp`.
3. **Confirmação:** somente candidatos são pesquisados novamente em profundidade maior. O Stockfish compara sua melhor linha com o lance realmente jogado usando a mesma posição inicial e a mesma profundidade (`root_moves`).
4. **Markdown:** o relatório registra somente os lances confirmados, as duas variantes, a avaliação, a FEN e um pequeno contexto de lances anteriores.

Os lances do adversário são usados para compor as posições e o contexto, mas não recebem análise profunda. O nick padrão é `Pepper_uwu`; use `--jogador` para outro identificador.

## Ajustes de profundidade e processamento

Padrões conservadores para começar:

- Triagem: profundidade 10.
- Confirmação: profundidade 16.
- Threads: 1.
- Hash: 128 MB.

Para uma análise mais exigente, depois de testar o funcionamento:

```bash
python -m chessyou.relatorio partidas.pgn \
  --jogador Pepper_uwu --triagem 12 --profundidade 18 --threads 2 --hash 256
```

Aumentar a profundidade da triagem aumenta o custo porque ela percorre muitas posições. Aumentar apenas a profundidade de confirmação costuma ser mais econômico.

## Limitações importantes

- A triagem pode não detectar uma falha que só aparece em profundidade maior.
- As avaliações e variantes do Stockfish apontam o que é melhor segundo o motor; elas não explicam automaticamente o plano humano nem o conceito estratégico envolvido.
- O relatório é a base técnica. A interpretação didática — o que você tentou, qual recurso refutou a ideia e como pensar melhor na próxima vez — será feita na revisão posterior das partidas.
