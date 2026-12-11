"""Explica um lance em linguagem natural: o que aconteceu de concreto no tabuleiro.

Simula a variante que a engine espera (depois do lance jogado e depois do melhor lance) e descreve o resultado:
material perdido ou ganho, xeque-mate permitido ou perdido, xeque, roque... Sem números sem significado.
"""
from __future__ import annotations
import re
from collections import Counter
import chess
from .i18n import T, lang
from .posicional import tem_defesa, desc_material, material as _material, analise as _analise_pos, _fase, avalia as _avalia_pos, pc, mc
from .core import win_pct as _wp
from .aberturas import nome_da_posicao
from .i18n import num as _num, P, pontos

VAL = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9}
# (artigo+singular, plural, feminino?)
PT = {chess.PAWN: ("um peão", "peões", False), chess.KNIGHT: ("um cavalo", "cavalos", False), chess.BISHOP: ("um bispo", "bispos", False),
      chess.ROOK: ("uma torre", "torres", True), chess.QUEEN: ("a dama", "damas", True)}
EN = {chess.PAWN: ("a pawn", "pawns"), chess.KNIGHT: ("a knight", "knights"), chess.BISHOP: ("a bishop", "bishops"),
      chess.ROOK: ("a rook", "rooks"), chess.QUEEN: ("the queen", "queens")}
NUM_PT = {2: ("dois", "duas"), 3: ("três", "três")}
NUM_EN = {2: "two", 3: "three"}


def _n_peca(pt, n):
    if lang() == "en":
        sing, plur = EN[pt]
        return sing if n == 1 else f"{NUM_EN.get(n, n)} {plur}"
    sing, plur, fem = PT[pt]
    if n == 1: return sing
    num = NUM_PT.get(n)
    return f"{num[1] if fem else num[0]} {plur}" if num else f"{n} {plur}"


def _lista(tipos):
    """'um cavalo e um peão' (todos os tipos, do mais valioso ao menos: esconder um deles mudaria a conta)."""
    c = Counter(tipos)
    itens = [_n_peca(pt, n) for pt, n in sorted(c.items(), key=lambda kv: -VAL[kv[0]])]
    e = " and " if lang() == "en" else " e "
    return itens[0] if len(itens) == 1 else ", ".join(itens[:-1]) + e + itens[-1]


def _por(vai, vem):
    """'dois cavalos' ou, quando algo é dado em troca, 'dois cavalos por um bispo'."""
    return T("m.por", g=_lista(vai), p=_lista(vem)) if vem else _lista(vai)


def _retomada(b, casa):
    """Troca em `casa` para quem joga: (quanto ainda dá para recuperar, lance de retomada que compensa ou None)."""
    opcoes = [m for m in b.legal_moves if m.to_square == casa and b.is_capture(m) and m.promotion in (None, chess.QUEEN)]
    if not opcoes: return 0, None
    m = min(opcoes, key=lambda m: VAL.get(b.piece_type_at(m.from_square), 100))       # primeiro a peça de menor valor
    vitima = VAL.get(b.piece_type_at(casa), 0)
    depois = b.copy(stack=False); depois.push(m)
    saldo = vitima - _retomada(depois, casa)[0]
    return (saldo, m) if saldo >= 0 else (0, None)


def tomada_de(ant, fen):
    """(casa, peça) capturada no lance que levou à posição `fen`, a partir dos dados brutos da posição anterior; ou None."""
    try:
        if not ant or not ant.get("uci"): return None
        b = chess.Board(ant["fen"]); m = chess.Move.from_uci(ant["uci"])
        if not b.is_capture(m): return None
        cap = chess.PAWN if b.is_en_passant(m) else b.piece_type_at(m.to_square)
        b.push(m)
        return (m.to_square, cap) if b.fen().split()[:2] == fen.split()[:2] else None
    except Exception:
        return None


def e_retomada(board, uci, tomada):
    """O lance retoma a peça na casa em que o adversário acabou de capturar?"""
    if not tomada or not uci: return False
    m = chess.Move.from_uci(uci)
    return m.to_square == tomada[0] and board.is_capture(m)


def retomada_adiada(ant3, ant, fen):
    """Captura que ficou sem retomar porque veio antes um xeque intermediário: `ant3` captura em uma casa, o adversário dela
    dá um xeque que não captura, e `ant` é a resposta a esse xeque. -> (casa, peça capturada) se a retomada continua pendente."""
    try:
        if not (ant3 and ant3.get("uci") and ant and ant.get("uci")): return None
        b = chess.Board(ant3["fen"]); m = chess.Move.from_uci(ant3["uci"])
        if not b.is_capture(m): return None
        cap = chess.PAWN if b.is_en_passant(m) else b.piece_type_at(m.to_square)
        b.push(m)
        casa = m.to_square; quem = b.piece_at(casa)
        xeque = chess.Board(ant["fen"]); atual = chess.Board(fen)           # `xeque`: logo depois do lance intermediário
        if not xeque.is_check() or xeque.turn != (not b.turn) or chess.popcount(xeque.occupied) != chess.popcount(b.occupied): return None
        if xeque.piece_at(casa) != quem or atual.piece_at(casa) != quem or atual.turn == quem.color: return None
        return (casa, cap)
    except Exception:
        return None


def troca_igual(board, move, passos):
    """O lance captura uma peça e é retomado logo em seguida, na mesma casa, valendo o mesmo: é uma troca, não um ganho."""
    if not board.is_capture(move) or len(passos) < 2 or not (passos[1]["cap"] and passos[1]["destino"] == move.to_square): return False
    capturada = chess.PAWN if board.is_en_passant(move) else board.piece_type_at(move.to_square)
    return VAL.get(capturada) is not None and VAL.get(capturada) == VAL.get(board.piece_type_at(move.from_square))


def _oferta(board, linha):
    """Dama ou torre posta para ser tomada por peça de menor valor, num lance sem captura que a engine confirma como bom. -> frase ou None."""
    mv = chess.Move.from_uci(linha["uci"]); pv = linha.get("pv_uci") or []
    peca = board.piece_type_at(mv.from_square)
    if peca not in (chess.QUEEN, chess.ROOK) or board.is_capture(mv) or len(pv) < 3 or not _vale(board, linha): return None
    b = board.copy(); b.push(mv)
    toma = chess.Move.from_uci(pv[1])
    if toma.to_square != mv.to_square or not b.is_capture(toma) or VAL.get(b.piece_type_at(toma.from_square), 100) >= VAL[peca]: return None
    t = b.copy(); ultima = 0
    for k, u in enumerate(pv[1:], 1):
        m = chess.Move.from_uci(u)
        if t.is_capture(m): ultima = k
        t.push(m)
    art = _ART_EN[peca] if lang() == "en" else _ART_PT[peca][0]
    return T("x.oferta_xeque" if board.gives_check(mv) else "x.oferta", p=art, l=_notacao(b, pv[1:ultima + 1], ultima))


def entrega(board, move, seq):
    """O lance captura e é retomado na mesma casa, dando uma peça que vale mais do que a capturada.
    -> (peças dadas, peças tomadas, devolve a qualidade?) contando a troca inteira na casa, ou None."""
    passos = seq["passos"]
    if not board.is_capture(move) or len(passos) < 2 or not (passos[1]["cap"] and passos[1]["destino"] == move.to_square): return None
    dada = board.piece_type_at(move.from_square)
    capturada = chess.PAWN if board.is_en_passant(move) else board.piece_type_at(move.to_square)
    if dada not in VAL or capturada not in VAL or VAL[dada] <= VAL[capturada]: return None
    tomadas, dadas = [], []                     # a troca inteira na casa: com outra peça atrás, quem começou retoma e não entrega nada
    for k, p in enumerate(passos):
        if not (p["cap"] and p["destino"] == move.to_square): break
        (tomadas if k % 2 == 0 else dadas).append(p["cap"])
    if sum(VAL.get(t, 0) for t in tomadas) >= sum(VAL.get(t, 0) for t in dadas): return None
    vao, vem = Counter(dadas) - Counter(tomadas), Counter(tomadas) - Counter(dadas)
    return list(vao.elements()), list(vem.elements()), tem_qualidade(board)


