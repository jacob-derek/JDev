"""Relatorio focado nos lances do jogador, usando Stockfish e python-chess.

Execute dentro do pacote ChessYou!:
    python -m chessyou.relatorio partidas.pgn --jogador Pepper_uwu

O programa faz uma triagem leve de todas as posicoes necessarias para avaliar
os lances do jogador. Somente os lances suspeitos recebem uma segunda analise,
mais profunda, comparando o melhor lance com o lance realmente jogado a partir
da MESMA posicao inicial (root_moves). Isso reduz ruido e evita aprofundar
posicoes irrelevantes.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import chess
import chess.pgn
import chess.engine

from . import analise

MATE_CP = analise.MATE_CP


def achar_stockfish(caminho: str | None = None) -> str | None:
    """Localiza o executavel do Stockfish."""
    return caminho or os.environ.get("STOCKFISH") or shutil.which("stockfish")


def chance_vitoria(cp: int) -> float:
    """Estimativa simetrica de chance de vitoria usada pelo ChessYou."""
    return analise.chance_vitoria(cp)


def perda_cp(melhor: int, jogado: int, brancas: bool) -> int:
    """Perda em centipeoes para o lado que moveu, nunca negativa."""
    delta = melhor - jogado if brancas else jogado - melhor
    return max(0, delta)


def perda_pct(melhor: int, jogado: int, brancas: bool) -> float:
    """Queda da chance estimada de vitoria para o lado que moveu."""
    a, d = chance_vitoria(melhor), chance_vitoria(jogado)
    return max(0.0, (a - d) if brancas else (d - a))


def classificar(pct: float) -> str:
    """Mantem os limiares de classificacao do ChessYou."""
    classe = analise.classificar(pct)
    return {"gafe": "GAFE", "erro": "ERRO", "imprecisao": "IMPRECISAO"}.get(
        classe, "LANCE A REVISAR"
    )


def score_cp(info: dict[str, Any]) -> int:
    return int(info["score"].white().score(mate_score=MATE_CP))


def texto_score(cp: int) -> str:
    if cp >= MATE_CP - 100:
        return "+mate"
    if cp <= -MATE_CP + 100:
        return "-mate"
    return f"{cp / 100:+.2f}"


def pv_san(board: chess.Board, pv: list[chess.Move] | None, max_plies: int = 10) -> str:
    """Converte uma variante principal UCI em SAN, sem alterar o tabuleiro original."""
    if not pv:
        return "(variante nao fornecida)"
    pos = board.copy()
    saida: list[str] = []
    for move in pv[:max_plies]:
        if move not in pos.legal_moves:
            break
        saida.append(pos.san(move))
        pos.push(move)
    return " ".join(saida) if saida else "(variante vazia)"


def nome_lance(ply: int, san: str) -> str:
    """Numero de lance em formato PGN; ply e contado a partir de 1."""
    if ply % 2:
        return f"{(ply + 1) // 2}.{san}"
    return f"{ply // 2}...{san}"


def md(texto: Any) -> str:
    """Escapa caracteres que quebrariam Markdown em metadados."""
    return str(texto or "—").replace("|", r"\|").replace("\n", " ").strip()


def eh_posicao_terminal(board: chess.Board) -> bool:
    # is_game_over() considera mate, afogamento, material insuficiente,
    # repeticao/50 lances apenas quando a regra ja encerra automaticamente.
    return board.is_game_over()


def avaliar_posicao(engine: chess.engine.SimpleEngine, board: chess.Board, depth: int) -> int:
    if board.is_checkmate():
        return -MATE_CP if board.turn == chess.WHITE else MATE_CP
    if eh_posicao_terminal(board):
        return 0
    info = engine.analyse(board, chess.engine.Limit(depth=depth))
    return score_cp(info)


def jogador_cor(game: chess.pgn.Game, jogador: str) -> bool | None:
    """Retorna chess.WHITE/chess.BLACK, ou None se o jogador nao estiver no PGN."""
    alvo = jogador.casefold().strip()
    branca = game.headers.get("White", "").casefold().strip()
    preta = game.headers.get("Black", "").casefold().strip()
    if branca == alvo:
        return chess.WHITE
    if preta == alvo:
        return chess.BLACK
    return None


def analisar_jogo(
    engine: chess.engine.SimpleEngine,
    game: chess.pgn.Game,
    indice: int,
    jogador: str,
    triagem: int,
    profundidade: int,
    limiar_pct: float,
    limiar_cp: int,
    linhas: int,
    progresso=None,
) -> dict[str, Any]:
    """Faz triagem de toda a partida e aprofunda somente lances do jogador suspeitos."""
    cor = jogador_cor(game, jogador)
    if cor is None:
        return {"indice": indice, "ignorada": True, "motivo": "jogador nao encontrado nos cabecalhos"}

    board = game.board()
    boards = [board.copy()]
    moves = list(game.mainline_moves())
    sans: list[str] = []
    for move in moves:
        if move not in board.legal_moves:
            return {"indice": indice, "ignorada": True, "motivo": f"lance ilegal no PGN: {move.uci()}"}
        sans.append(board.san(move))
        board.push(move)
        boards.append(board.copy())

    # Descobre quais posicoes sao necessarias: imediatamente antes e depois
    # de cada lance do jogador. Cada posicao e analisada uma unica vez.
    necessarias: set[int] = set()
    lances_jogador: list[int] = []  # indices zero-based em moves
    for i, pos in enumerate(boards[:-1]):
        if pos.turn == cor:
            lances_jogador.append(i)
            necessarias.add(i)
            necessarias.add(i + 1)

    scores: dict[int, int] = {}
    posicoes_ordenadas = sorted(necessarias)
    for n, pos_idx in enumerate(posicoes_ordenadas, start=1):
        scores[pos_idx] = avaliar_posicao(engine, boards[pos_idx], triagem)
        if progresso and (n == len(posicoes_ordenadas) or n % 20 == 0):
            progresso("triagem", n, len(posicoes_ordenadas))

    suspeitos: list[dict[str, Any]] = []
    para_aprofundar: list[tuple[int, int, float]] = []
    for move_idx in lances_jogador:
        antes = scores[move_idx]
        depois = scores[move_idx + 1]
        brancas = cor == chess.WHITE
        cp = perda_cp(antes, depois, brancas)
        pct = perda_pct(antes, depois, brancas)
        if pct >= limiar_pct or cp >= limiar_cp:
            para_aprofundar.append((move_idx, cp, pct))

    descartados = 0
    for candidato_n, (move_idx, cp_triagem, pct_triagem) in enumerate(para_aprofundar, start=1):
        if progresso:
            progresso("confirmacao", candidato_n, len(para_aprofundar))
        pos = boards[move_idx]
        move = moves[move_idx]
        try:
            # Comparacao justa: melhor linha e lance jogado partem da mesma
            # posicao, mesmo limite de profundidade e mesma perspectiva.
            info_best = engine.analyse(pos, chess.engine.Limit(depth=profundidade))
            info_jogado = engine.analyse(
                pos,
                chess.engine.Limit(depth=profundidade),
                root_moves=[move],
            )
        except (chess.engine.EngineError, ValueError) as exc:
            descartados += 1
            suspeitos.append({
                "ply": move_idx + 1,
                "san": sans[move_idx],
                "falha": str(exc),
                "cp_triagem": cp_triagem,
                "pct_triagem": pct_triagem,
            })
            continue

        cp_best = score_cp(info_best)
        cp_jogado = score_cp(info_jogado)
        brancas = cor == chess.WHITE
        perda_cent = perda_cp(cp_best, cp_jogado, brancas)
        perda_chance = perda_pct(cp_best, cp_jogado, brancas)

        # A triagem pode superestimar uma perda. So entra como erro confirmado
        # se a comparacao profunda ainda ultrapassar ao menos um limiar.
        if perda_chance < limiar_pct and perda_cent < limiar_cp:
            descartados += 1
            continue

        pv_best = info_best.get("pv", [])
        pv_jogado = info_jogado.get("pv", [])
        if not pv_jogado or pv_jogado[0] != move:
            pv_jogado = [move] + [m for m in pv_jogado if m != move]

        # Pequena janela de lances anteriores para contextualizar a posicao.
        inicio = max(0, move_idx - 6)
        contexto: list[str] = []
        temp = game.board()
        for j, m in enumerate(moves[:move_idx]):
            san = temp.san(m)
            if j >= inicio:
                contexto.append(nome_lance(j + 1, san))
            temp.push(m)

        suspeitos.append({
            "ply": move_idx + 1,
            "san": sans[move_idx],
            "classe": classificar(perda_chance),
            "perda_cp": perda_cent,
            "perda_pct": perda_chance,
            "score_best": cp_best,
            "score_jogado": cp_jogado,
            "depth_best": info_best.get("depth", profundidade),
            "depth_jogado": info_jogado.get("depth", profundidade),
            "melhor_lance": pos.san(pv_best[0]) if pv_best else "(nao informado)",
            "pv_best": pv_san(pos, pv_best, linhas),
            "pv_jogado": pv_san(pos, pv_jogado, linhas),
            "fen": pos.fen(),
            "contexto": " ".join(contexto) if contexto else "(inicio da partida)",
            "triagem_cp": cp_triagem,
            "triagem_pct": pct_triagem,
        })

    suspeitos.sort(key=lambda x: x["ply"])
    h = game.headers
    return {
        "indice": indice,
        "ignorada": False,
        "jogador_cor": "brancas" if cor == chess.WHITE else "pretas",
        "oponente": h.get("Black" if cor == chess.WHITE else "White", "?"),
        "rating_jogador": h.get("WhiteElo" if cor == chess.WHITE else "BlackElo", "?"),
        "rating_oponente": h.get("BlackElo" if cor == chess.WHITE else "WhiteElo", "?"),
        "resultado": h.get("Result", "*"),
        "data": h.get("Date", "?"),
        "evento": h.get("Event", "?"),
        "time_control": h.get("TimeControl", "?"),
        "termination": h.get("Termination", "?"),
        "eco": h.get("ECO", "?"),
        "opening": h.get("Opening", "?"),
        "plies": len(moves),
        "lances_jogador": len(lances_jogador),
        "suspeitos": suspeitos,
        "descartados": descartados,
        "candidatos_triagem": len(para_aprofundar),
        "erros_pgn": [str(e) for e in game.errors],
    }


def gerar_markdown(
    caminho_pgn: Path,
    resultados: list[dict[str, Any]],
    jogador: str,
    triagem: int,
    profundidade: int,
    limiar_pct: float,
    limiar_cp: int,
) -> str:
    validos = [r for r in resultados if not r.get("ignorada")]
    ignorados = [r for r in resultados if r.get("ignorada")]
    total_lances = sum(r.get("lances_jogador", 0) for r in validos)
    total_candidatos = sum(r.get("candidatos_triagem", 0) for r in validos)
    total_descartados = sum(r.get("descartados", 0) for r in validos)
    falhas = sum(1 for r in validos for m in r.get("suspeitos", []) if "falha" in m)
    confirmados = sum(1 for r in validos for m in r.get("suspeitos", []) if "classe" in m)

    out = [
        f"# Relatorio Stockfish — {md(jogador)}",
        "",
        f"- **Arquivo:** `{caminho_pgn.name}`",
        f"- **Partidas analisadas:** {len(validos)} de {len(resultados)}",
        f"- **Lances do jogador examinados na triagem:** {total_lances}",
        f"- **Candidatos encontrados na triagem:** {total_candidatos}",
        f"- **Candidatos descartados apos analise profunda:** {total_descartados}",
        f"- **Lances confirmados para revisao:** {confirmados}",
        f"- **Profundidades:** triagem {triagem}; confirmacao {profundidade}",
        f"- **Limiar:** {limiar_pct:g}% de chance estimada de vitoria ou {limiar_cp} centipeoes",
        "",
        "> **Como ler:** a triagem percorre as posicoes necessarias para avaliar cada lance do jogador. So os candidatos recebem uma comparacao profunda entre a melhor continuacao do Stockfish e o lance realmente jogado, ambas partindo da mesma posicao. O relatorio mostra somente esses momentos; nao e uma anotacao automatica de motivos estrategicos.",
        "> **Importante:** a avaliacao e do ponto de vista das brancas. A perda CP e orientada ao jogador que moveu. A categoria segue a queda percentual estimada; quando a perda em centipeoes ultrapassa o limiar mas a queda percentual e pequena, o lance aparece como “LANCE A REVISAR”.",
        "",
        "## Resumo por partida",
        "",
    ]

    for r in validos:
        qtd = sum(1 for m in r["suspeitos"] if "classe" in m)
        out.append(
            f"- **#{r['indice']} — {md(r['data'])}: {md(r['oponente'])}** "
            f"({md(r['resultado'])}, {md(r['jogador_cor'])}): {qtd} lance(s) para revisar; "
            f"{r['lances_jogador']} lance(s) seu(s)."
        )
    if ignorados:
        out += ["", "### Partidas ignoradas", ""]
        for r in ignorados:
            out.append(f"- Partida #{r['indice']}: {md(r.get('motivo', 'motivo desconhecido'))}.")

    out += ["", "---", "", "## Momentos criticos", ""]
    if confirmados == 0 and falhas == 0:
        out.append("Nenhum lance ultrapassou os limiares depois da confirmacao profunda. Isso nao prova que todas as jogadas foram perfeitas: a triagem depende da profundidade configurada.")

    for r in validos:
        criticos = [m for m in r["suspeitos"] if "classe" in m]
        erros = [m for m in r["suspeitos"] if "falha" in m]
        if not criticos and not erros:
            continue
        out += [
            f"### Partida #{r['indice']} — {md(r['data'])}",
            "",
            f"**{md(jogador)} ({md(r['rating_jogador'])}) vs {md(r['oponente'])} ({md(r['rating_oponente'])})**  ",
            f"Resultado: {md(r['resultado'])} · Lado: {md(r['jogador_cor'])} · Controle: {md(r['time_control'])} · Evento: {md(r['evento'])}",
            "",
        ]
        if r.get("opening") or r.get("eco"):
            out.append(f"Abertura: {md(r.get('opening'))} ({md(r.get('eco'))})")
            out.append("")
        for m in criticos:
            out += [
                f"#### {nome_lance(m['ply'], m['san'])} — {m['classe']}",
                "",
                f"- **Perda estimada:** {m['perda_cp']} cp · {m['perda_pct']:.1f}% de chance estimada de vitoria",
                f"- **Avaliacao da melhor continuacao:** `{texto_score(m['score_best'])}`",
                f"- **Avaliacao da linha jogada:** `{texto_score(m['score_jogado'])}`",
                f"- **Melhor lance sugerido:** `{m['melhor_lance']}`",
                f"- **Profundidade efetiva:** melhor {m['depth_best']} · jogado {m['depth_jogado']}",
                f"- **Contexto anterior:** `{m['contexto']}`",
                f"- **Linha principal do Stockfish:** `{m['pv_best']}`",
                f"- **Linha apos o lance jogado:** `{m['pv_jogado']}`",
                f"- **FEN antes do lance:** `{m['fen']}`",
                "",
                "**Espaco para interpretacao humana:**",
                "- O que o lance tentava conseguir: _a interpretar_",
                "- O recurso concreto do adversario: _a interpretar a partir das variantes acima_",
                "- Conceito para estudar: _a preencher na revisao_",
                "",
            ]
        for m in erros:
            out += [
                f"#### {nome_lance(m['ply'], m['san'])} — candidato sem confirmacao",
                "",
                f"Falha durante a confirmacao profunda: `{md(m['falha'])}`",
                "",
            ]
        if r.get("erros_pgn"):
            out += ["**Avisos do leitor PGN:**", ""]
            out.extend(f"- `{md(e)}`" for e in r["erros_pgn"])
            out.append("")

    out += [
        "---",
        "",
        "## Limites desta analise automatica",
        "",
        "1. Uma triagem rasa pode deixar passar erros que so aparecem em profundidade maior. Aumentar `--triagem` melhora a deteccao, mas aumenta o custo de CPU.",
        "2. Uma avaliacao do Stockfish mede a qualidade objetiva da posicao segundo o motor; ela nao explica, por si so, a ideia humana, o plano estrategico ou o conceito que faltou.",
        "3. Variantes principais sao evidencias para a revisao, nao explicacoes completas. A etapa didatica vem depois: interpretar o que a linha demonstra e relacionar isso ao habito de pensamento do jogador.",
        "4. O relatorio analisa somente os lances do jogador indicado em `--jogador`. Os lances do adversario entram no contexto e na avaliacao das posicoes, mas nao recebem analise profunda.",
        "",
    ]
    return "\n".join(out)


def carregar_jogos(caminho: Path, max_jogos: int | None = None) -> list[chess.pgn.Game]:
    jogos: list[chess.pgn.Game] = []
    with caminho.open("r", encoding="utf-8-sig", errors="replace") as f:
        while max_jogos is None or len(jogos) < max_jogos:
            game = chess.pgn.read_game(f)
            if game is None:
                break
            jogos.append(game)
    return jogos


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m chessyou.relatorio",
        description="Gera um Markdown com os lances suspeitos do jogador, confirmados pelo Stockfish.",
    )
    parser.add_argument("pgn", type=Path, help="Arquivo PGN exportado do Chess.com ou Lichess")
    parser.add_argument("--jogador", default="Pepper_uwu", help="Nick exatamente como aparece no PGN (padrao: Pepper_uwu)")
    parser.add_argument("--stockfish", help="Caminho do Stockfish; tambem aceita a variavel STOCKFISH")
    parser.add_argument("--triagem", type=int, default=10, help="Profundidade da triagem de todas as posicoes (padrao: 10)")
    parser.add_argument("--profundidade", type=int, default=16, help="Profundidade da confirmacao dos candidatos (padrao: 16)")
    parser.add_argument("--limiar-pct", type=float, default=5.0, help="Queda percentual para entrar na triagem (padrao: 5)")
    parser.add_argument("--limiar-cp", type=int, default=100, help="Perda em centipeoes para entrar na triagem (padrao: 100)")
    parser.add_argument("--linhas", type=int, default=10, help="Meia-jogadas exibidas em cada variante (padrao: 10)")
    parser.add_argument("--threads", type=int, default=1, help="Threads do Stockfish (padrao: 1, mais leve para a CPU)")
    parser.add_argument("--hash", dest="hash_mb", type=int, default=128, help="Hash do Stockfish em MB (padrao: 128)")
    parser.add_argument("--max-jogos", type=int, help="Analisa somente os primeiros N jogos, util para teste")
    parser.add_argument("--saida", type=Path, help="Caminho do .md (padrao: <nome-do-pgn>.analise.md)")
    args = parser.parse_args(argv)

    if args.triagem < 1 or args.profundidade < 1 or args.linhas < 1:
        parser.error("profundidades e --linhas precisam ser maiores que zero")
    if args.threads < 1 or args.hash_mb < 1:
        parser.error("--threads e --hash precisam ser maiores que zero")
    if args.limiar_pct < 0 or args.limiar_cp < 0:
        parser.error("limiares nao podem ser negativos")
    if not args.pgn.is_file():
        parser.error(f"arquivo PGN nao encontrado: {args.pgn}")

    stockfish = achar_stockfish(args.stockfish)
    if not stockfish:
        parser.error("Stockfish nao encontrado. Instale-o ou informe --stockfish /caminho/stockfish")

    jogos = carregar_jogos(args.pgn, args.max_jogos)
    if not jogos:
        parser.error("nenhuma partida encontrada no PGN")

    saida = args.saida or args.pgn.with_name(args.pgn.stem + ".analise.md")
    resultados: list[dict[str, Any]] = []

    print(f"ChessYou! — {len(jogos)} partida(s); jogador: {args.jogador}", file=sys.stderr)
    print(f"Stockfish: {stockfish} | triagem d{args.triagem} | confirmacao d{args.profundidade}", file=sys.stderr)
    with chess.engine.SimpleEngine.popen_uci(stockfish) as engine:
        opcoes = engine.options
        config: dict[str, Any] = {}
        if "Threads" in opcoes:
            config["Threads"] = args.threads
        if "Hash" in opcoes:
            config["Hash"] = args.hash_mb
        if config:
            engine.configure(config)

        for i, game in enumerate(jogos, start=1):
            branco = game.headers.get("White", "?")
            preto = game.headers.get("Black", "?")
            print(f"[{i:02d}/{len(jogos):02d}] {branco} x {preto} ...", file=sys.stderr, flush=True)
            try:
                res = analisar_jogo(
                    engine, game, i, args.jogador,
                    args.triagem, args.profundidade,
                    args.limiar_pct, args.limiar_cp, args.linhas,
                    progresso=lambda etapa, atual, total: print(
                        f"    {etapa}: {atual}/{total}", file=sys.stderr, flush=True
                    ),
                )
            except (chess.engine.EngineError, OSError, ValueError) as exc:
                res = {"indice": i, "ignorada": True, "motivo": f"falha na analise: {exc}"}
            resultados.append(res)
            if res.get("ignorada"):
                print(f"    ignorada: {res['motivo']}", file=sys.stderr)
            else:
                qtd = sum(1 for m in res["suspeitos"] if "classe" in m)
                print(f"    {res['lances_jogador']} lance(s) seu(s); {qtd} ponto(s) critico(s) confirmado(s)", file=sys.stderr)

    conteudo = gerar_markdown(
        args.pgn, resultados, args.jogador,
        args.triagem, args.profundidade,
        args.limiar_pct, args.limiar_cp,
    )
    saida.parent.mkdir(parents=True, exist_ok=True)
    saida.write_text(conteudo, encoding="utf-8")
    print(f"\nRelatorio salvo em: {saida}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