def tem_qualidade(board):
    """Quem joga está com a qualidade a mais: mais torres e menos peças menores que o adversário."""
    eu = board.turn
    torres = lambda c: len(board.pieces(chess.ROOK, c))
    menores = lambda c: len(board.pieces(chess.KNIGHT, c)) + len(board.pieces(chess.BISHOP, c))
    return torres(eu) > torres(not eu) and menores(eu) < menores(not eu)


def _frase_entrega(chave, par):
    dadas, tomadas, devolve = par
    if dadas == [chess.ROOK] and tomadas in ([chess.KNIGHT], [chess.BISHOP]) and chave == "x.entrega":
        return T("y.devolve" if devolve else "y.qualidade", g=_lista(tomadas))
    if len(dadas) == 1: p = _ART_EN[dadas[0]] if lang() == "en" else _ART_PT[dadas[0]][0]
    else: p = _lista(dadas)
    return T(chave, p=p, g=_lista(tomadas))


def eh_troca(board, move, seq):
    """Troca: retomada de mesmo valor na mesma casa, ou uma captura respondida por outra que deixa o material como estava."""
    passos = seq["passos"]
    if troca_igual(board, move, passos): return True
    if not board.is_capture(move) or len(passos) < 2 or not passos[1]["cap"]: return False
    capturada = chess.PAWN if board.is_en_passant(move) else board.piece_type_at(move.to_square)
    return seq["liquido"] == 0 or passos[1]["cap"] == capturada


def completar_troca(board, pv, tomada):
    """Troca em andamento: o adversário acabou de capturar e a linha da engine retoma naquela casa (de imediato, ou depois de
    um xeque intermediário). -> (tabuleiro com a troca completada, lances da engine usados) ou None.
    Só entram lances que a engine calculou; a sequência acaba quando ela para de capturar na casa da troca."""
    if not tomada or not pv: return None
    try:
        casa = tomada[0]
        lances = [chess.Move.from_uci(u) for u in pv]
        b = board.copy(stack=False)
        if lances[0] not in b.legal_moves: return None
        if lances[0].to_square == casa and b.is_capture(lances[0]): inicio = 0
        elif len(lances) >= 3 and b.gives_check(lances[0]) and not b.is_capture(lances[0]) and lances[2].to_square == casa: inicio = 2
        else: return None
        usados = []
        for k, m in enumerate(lances):
            if m not in b.legal_moves or (k >= inicio and not (m.to_square == casa and b.is_capture(m))): break
            b.push(m); usados.append(m.uci())
        return (b, usados) if len(usados) > inicio else None
    except ValueError:
        return None


def _lances_imediatos(board, pv, limite=10):
    """O começo forçado da linha da engine: quem joga captura ou dá xeque a cada lance (o primeiro também pode ser um
    ataque duplo ou uma cravada que captura no lance seguinte), até a última captura. -> lances UCI ou []."""
    try:
        lances = [chess.Move.from_uci(u) for u in pv[:limite]]
        b = board.copy(stack=False); feitos = []                      # (lance, foi captura)
        for k, m in enumerate(lances):
            if m not in b.legal_moves: break
            if k % 2 == 0 and not (b.is_capture(m) or b.gives_check(m)):
                if k or len(lances) < 3 or not any(i[0] in ("garfo", "cravada") for i in _ideias(b, m)): break
                depois = b.copy(stack=False); depois.push(m)
                if lances[1] not in depois.legal_moves: break
                depois.push(lances[1])
                if lances[2] not in depois.legal_moves or not depois.is_capture(lances[2]): break
            feitos.append((m, b.is_capture(m))); b.push(m)
        else:
            if len(lances) == len(pv) and feitos and feitos[-1][1] and _retomada(b, feitos[-1][0].to_square)[1] is not None:
                while feitos and feitos[-1][1]: feitos.pop()          # a linha acabou no meio de uma troca
        while feitos and not feitos[-1][1]: feitos.pop()              # o que vem depois da última captura não muda o material
        return [m.uci() for m, _ in feitos]
    except ValueError:
        return []


def posicao_resolvida(board, linha, tomada):
    """A posição que os índices estáticos devem medir quando há algo imediato no tabuleiro: uma troca em andamento ou um
    ganho forçado (peça solta, tática). -> (tabuleiro depois da sequência, lances da engine, "troca" | "tatica") ou None.

    A troca (retomada na casa da captura anterior) entra sempre. A tática só entra quando muda o material e deixa a
    conta MAIS PERTO da avaliação da engine do que está agora: um peão que se pega mas é compensado não conta."""
    if not linha: return None
    pv = linha.get("pv_uci") or [linha.get("uci")]
    mate, cp = linha.get("mate"), linha.get("cp")
    motor = (1000 if mate > 0 else -1000) if mate is not None else cp          # do ponto de vista das brancas
    troca = completar_troca(board, pv, tomada)
    melhor = (troca[0], troca[1], "troca") if troca else None
    if motor is None: return melhor
    lances = _lances_imediatos(board, pv)
    if lances and (not troca or len(lances) > len(troca[1])):
        b = board.copy(stack=False)
        for u in lances: b.push(chess.Move.from_uci(u))
        base = _material(melhor[0] if melhor else board)
        novo = _material(b)
        # começando por um lance calmo (a armadilha de um ataque duplo), o ganho tem de ser de quem o joga
        primeiro = chess.Move.from_uci(lances[0])
        calmo = not (board.is_capture(primeiro) or board.gives_check(primeiro))
        a_favor = (novo - base) * (1 if board.turn else -1) > 0
        # se apenas continua a troca em andamento (começa pelos mesmos lances), basta não se afastar da avaliação
        folga = 0 if troca and lances[:len(troca[1])] == list(troca[1]) else 25
        if abs(novo - base) >= 90 and abs(novo - motor) + folga <= abs(base - motor) and not b.is_checkmate() and (a_favor or not calmo):
            melhor = (b, lances, "tatica")
    return melhor


def peca_solta(board, lances):
    """Quando a sequência começa tomando uma peça (não peão) que está sem defesa, ou atacada por peça de menor valor,
    a frase que diz isso; senão, "". `lances` são os da sequência, a partir de `board`."""
    try:
        m = chess.Move.from_uci(lances[0])
        alvo = board.piece_at(m.to_square)
        if not alvo or alvo.piece_type in (chess.PAWN, chess.KING) or not board.is_capture(m): return ""
        quem = pc(board, m.to_square, cap=True)
        if not tem_defesa(board, m.to_square, alvo.color): return T("p.solta", p=quem)
        if VAL.get(board.piece_type_at(m.from_square), 100) < VAL[alvo.piece_type]: return T("p.exposta", p=quem)
    except (IndexError, ValueError, KeyError):
        pass
    return ""


def quao_pior(pontos_perdidos):
    """Em palavras, o quanto um lance é pior que o melhor (pontos de 0 a 100 de chance de vitória; a escala está no ⓘ)."""
    for limite, chave in ((5, "pior.1"), (10, "pior.2"), (20, "pior.3")):
        if pontos_perdidos < limite: return T(chave)
    return T("pior.4")


def _vale(board, linha, minimo=100):
    """A avaliação da engine confirma que a linha é boa para quem joga? Sem isso, nada de dizer que ela ganha material."""
    mate, cp = linha.get("mate"), linha.get("cp")
    if mate is not None: return (mate > 0) == bool(board.turn)
    return cp is not None and (cp if board.turn else -cp) >= minimo


def _seq(board, ucis, limite=12, tomada=None):
    """Simula a variante. Material do ponto de vista de quem joga na posição inicial. `tomada` = captura que o adversário
    acabou de fazer: se a linha a retoma, a peça perdida no lance anterior entra na conta (é troca, não ganho)."""
    b = board.copy(); eu = b.turn
    perdeu, ganhou, passos = [], [], []
    todos = list(ucis or [])
    for k, u in enumerate(todos):
        # corta em `limite` lances, mas não no meio de uma troca: segue enquanto o último lance foi captura (até +4)
        if k >= limite and not (passos and passos[-1]["cap"] and k < limite + 4): break
        try: m = chess.Move.from_uci(u)
        except ValueError: break
        if m not in b.legal_moves: break
        quem = b.turn
        cap = chess.PAWN if b.is_en_passant(m) else (b.piece_type_at(m.to_square) if b.is_capture(m) else None)
        if cap: (ganhou if quem == eu else perdeu).append(cap)
        passos.append(dict(meu=(quem == eu), move=m, cap=cap, destino=m.to_square))
        b.push(m)
    # a linha contada acabou no meio de uma troca (ainda há uma retomada que compensa): a sequência final de capturas
    # fica de fora, porque o saldo dela não é conhecido. Nenhum lance que a engine não calculou é acrescentado.
    if passos and passos[-1]["cap"] and _retomada(b, passos[-1]["destino"])[1] is not None:
        while passos and passos[-1]["cap"]:
            p = passos.pop(); b.pop()
            (ganhou if p["meu"] else perdeu).pop()
    # o mesmo quando a linha para um lance depois da captura e a peça que capturou ainda cai com lucro para o adversário
    # (um lance intermediário no fim da linha). Uma retomada não entra: ela já completou a troca dela.
    while len(passos) >= 2 and passos[-2]["cap"] and not passos[-1]["cap"]:
        casa, intermediario = passos[-2]["destino"], passos[-1]
        retomada = len(passos) >= 3 and passos[-3]["cap"] and passos[-3]["destino"] == casa
        if retomada or casa in (intermediario["move"].from_square, intermediario["destino"]): break
        t = b.copy(stack=False); t.push(chess.Move.null())     # a vez de quem pode tomar a peça
        if _retomada(t, casa)[0] <= 0: break
        b.pop(); passos.pop()
        p = passos.pop(); b.pop()
        (ganhou if p["meu"] else perdeu).pop()
    if tomada and any(p["meu"] and p["cap"] and p["destino"] == tomada[0] for p in passos[:3]): perdeu.append(tomada[1])
    p_net, g_net = Counter(perdeu) - Counter(ganhou), Counter(ganhou) - Counter(perdeu)
    return dict(perdeu=list(p_net.elements()), ganhou=list(g_net.elements()), passos=passos, n_ganhou=len(ganhou),
                liquido=sum(VAL[t] for t in ganhou) - sum(VAL[t] for t in perdeu))


def _ate_o_saldo(seq):
    """Quantos lances da variante são precisos para o material ficar como no fim dela (sem parar no meio de uma troca)."""
    passos = seq["passos"]

    def contas(ps):
        c = Counter()
        for p in ps:
            if p["cap"]: c[p["cap"]] += 1 if p["meu"] else -1
        return {k: v for k, v in c.items() if v}
    fim = contas(passos)
    for k, p in enumerate(passos):
        if p["cap"] and contas(passos[:k + 1]) == fim and (k + 1 == len(passos) or not passos[k + 1]["cap"]): return k + 1
    return len(passos)


def _linha_longa(board, seq):
    """' A linha: …' quando a conclusão sobre o material depende de mais de um lance e a resposta; senão, nada."""
    n = _ate_o_saldo(seq)
    if n <= 2: return ""
    return " " + T("x.a_linha", l=_notacao(board, [p["move"].uci() for p in seq["passos"][:n]], n))


def _linha_do_mate(board, ucis):
    """' A linha: …' até o xeque-mate, quando a linha guardada chega até ele e tem mais de um lance e a resposta."""
    b = board.copy()
    for k, u in enumerate(ucis or []):
        m = chess.Move.from_uci(u)
        if m not in b.legal_moves: return ""
        b.push(m)
        if b.is_checkmate(): return " " + T("x.a_linha", l=_notacao(board, ucis, k + 1)) if k >= 2 else ""
    return ""


def _cap(s):
    return s[:1].upper() + s[1:]


def _mlance(board, move, san=None):
    """Um lance da notação em negrito: ao passar o mouse, a tela desenha a seta e marca a casa de chegada."""
    depois = board.copy(stack=False); depois.push(move)
    return mc(san or board.san(move), [chess.square_name(move.to_square)], "B" if board.turn else "P", seta=move.uci()[:4], pos=depois.fen())


# partes já marcadas ficam como estão; no resto, procura lances (SAN) e casas
_MARCADO = re.compile(r"(<b\b[^>]*>.*?</b>|<[^>]+>)", re.S)
_SAN = re.compile(r"(?<![\w-])(O-O-O|O-O|[KQRBN][a-h]?[1-8]?x?[a-h][1-8](?:=[QRBN])?|[a-h]x[a-h][1-8](?:=[QRBN])?|[a-h][1-8](?:=[QRBN])?)([+#]?)(?![\w-])")


def marca_notacao(texto, board, variantes=()):
    """Põe em negrito todo lance ou casa escrito em notação e liga ao tabuleiro. Os lances são os da posição `board`
    e, depois deles, os das `variantes` (listas de lances UCI); o que não for lance é tratado como casa."""
    if not texto: return texto
    mapa = {}

    def guarda(b, m):
        s = b.san(m).rstrip("+#")
        if s not in mapa:
            depois = b.copy(stack=False); depois.push(m)
            mapa[s] = (m, b.turn, depois.fen())
    try:
        for m in board.legal_moves: guarda(board, m)
        for pv in variantes:
            b = board.copy()
            for u in pv or []:
                m = chess.Move.from_uci(u)
                if m not in b.legal_moves: break
                guarda(b, m); b.push(m)
    except Exception:
        pass

    def troca(x):
        base, tudo = x.group(1), x.group(0)
        if base in mapa:
            m, cor, fen = mapa[base]
            return mc(tudo, [chess.square_name(m.to_square)], "B" if cor else "P", seta=m.uci()[:4], pos=fen)
        if re.fullmatch(r"[a-h][1-8]", base): return mc(tudo, [base], "B" if board.turn else "P")
        return tudo
    partes = _MARCADO.split(texto)
    return "".join(p if i % 2 else _SAN.sub(troca, p) for i, p in enumerate(partes))


def _notacao(board, ucis, limite=4):
    """'8…O-O 9.Re1 d6': a continuação que a engine espera, cada lance em negrito e ligado ao tabuleiro."""
    b, out = board.copy(), []
    for k, u in enumerate((ucis or [])[:limite]):
        m = chess.Move.from_uci(u)
        if m not in b.legal_moves: break
        num = f"{b.fullmove_number}." if b.turn else (f"{b.fullmove_number}…" if k == 0 else "")
        out.append(num + _mlance(b, m)); b.push(m)
    return " ".join(out)


def _consequencia(board, pv_uci):
    """O que mais melhora para quem joga entre a posição atual e o fim da variante da engine (itens do Índice de Posição),
    quando o primeiro lance sozinho não mostra a ideia. -> frase ou None."""
    try:
        b, feitos = board.copy(), 0
        for u in (pv_uci or [])[:8]:
            m = chess.Move.from_uci(u)
            if m not in b.legal_moves: break
            b.push(m); feitos += 1
        if feitos % 2: b.pop(); feitos -= 1          # compara com a mesma vez de jogar
        while feitos >= 2 and b.move_stack and b.is_check():
            b.pop(); b.pop(); feitos -= 2
        if feitos < 2: return None
        _, c0 = _avalia_pos(board); _, c1 = _avalia_pos(b)
        sg = 1 if board.turn else -1
        d = {k: (c1[k] - c0[k]) * sg for k in c0 if k in _PZ and k != "pecas_em_risco" and _PZ[k][0]}
        if not d: return None
        k, v = max(d.items(), key=lambda kv: kv[1])
        chave = _PZ[k][0].replace("torres", "torre") if k == "torres" and len(board.pieces(chess.ROOK, board.turn)) == 1 else _PZ[k][0]
        return T(chave) if v >= 12 else None
    except Exception:
        return None


def _minusc(frase):
    frase = frase.rstrip(".")
    return frase if frase.startswith("<") else frase[:1].lower() + frase[1:]


def _justifica(board, linha, tomada=None):
    """Por que a engine gosta deste lance: o que ele faz (ou o que a variante dela consegue). -> frase ou None."""
    mv = chess.Move.from_uci(linha["uci"]); pv = linha.get("pv_uci") or [linha["uci"]]
    if linha.get("mate") is not None and (linha["mate"] > 0) == bool(board.turn): return None   # a avaliação ao lado já diz "mate em N"
    seq = _seq(board, pv, tomada=tomada)
    if e_retomada(board, linha["uci"], tomada): return T("pq.j_retoma", s=chess.square_name(mv.to_square))
    if seq["liquido"] >= 1.5 and seq["ganhou"] and _vale(board, linha): return T("pq.j_ganha", p=_por(seq["ganhou"], seq["perdeu"]))
    if board.is_castling(mv): return T("pq.j_roque")
    if board.is_capture(mv):
        if (par := entrega(board, mv, seq)): return _frase_entrega("pq.j_entrega", par)
        recaptura = eh_troca(board, mv, seq)
        p = _n_peca(chess.PAWN if board.is_en_passant(mv) else board.piece_type_at(mv.to_square), 1)
        return T("pq.j_troca" if recaptura else "pq.j_captura", p=p)
    y = _ideias(board, mv)
    if y: return _minusc(y[0][1])
    if board.gives_check(mv): return _minusc(T("x.xeque"))
    ef = _efeito(board, mv)
    if ef and ef[2]: return _minusc(ef[1])
    pz = _motivo_posicional(board, mv)
    if pz and pz[2]: return _minusc(pz[1])
    return None      # sem ideia clara no próprio lance: melhor não dizer nada do que descrever um trecho que não é mostrado


def _linha_engine(board, linha, tomada=None, ditas=None):
    """'Nf3 (+0,3): desenvolve o cavalo. Continuação da engine: 8…O-O 9.Re1.' Com `ditas`, não repete a mesma justificativa."""
    mv = chess.Move.from_uci(linha["uci"])
    txt = f"{_mlance(board, mv, linha['san'])} ({_fmt_av(linha['cp'], linha['mate'])})"
    just = _justifica(board, linha, tomada)
    if just and ditas is not None:
        if just in ditas: just = None
        else: ditas.add(just)
    if just: txt += ": " + just
    resto = (linha.get("pv_uci") or [])[1:5]
    if resto:
        b = board.copy(); b.push(mv)
        txt += ". " + T("pq.cont", l=_notacao(b, resto))
    return txt + ("" if txt.endswith(".") else ".")


def _ideia(board, melhor, seq_b, mate_b, net_j, eval_antes, permitiu_mate=False, tomada=None, perda_b=0):
    """Complemento do 'O melhor era X': o que o melhor lance fazia."""
    if permitiu_mate: return T("x.i_evita_mate")
    if mate_b is not None and mate_b > 0: return T("x.i_mate", n=mate_b)
    if seq_b["liquido"] >= 1.5 and seq_b["ganhou"]: return T("x.i_ganha", p=_por(seq_b["ganhou"], seq_b["perdeu"]))
    try:
        m = chess.Move.from_uci(melhor["uci"])
        if board.gives_check(m): return T("x.i_xeque")
        if e_retomada(board, melhor["uci"], tomada): return T("x.i_retoma", s=chess.square_name(m.to_square))
        if board.is_capture(m):
            chave = "x.i_troca" if troca_igual(board, m, seq_b["passos"]) else "x.i_captura"
            return T(chave, p=_n_peca(chess.PAWN if board.is_en_passant(m) else board.piece_type_at(m.to_square), 1))
    except ValueError:
        pass
    if net_j <= -1 and perda_b > -1: return T("x.i_evita")
    try:
        y = _ideias(board, chess.Move.from_uci(melhor["uci"]))
        if y: return ", " + y[0][2]
    except ValueError:
        pass
    return T("x.i_vant") if eval_antes >= 54 else (T("x.i_seg") if eval_antes <= 46 else T("x.i_eq"))


def _ameaca_real(board):
    """Há peça que quem joga precisa salvar, ou pode ganhar sem levar mate em seguida?"""
    from .posicional import destaques, captura_boa
    for casa, lado, *_ in destaques(board, "pecas_em_risco")["casas"]:
        if (lado == "B") == board.turn or captura_boa(board, chess.parse_square(casa)): return True
    return False


def _em_risco(board, cor):
    """Casas das peças (não peões/rei) de `cor` que podem ser capturadas com ganho: sem defesa, ou atacadas por peça menor."""
    r = set()
    for sq, pc in board.piece_map().items():
        if pc.color != cor or pc.piece_type in (chess.PAWN, chess.KING): continue
        atac = board.attackers(not cor, sq)
        if not atac: continue
        menor = min(VAL[board.piece_type_at(a)] if board.piece_type_at(a) != chess.KING else 99 for a in atac)
        if not tem_defesa(board, sq, cor) or menor < VAL[pc.piece_type]: r.add(sq)
    return r


_ART_PT = {chess.PAWN: ("o peão", "ao peão", "do peão"), chess.KNIGHT: ("o cavalo", "ao cavalo", "do cavalo"),
           chess.BISHOP: ("o bispo", "ao bispo", "do bispo"), chess.ROOK: ("a torre", "à torre", "da torre"), chess.QUEEN: ("a dama", "à dama", "da dama")}
_ART_EN = {chess.PAWN: "the pawn", chess.KNIGHT: "the knight", chess.BISHOP: "the bishop", chess.ROOK: "the rook", chess.QUEEN: "the queen"}


def _mobilidade(board, sq):
    """Casas para onde a peça em `sq` pode ir (sem contar as ocupadas por peças da mesma cor)."""
    pc = board.piece_at(sq)
    return len(board.attacks(sq) & ~board.occupied_co[pc.color]) if pc else 0


def _no_centro(sq):
    return 2 <= chess.square_file(sq) <= 5 and 2 <= chess.square_rank(sq) <= 5


def _efeito(board, move):
    """O que o lance faz de concreto na posição (não é material): (id, texto, positivo) ou None.
    Ex.: 'Desenvolve o cavalo.', 'Dá mais mobilidade ao bispo.', 'Ataca a dama.'"""
    try:
        pt = board.piece_type_at(move.from_square)
        if pt not in _ART_EN or board.is_castling(move) or board.is_check(): return None
        cor = board.turn
        b2 = board.copy(); b2.push(move)
        art, a_, de_ = (_ART_EN[pt],) * 3 if lang() == "en" else _ART_PT[pt]
        if not board.is_capture(move):                      # ataca uma peça maior ou sem defesa
            alvos = [s for s in b2.attacks(move.to_square) if (p := b2.piece_at(s)) and p.color != cor and p.piece_type not in (chess.KING, chess.PAWN)
                     and (VAL[p.piece_type] > VAL.get(pt, 0) or not tem_defesa(b2, s, not cor))]
            if alvos and not (b2.is_attacked_by(not cor, move.to_square) and not b2.is_attacked_by(cor, move.to_square)):
                alvo = max(alvos, key=lambda s: VAL[b2.piece_type_at(s)])
                return "ataca", T("x.ataca", p=pc(b2, alvo)), True
        recuo = 0 if cor == chess.WHITE else 7
        casas_iniciais = {chess.KNIGHT: (1, 6), chess.BISHOP: (2, 5)}.get(pt, ())     # só é desenvolver na primeira saída
        if chess.square_rank(move.from_square) == recuo and chess.square_file(move.from_square) in casas_iniciais \
                and chess.square_rank(move.to_square) != recuo:
            return "desenvolve", T("x.desenv", o=art), True
        if pt == chess.KNIGHT and _no_centro(move.to_square) and not _no_centro(move.from_square):
            return "centraliza", T("x.centraliza", o=art), True
        if pt != chess.PAWN:
            d = _mobilidade(b2, move.to_square) - _mobilidade(board, move.from_square)
            if d >= 3: return "mob_mais", T("x.mob_mais", o=a_), True
            if d <= -3: return "mob_menos", T("x.mob_menos", o=de_), False
    except Exception:
        return None
    return None


_COL = "abcdefgh"
_REI = ("o rei", "the king")


def _art(pt):
    """'o cavalo' / 'the knight' (e 'o rei' / 'the king')."""
    if pt == chess.KING: return _REI[1 if lang() == "en" else 0]
    return _ART_EN[pt] if lang() == "en" else _ART_PT[pt][0]


def _fracas(board, cor):
    """Casas das peças de `cor` (não rei) atacadas com ganho para o adversário: sem defesa ou atacadas por peça menor."""
    r = set()
    for sq, pc in board.piece_map().items():
        if pc.color != cor or pc.piece_type == chess.KING: continue
        atq = board.attackers(not cor, sq)
        if not atq: continue
        menor = min(VAL.get(board.piece_type_at(a), 99) for a in atq)
        if not tem_defesa(board, sq, cor) or menor < VAL[pc.piece_type]: r.add(sq)
    return r


def _ideias(board, move):
    """Ideias claras por trás de um lance, reconhecidas por regras (nada de palpite): [(id, frase, gerúndio)].
    Quem chama só mostra quando a engine confirma (o lance é o preferido dela ou está entre os bons)."""
    out = []

    def add(k, **kw): out.append((k, T("y." + k, **kw), T("yg." + k, **kw)))
    try:
        cor = board.turn; pt = board.piece_type_at(move.from_square)
        if pt is None or board.is_castling(move): return out
        b2 = board.copy(); b2.push(move)
        if board.is_check() and not board.is_capture(move):     # primeiro de tudo, o lance responde ao xeque
            add("sai_xeque" if pt == chess.KING else "responde_xeque")
            return out
        to, de = move.to_square, move.from_square
        if pt == chess.ROOK and board.piece_type_at(to) in (chess.KNIGHT, chess.BISHOP):
            for volta in [m for m in b2.legal_moves if m.to_square == to]:
                b3 = b2.copy(stack=False); b3.push(volta)
                if not any(m.to_square == to for m in b3.legal_moves):      # perde a torre e não retoma
                    add("devolve" if tem_qualidade(board) else "qualidade", g=_n_peca(board.piece_type_at(to), 1)); break
        fl = chess.square_file(to); col = _COL[fl]
        captura = board.is_capture(move)
        rel = lambda sq: chess.square_rank(sq) if cor else 7 - chess.square_rank(sq)
        seguro = not (b2.is_attacked_by(not cor, to) and not b2.is_attacked_by(cor, to))
        # 1) ataque duplo
        if not captura and seguro and pt != chess.KING:
            alvos = [s for s in b2.attacks(to) if (p := b2.piece_at(s)) and p.color != cor
                     and (p.piece_type == chess.KING or (p.piece_type != chess.PAWN and (VAL[p.piece_type] > VAL.get(pt, 0) or not tem_defesa(b2, s, not cor))))]
            if len(alvos) >= 2:
                alvos.sort(key=lambda s: -(99 if b2.piece_type_at(s) == chess.KING else VAL[b2.piece_type_at(s)]))
                add("garfo", a=pc(b2, alvos[0]), b=pc(b2, alvos[1]))
        # 2) cravada contra o rei
        if pt in (chess.BISHOP, chess.ROOK, chess.QUEEN) and seguro:
            for s in b2.attacks(to):
                p = b2.piece_at(s)
                if p and p.color != cor and p.piece_type in (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN) and b2.is_pinned(not cor, s) \
                        and (b2.pin(not cor, s) >> to) & 1:
                    add("cravada", p=pc(b2, s)); break
        # 3) tira uma peça do ataque / protege uma peça atacada
        if not captura:
            f0, f1 = _fracas(board, cor), _fracas(b2, cor)
            if de in f0 and to not in f1: add("salva", p=pc(board, de))     # nomeia a peça onde ela estava
            else:
                for s in f0:
                    if s != de and s not in f1 and board.piece_type_at(s) != chess.PAWN:
                        add("protege", p=pc(b2, s)); break
        # 4) torres
        coluna = mc(col, [col + str(n) for n in range(1, 9)], "B" if cor else "P", tipo="tinta")
        if pt == chess.ROOK and chess.square_file(de) != fl and not captura:
            outras = [s for s in b2.pieces(chess.ROOK, cor) if s != to and chess.square_file(s) == fl
                      and not any(b2.piece_at(chess.square(fl, r)) for r in range(min(chess.square_rank(s), chess.square_rank(to)) + 1, max(chess.square_rank(s), chess.square_rank(to))))]
            if outras: add("dobra", c=coluna)
            else:
                meus = [s for s in b2.pieces(chess.PAWN, cor) if chess.square_file(s) == fl]
                deles = [s for s in b2.pieces(chess.PAWN, not cor) if chess.square_file(s) == fl]
                if not meus and not deles: add("aberta", c=coluna)
                elif not meus: add("semi", c=coluna)
        if pt == chess.ROOK and rel(to) == 6 and rel(de) != 6 and not captura:
            inim7 = [s for s in b2.pieces(chess.PAWN, not cor) if rel(s) == 6]
            rei = b2.king(not cor)
            if inim7 or (rei is not None and rel(rei) == 7): add("setima")
        # 5) cavalo/bispo em posto avançado
        if pt in (chess.KNIGHT, chess.BISHOP) and 4 <= rel(to) <= 5 and not captura:
            if any(b2.piece_type_at(a) == chess.PAWN for a in b2.attackers(cor, to)) and not any(
                    abs(chess.square_file(s) - fl) == 1 and ((chess.square_rank(s) > chess.square_rank(to)) if cor else (chess.square_rank(s) < chess.square_rank(to)))
                    for s in b2.pieces(chess.PAWN, not cor)):
                add("posto", o=_art(pt), s=mc(chess.square_name(to), [chess.square_name(to)], "B" if cor else "P"))
        # 6) fianchetto
        if pt == chess.BISHOP and to in ((chess.G2, chess.B2) if cor else (chess.G7, chess.B7)):
            frente = chess.square(fl, 2 if cor else 5)
            if b2.piece_type_at(frente) == chess.PAWN and b2.color_at(frente) == cor: add("fianchetto")
        # 7) peões: peão passado avançando / quebra de peões
        if pt == chess.PAWN and not captura:
            inim = b2.pieces(chess.PAWN, not cor)
            passado = not any(abs(chess.square_file(s) - fl) <= 1 and ((chess.square_rank(s) > chess.square_rank(to)) if cor else (chess.square_rank(s) < chess.square_rank(to))) for s in inim)
            if passado and rel(to) >= 4: add("passado")
            elif any(b2.piece_type_at(s) == chess.PAWN and b2.color_at(s) != cor for s in b2.attacks(to)) and b2.is_attacked_by(cor, to): add("quebra")
        # 8) rei no final
        if pt == chess.KING and not captura and _fase(board) < 0.35:
            dc = lambda sq: abs(chess.square_file(sq) - 3.5) + abs(chess.square_rank(sq) - 3.5)
            if dc(to) < dc(de): add("rei")
    except Exception:
        return []
    ordem = ["qualidade", "devolve", "garfo", "cravada", "dobra", "aberta", "semi", "setima", "posto", "fianchetto", "passado", "quebra", "salva", "protege", "rei"]
    return sorted(out, key=lambda x: ordem.index(x[0]) if x[0] in ordem else 99)   # a ideia mais marcante primeiro


_PZ = {   # item da análise de posição -> (frase se melhora, frase se piora)
    "mobilidade": ("pz.mob_mais", "pz.mob_menos"), "desenvolvimento": ("pz.desenv_mais", "pz.desenv_menos"),
    "centro": ("pz.centro_mais", "pz.centro_menos"), "espaco": ("pz.espaco_mais", "pz.espaco_menos"),
    "seguranca_rei": ("pz.rei_mais", "pz.rei_menos"), "rei_final": ("pz.reif_mais", "pz.reif_menos"),
    "rei_zona": ("pz.rzona_mais", "pz.rzona_menos"), "rei_raiox": ("pz.raiox_mais", "pz.raiox_menos"), "rei_fuga": ("pz.fuga_mais", "pz.fuga_menos"),
    "torres": ("pz.torres_mais", "pz.torres_menos"), "par_de_bispos": (None, "pz.bispos_menos"),
    "peoes_dobrados": ("pz.dob_mais", "pz.dob_menos"), "peoes_isolados": ("pz.iso_mais", "pz.iso_menos"),
    "peoes_passados": ("pz.pas_mais", "pz.pas_menos"), "pecas_em_risco": ("pz.risco_mais", "pz.risco_menos"),
    "casas_fracas": ("pz.fracas_mais", "pz.fracas_menos"), "postos_avancados": ("pz.posto_mais", "pz.posto_menos"),
    "ilhas_peoes": ("pz.ilhas_mais", "pz.ilhas_menos"), "mobilidade_cavalos": ("pz.cav_mais", "pz.cav_menos"),
    "bispos_maus": ("pz.bmau_mais", "pz.bmau_menos"),
}


def _motivo_posicional(board, move, limiar=8.0):
    """Compara a análise de posição (os mesmos itens da tabela) antes e depois do lance e diz o que mais mudou para quem jogou:
    (id, texto, positivo) ou None. Material fica de fora (capturas já têm explicação própria)."""
    try:
        if board.is_check(): return None                          # sair do xeque não é um plano posicional
        cor = board.turn; b2 = board.copy(); b2.push(move)
        _, c0 = _avalia_pos(board); _, c1 = _avalia_pos(b2)
        sg = 1 if cor == chess.WHITE else -1
        antes = _em_risco(board, cor)
        depois = {move.from_square if s == move.to_square else s for s in _em_risco(b2, cor)}      # a peça movida conta pela casa de onde saiu
        d = {k: (c1[k] - c0[k]) * sg for k in c0 if k != "material" and k in _PZ and not (k == "pecas_em_risco" and board.is_capture(move))
             and not (k == "rei_fuga" and board.piece_type_at(move.from_square) not in (chess.PAWN, chess.KING))}   # troca: o "risco" some na recaptura
        if "pecas_em_risco" in d and not ((d["pecas_em_risco"] > 0 and depois < antes) or (d["pecas_em_risco"] < 0 and depois - antes)):
            del d["pecas_em_risco"]
        k_mais, v_mais = max(d.items(), key=lambda kv: kv[1])
        k_menos, v_menos = min(d.items(), key=lambda kv: kv[1])
        frase = lambda k, i: T(_PZ[k][i].replace("torres", "torre") if k == "torres" and len(board.pieces(chess.ROOK, cor)) == 1 else _PZ[k][i])
        if v_mais >= limiar and _PZ[k_mais][0] and v_mais >= -v_menos: return k_mais, frase(k_mais, 0), True
        if v_menos <= -limiar: return k_menos, frase(k_menos, 1), False
        if v_mais >= limiar and _PZ[k_mais][0]: return k_mais, frase(k_mais, 0), True
    except Exception:
        return None
    return None


def _fmt_av(cp, mate):
    """Avaliação para o texto: '+1,2' ou 'mate em 3'."""
    if mate is not None: return T("x.mate_em", n=abs(mate)) if mate > 0 else "−" + T("x.mate_em", n=abs(mate))
    return ("+" if cp > -5 else "−") + _num(abs(cp) / 100)


def explicar_subida(prev, raw):
    """Quando a avaliação sobe muito depois do lance (a engine confirma): mostra a ideia seguinte, ex.: 'a ideia de Kd4+'.
    `prev` = análise da posição antes do lance; `raw` = análise da posição depois."""
    try:
        if not prev or prev.get("terminal") or raw.get("terminal") or not prev.get("move") or not raw.get("linhas"): return None
        a_cp, a_m = prev["cands"][0][1], prev["cands"][0][2]                  # de quem jogou, antes
        d_cp, d_m = raw["cands"][0][1], raw["cands"][0][2]                    # de quem vai jogar agora (o adversário)
        antes, depois = _wp(a_cp, a_m), 100 - _wp(d_cp, d_m)
        if depois - antes < 10: return None
        a_txt = _fmt_av(a_cp, a_m)
        b_txt = _fmt_av(-d_cp if d_cp is not None else 0, -d_m if d_m is not None else None)
        ln = raw["linhas"][0]; pv = ln.get("pv") or []; pvu = ln.get("pv_uci") or []
        if len(pv) >= 2:
            ideia, lance = "", pv[1]
            try:
                b = chess.Board(raw["fen"]); b.push(chess.Move.from_uci(pvu[0]))
                lance = _mlance(b, chess.Move.from_uci(pvu[1]), pv[1])
                y = _ideias(b, chess.Move.from_uci(pvu[1]))
                if y: ideia = ", " + y[0][2]
            except Exception: pass
            return T("x.sobe_i", a=a_txt, b=b_txt, m=lance, i=ideia)
        return T("x.sobe", a=a_txt, b=b_txt)
    except Exception:
        return None


def explicar_porque(raw, pos, ap=None):
    """'Por quê' concreto da dificuldade da posição: teoria explicada, natureza do melhor lance, quantos lances são bons e tensão tática."""
    out = []
    try:
        board = chess.Board(raw["fen"]); ln = raw["linhas"][0]; san = ln["san"]
        tomada = raw.get("tomada")
        # 1) teoria de abertura, com o nome e os lances mais jogados pelos mestres
        bg = raw.get("book_games")
        if bg and bg >= 20:
            ab = nome_da_posicao(raw["fen"])
            tot = f"{bg:,}".replace(",", ".") if lang() != "en" else f"{bg:,}"
            txt = T("pq.teoria", ab=(f" ({ab[0]} {ab[1]})" if ab else ""), n=tot)
            top = [(s, n) for s, n in sorted((raw.get("book_moves") or {}).items(), key=lambda kv: -kv[1])[:3] if n / bg >= 0.08]
            if top: txt += " " + T("pq.teoria_m", l=", ".join(f"{s} ({round(100 * n / bg)}%)" for s, n in top))
            out.append(txt)
        # 2) o que a engine mostra: se há vários lances equivalentes, justifica cada um; senão, justifica o melhor
        L = raw["linhas"]
        bons, resto = [], []
        if pos is not None:
            bw = _wp(pos.candidates[0].cp, pos.candidates[0].mate)
            perda = {c.san: bw - _wp(c.cp, c.mate) for c in pos.candidates}
            bons = [l for l in L if perda.get(l["san"], 99) <= 3]
            resto = [l for l in L if perda.get(l["san"], 99) > 3]
        em_teoria = bool(bg and bg >= 20)
        if len(bons) >= 3:
            mostra = bons[:3]
            ditas = set()
            # a engine calcula poucas linhas: quando todas são boas, pode haver outras que ela não mostrou
            pode_haver_mais = len(bons) == len(L) and board.legal_moves.count() > len(L)
            quantos = T("pq.pelo_menos", n=len(bons)) if pode_haver_mais else str(len(bons))
            cabeca = T("pq.varios", n=quantos, e=T("pq.exemplos") if len(bons) > len(mostra) or pode_haver_mais else "")
            txt = cabeca + "".join("<br>• " + _linha_engine(board, l, tomada, ditas) for l in mostra)
            if resto:
                r0 = resto[0]
                txt += "<br>" + T("pq.fora", m=_mlance(board, chess.Move.from_uci(r0["uci"]), r0["san"]), a=_fmt_av(r0["cp"], r0["mate"]), g=quao_pior(perda[r0["san"]]))
            out.append(txt)
        else:
            mate = raw["cands"][0][2]
            mv = chess.Move.from_uci(ln["uci"]); seq = _seq(board, ln.get("pv_uci"), tomada=tomada)
            primeiro = next((k for k, p in enumerate(seq["passos"]) if p["meu"] and p["cap"]), None)
            if not (mate is not None and mate > 0) and seq["liquido"] >= 1.5 and seq["ganhou"] and primeiro is not None \
                    and _vale(board, ln) and not e_retomada(board, ln["uci"], tomada):
                quantos_lances = max(primeiro // 2 + 1, (_ate_o_saldo(seq) + 1) // 2)
                out.append(T("pq.ganha", m=san, p=_por(seq["ganhou"], seq["perdeu"]), n=quantos_lances, v=P(quantos_lances, "w.lances"),
                             l=_notacao(board, ln.get("pv_uci"), max(primeiro + 2, _ate_o_saldo(seq)))))
            elif not em_teoria or _justifica(board, ln, tomada):
                out.append(T("pq.ideia", i=_linha_engine(board, ln, tomada)))
            if resto and len(bons) == 1 and perda[resto[0]["san"]] >= 5:        # o preço de não achar o lance
                r0 = resto[0]
                b2 = board.copy(); b2.push(chess.Move.from_uci(r0["uci"]))
                resposta = (r0.get("pv_uci") or [])[1:4]
                out.append(T("pq.segundo", m=_mlance(board, chess.Move.from_uci(r0["uci"]), r0["san"]), a=_fmt_av(r0["cp"], r0["mate"]),
                             g=quao_pior(perda[r0["san"]])) + (" " + T("pq.resposta", l=_notacao(b2, resposta, 3)) if resposta else ""))
        # 4) peças em risco na posição: tática
        if ap and not board.is_capture(chess.Move.from_uci(ln["uci"])):     # numa troca em andamento a frase não ajuda
            risco = next((i for g in ap["grupos"] for i in g["itens"] if i["chave"] == "pecas_em_risco"), None)
            if risco and abs(risco["cp"]) >= 50 and _ameaca_real(board): out.append(T("pq.risco"))
    except Exception:
        pass
    return out[:4]


def _r(info, causa, texto):
    """Devolve o texto e, se pedido, registra qual causa foi usada (serve para calibrar)."""
    if info is not None: info["causa"] = causa
    return texto


def explicar_lance(raw, cid, acerto, eval_antes, eval_depois, info=None):
    """Texto do lance jogado, ou None se faltam dados (partidas analisadas por versões antigas).
    Se `info` (dict) for dado, grava nele a causa escolhida e as variáveis usadas."""
    if not raw.get("pv_jogado") or not raw.get("linhas") or not raw.get("uci"): return None
    board = chess.Board(raw["fen"])
    move = chess.Move.from_uci(raw["uci"])
    melhor = raw["linhas"][0]
    san_melhor = melhor["san"]
    mate_b = raw["cands"][0][2]
    cp_j, mate_j = raw["jogado"]
    tomada = raw.get("tomada")
    jog, best = _seq(board, raw["pv_jogado"], tomada=tomada), _seq(board, melhor.get("pv_uci"), tomada=tomada)
    # a engine confirma a perda (depois do lance) e o ganho (na melhor linha)?
    perda_confirmada = (mate_j is not None and mate_j < 0) or (cp_j is not None and cp_j <= -80)
    ganho_confirmado = _vale(board, melhor)
    net_j, net_b = jog["liquido"], best["liquido"]
    jogou_melhor = raw["move"] == san_melhor
    pm = board.piece_type_at(move.from_square)
    if info is not None: info.update(net_j=net_j, net_b=net_b, cid=cid)

    # ---- o melhor lance (ou brilhante): descreve o que ele faz
    if cid in ("melhor", "brilhante") or jogou_melhor:
        b2 = board.copy(); b2.push(move)
        if b2.is_checkmate(): return _r(info, "mate1", T("x.mate1"))
        if cid == "brilhante" and net_j <= -2 and eval_depois >= 55 and jog["perdeu"]:
            return _r(info, "sacrificio", T("x.sacrificio", p=_por(jog["perdeu"], jog["ganhou"])))
        if mate_b is not None and mate_b > 0: return _r(info, "mate_forcado", T("x.mate_forcado", n=mate_b))
        if cid == "brilhante": return _r(info, "preciso", T("x.preciso"))
        if board.is_castling(move): return _r(info, "roque", T("x.roque"))
        if move.promotion: return _r(info, "promove", T("x.promove"))
        if e_retomada(board, raw["uci"], tomada):
            return _r(info, "retoma", T("x.retoma", s=chess.square_name(move.to_square)))
        if board.is_capture(move):
            alvo = _n_peca(chess.PAWN if board.is_en_passant(move) else board.piece_type_at(move.to_square), 1)
            if (par := entrega(board, move, jog)): return _r(info, "entrega", _frase_entrega("x.entrega", par))
            if eh_troca(board, move, jog): return _r(info, "troca", T("x.troca", p=alvo))
            return _r(info, "captura", T("x.captura", p=alvo))
        if raw["uci"] == melhor["uci"] and (of := _oferta(board, melhor)): return _r(info, "oferta", of)
        if board.gives_check(move): return _r(info, "xeque", T("x.xeque"))
        ef = _efeito(board, move)
        ef = ef if ef and ef[2] else None          # só efeitos positivos num bom lance
        y = _ideias(board, move)
        if y: return _r(info, "melhor_generico+ideia_" + y[0][0], T("j.melhor") + " " + y[0][1])
        if not ef:
            pz = _motivo_posicional(board, move)
            if pz and pz[2]: return _r(info, "melhor_generico+pz_" + pz[0], T("j.melhor") + " " + pz[1])
        return _r(info, "melhor_generico" + ("+" + ef[0] if ef else ""), T("j.melhor") + (" " + ef[1] if ef else ""))

    permitiu = (mate_j is not None and mate_j < 0) or bool(jog["passos"] and _mate_contra(board, raw["pv_jogado"]))
    perdeu_mate = mate_b is not None and mate_b > 0 and (mate_j is None or mate_j <= 0)
    ideia = "" if perdeu_mate and not permitiu else _ideia(board, melhor, best if ganho_confirmado else dict(best, liquido=0, ganhou=[]),
                                                          mate_b, net_j if perda_confirmada else 0, eval_antes, permitiu, tomada, net_b)
    melhor_era = T("x.melhor_era", m=san_melhor, i=ideia)
    ef = _efeito(board, move)
    ef = ef if ef and ef[2] else None
    y = _ideias(board, move)
    if y: ef = (  "ideia_" + y[0][0], y[0][1], True)          # ideia clara, confirmada pela engine (lance entre os melhores)
    elif not ef:
        pz = _motivo_posicional(board, move)
        if pz and pz[2]: ef = ("pz_" + pz[0], pz[1], True)
    if board.is_capture(move):                                 # diz o que o lance é, antes de qualquer efeito posicional
        alvo = _n_peca(board.piece_type_at(move.to_square) or chess.PAWN, 1)
        if e_retomada(board, raw["uci"], tomada): ef = ("retoma", T("x.retoma", s=chess.square_name(move.to_square)), True)
        elif (par := entrega(board, move, jog)): ef = ("entrega", _frase_entrega("x.entrega", par), True)
        elif eh_troca(board, move, jog): ef = ("troca", T("x.troca", p=alvo), True)
        else: ef = ("captura", T("x.captura", p=alvo), True)
    elif board.gives_check(move) and not y:
        ef = ("xeque", T("x.xeque"), True)
    if cid == "excelente":
        igual = eval_antes - eval_depois <= 0.5                 # não é o 1º da engine, mas vale o mesmo
        if e_retomada(board, raw["uci"], tomada): ef = ("retoma", T("x.retoma", s=chess.square_name(move.to_square)), True)
        return _r(info, "quase" + ("+" + ef[0] if ef else ""), T("x.igual" if igual else "x.quase", m=san_melhor) + (" " + ef[1] if ef else ""))
    if cid == "bom": return _r(info, "bom" + ("+" + ef[0] if ef else ""), T("x.bom", m=san_melhor) + (" " + ef[1] if ef and ef[2] else ""))

    # ---- imprecisão / erro / erro grave: a causa, em ordem de importância
    falta_ganhar = net_b - net_j
    primeira = next((p for p in jog["passos"] if not p["meu"] and p["cap"]), None)
    if info is not None: info["falta_ganhar"] = falta_ganhar

    idx_perda = next((k for k, p in enumerate(jog["passos"]) if not p["meu"] and p["cap"]), None)   # 1 = logo depois, 3 = dois lances...

    def perdeu_algo():
        if jog["n_ganhou"] == 0 and primeira and primeira["destino"] == move.to_square and pm in VAL:
            return "perdeu_sem_defesa", T("x.sem_defesa", p=_n_peca(pm, 1))
        if jog["n_ganhou"] > 0:               # diz também o que veio em troca: só a perda dava a entender que saiu de graça
            if jog["ganhou"]: return "perdeu_troca", T("x.entregou", p=_lista(jog["perdeu"]), g=_lista(jog["ganhou"]))
            return "perdeu_troca", T("x.perdeu_troca", p=_lista(jog["perdeu"]))
        return "perdeu", T("x.perdeu", p=_lista(jog["perdeu"]))

    omite = False
    perda = -net_j
    ja_risco = _em_risco(board, board.turn)
    b2 = board.copy(); b2.push(move)
    novo_risco = [sq for sq in _em_risco(b2, board.turn) if sq not in ja_risco or sq == move.to_square]
    if permitiu:
        k, causa = "permitiu_mate", T("x.permitiu_mate", n=abs(mate_j) if mate_j else 1)
    elif perdeu_mate:
        k, causa = "perdeu_mate", T("x.perdeu_mate", n=mate_b)
    elif perda_confirmada and perda >= 1 and jog["perdeu"] and falta_ganhar >= 1 and perda >= falta_ganhar / 2:
        k, causa = perdeu_algo()          # o lance custa material (e o melhor lance não custava o mesmo)
    elif ganho_confirmado and falta_ganhar >= 1.5 and best["ganhou"]:
        k, causa, omite = "deixou_ganhar", T("x.deixou_ganhar", p=_por(best["ganhou"], best["perdeu"])), True
    elif eval_antes >= 90 and eval_depois < 60: k, causa = "escapar", T("x.escapar")
    elif eval_antes >= 40 and eval_depois < 15: k, causa = "perdida", T("x.perdida")
    elif eval_antes >= 60 and eval_depois < 45: k, causa = "vantagem", T("x.vantagem")
    elif novo_risco and not board.is_capture(move) and not board.gives_check(move): k, causa = "peca_risco", T("x.risco", p=_n_peca(b2.piece_type_at(novo_risco[0]), 1))
    elif board.has_castling_rights(board.turn) and not b2.has_castling_rights(board.turn) and not board.is_castling(move):
        k, causa = "perdeu_roque", T("x.perdeu_roque")
    else:
        ef = _efeito(board, move)
        pz = _motivo_posicional(board, move)
        if ef and not ef[2]: k, causa = "piorou+" + ef[0], T("x.piorou_mob", e=ef[1])
        elif pz and not pz[2]: k, causa = "piorou+pz_" + pz[0], T("x.piorou_mob", e=pz[1])
        else: k, causa = "piorou", T("x.piorou")
    if k in ("perdeu", "perdeu_troca") and idx_perda is not None and idx_perda >= 3:      # perda que não vem logo: diz em quantos lances
        causa = T("x.perde_em", p=_por(jog["perdeu"], jog["ganhou"]), n=max((idx_perda + 1) // 2, _ate_o_saldo(jog) // 2))
    elif k == "perdeu_troca" and troca_igual(board, move, jog["passos"]):
        causa = T("x.apos_troca", s=chess.square_name(move.to_square), p=_por(jog["perdeu"], jog["ganhou"]))
    prova = ""                                  # a variante que sustenta a causa, quando ela é longa
    if k in ("perdeu", "perdeu_troca"): prova = _linha_longa(board, jog)
    elif k == "permitiu_mate": prova = _linha_do_mate(board, raw["pv_jogado"])
    texto = causa + prova + (T("x.melhor_era", m=san_melhor, i="") if omite else melhor_era)   # sem repetir o que já foi dito
    if k == "deixou_ganhar": texto += _linha_longa(board, best)
    elif k == "perdeu_mate": texto += _linha_do_mate(board, melhor.get("pv_uci"))
    elif best["ganhou"] and ideia == T("x.i_ganha", p=_por(best["ganhou"], best["perdeu"])): texto += _linha_longa(board, best)
    if acerto >= 75 and cid in ("erro", "grave"): texto += T("j.facil")
    return _r(info, k, texto)


def _quando(k):
    return T("a.q_prox") if k <= 1 else (T("a.q_pouco") if k <= 3 else T("a.q_adiante"))


def _nome_vantagem(g):
    """Nome do grupo da análise de posição em linguagem natural, para dizer de onde vem a vantagem (ex.: 'rei longe de ataques')."""
    if g["id"] == "rei":
        it = max(g["itens"], key=lambda i: abs(i["cp"]))
        return T({"rei_final": "gv.reif", "rei_fuga": "gv.fuga"}.get(it["chave"], "gv.rei"))
    return T("gv." + g["id"])


def explicar_avaliacao(raw, info=None):
    """Por que a engine avalia a posição assim, lendo a linha principal dela (sem alterar o valor da engine).
    Ex.: 'Vantagem das brancas: as pretas perdem a dama no próximo lance.'"""
    L = raw.get("linhas") or []
    if not L or not L[0].get("pv_uci"): return None
    board = chess.Board(raw["fen"])
    cp, mate = L[0]["cp"], L[0]["mate"]          # do ponto de vista das brancas
    if mate is not None:
        quem = T("w.brancas") if mate > 0 else T("w.pretas")
        return _r(info, "mate", T("a.mate", l=quem, n=abs(mate)) + _linha_do_mate(board, L[0]["pv_uci"]))
    if cp is None: return None
    if abs(cp) < 40: return _r(info, "equilibrio", T("a.eq") + ".")
    fav = chess.WHITE if cp > 0 else chess.BLACK
    quem, outro = (T("w.brancas"), T("w.pretas")) if fav == chess.WHITE else (T("w.pretas"), T("w.brancas"))
    cabeca = T("a.lev", l=quem) if abs(cp) < 150 else (T("a.clara", l=quem) if abs(cp) < 400 else T("a.dec", l=quem))
    seq = _seq(board, L[0]["pv_uci"], tomada=raw.get("tomada"))
    do_lado = (fav == board.turn)                  # o favorecido é quem joga na posição?
    ganhou = seq["ganhou"] if do_lado else seq["perdeu"]     # peças que o favorecido ganha (saldo)
    entregou = seq["perdeu"] if do_lado else seq["ganhou"]    # e as que ele dá em troca
    liquido = seq["liquido"] if do_lado else -seq["liquido"]
    causa, k = None, "posicional"
    sobra = desc_material(feita[0]) if (feita := posicao_resolvida(board, L[0], raw.get("tomada"))) and feita[2] == "tatica" else None
    if sobra and sobra[0] == (fav == chess.WHITE):
        causa, k = T("a.c_apos", s=_notacao(board, feita[1], len(feita[1])), l=quem, d=sobra[1]), "material"
    elif liquido >= 1.5 and ganhou and abs(cp) >= 100:
        # o lance da variante em que o favorecido completa as capturas anunciadas ("três peões" só quando cai o terceiro)
        falta, quando = Counter(ganhou), len(seq["passos"])
        for i, p in enumerate(seq["passos"]):
            if p["meu"] == do_lado and falta[p["cap"]] > 0:
                falta[p["cap"]] -= 1
                if not +falta: quando = i; break
        causa, k = T("a.c_perde", l=outro, p=_por(ganhou, entregou), w=_quando(quando)), "perde_material"
    else:
        feita = posicao_resolvida(board, L[0], raw.get("tomada"))
        base = feita[0] if feita else board                 # com troca ou ganho imediato, o material só vale depois dele
        mat = _material(base) * (1 if fav == chess.WHITE else -1)
        real = desc_material(base)
        if mat >= 150 and real and real[0] == (fav == chess.WHITE):
            causa, k = T("a.c_material", l=quem, d=real[1]), "material"
        else:
            grupos = [g for g in _analise_pos(board)["grupos"] if g["id"] != "material" and (g["cp"] > 0) == (fav == chess.WHITE) and abs(g["cp"]) >= 15]
            grupos.sort(key=lambda g: -abs(g["cp"]))
            if len(grupos) >= 2: causa, k = T("a.c_pos", a=_nome_vantagem(grupos[0]), b=_nome_vantagem(grupos[1])), "posicional"
            elif grupos: causa, k = T("a.c_pos1", a=_nome_vantagem(grupos[0])), "posicional"
            else: causa, k = T("a.c_pos0"), "sem_causa"
    if k == "sem_causa": return _r(info, k, cabeca + ".")
    return _r(info, k, cabeca + ": " + causa + "." + (_linha_longa(board, seq) if k == "perde_material" else ""))


def _mate_contra(board, ucis):
    b = board.copy()
    for u in ucis[:8]:
        try: m = chess.Move.from_uci(u)
        except ValueError: return False
        if m not in b.legal_moves: return False
        b.push(m)
    return b.is_checkmate() and b.turn == board.turn


def texto_repeticao(fens, lances, i):
    """A posição i já apareceu antes na partida? Repetição de lances e xeque perpétuo (empate)."""
    try:
        if i < 4 or i >= len(fens): return ""
        ep = lambda f: " ".join(f.split()[:4])
        n = sum(1 for f in fens[:i + 1] if ep(f) == ep(fens[i]))
        if n < 2: return ""
        lado_xeque = None
        for lado in (0, 1):                  # 0 = brancas jogaram o lance j (j par), 1 = pretas
            if sum(1 for j in range(max(0, i - 6), min(i, len(lances))) if j % 2 == lado and lances[j].endswith(("+", "#"))) >= 2: lado_xeque = lado
        b = chess.Board(fens[i])
        if lado_xeque is not None:
            quem = T("w.brancas") if lado_xeque == 0 else T("w.pretas")
            resp = b.legal_moves.count() if b.is_check() else None
            extra = T("rp.so", n=resp, v=P(resp, "rp.resp")) if resp is not None and resp <= 2 else ""
            return T("rp.perpetuo" if n >= 3 else "rp.xeques", l=quem, n=n, e=extra)
        return T("rp.rep3" if n >= 3 else "rp.rep2", n=n)
    except Exception:
        return ""
